# -*- coding: utf-8 -*-
"""
s7p_review.py —— s7p（以及以后的 x9s 等同类后台）提现订单「待提现」自动审核（Python + Playwright）。

默认就是【真提交】：按 rules.py 的规则真的点 批量没收 / 批量锁定 / 批量通过。
加 --dry-run 才是只看模式（只读表、只打印，不勾选、不点任何批量按钮）。

网址、账号、密码只从 config.json 读，代码里没有写死。

【这个脚本会点的东西，全部在这里，别的一律不点】
  * 登录页的「登录」按钮（只有出现登录页时）
  * 筛选区的「搜索」按钮（每次设置筛选点两下）
  * 每行最前面的勾选框 input[name="ids[]"]（按 订单id + UID 认行，不用全选框）
  * 翻页条里的「>」下一页
  * 三个批量按钮：批量没收、批量锁定、批量通过
    （按按钮的提交地址 batch_confiscate / batch_locked / batch_pass + 按钮文字 + 确认文字 三样一起核对）
  * 浏览器原生确认框：只有文字和这次要点的按钮完全一致才点「确定」，其它一律「取消」
  下拉框（状态、每页条数）用选择，不算点击；输入框只清空。
  （20261211d 新增，不新增任何要点的按钮：「留给你」的单记下首次发现时间（本地小文件 left_seen.json，0 网络请求、0 等待），
   超过 left_overdue_minutes（默认 10 分钟，<=0 关闭）还没处理的，黑窗口里红底白字、日志里写「🔴 超时未处理」。）
  （20261211c 新增，不新增任何要点的按钮：快速刷新 = 直接打开 /pay/withdraws?status=0&size=100 这个只读网址再核对，
   核对不过就自动退回原来的完整流程；浏览器每隔几圈自动重启一次释放内存，登录保存在 browser-profile 里不掉。）
【永远不点】批量拒绝、批量拉黑、批量封号、重置、导出、每行后面的 通过 / 处理、UID 链接、上级链接、表头排序。
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import socket
import sys
import threading
import time
import urllib.request
import json as _json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

import left_overdue as LO
import rules
from rules import CONFISCATE, LOCK, PASS, LEAVE, SKIP_BLANK_AGENT, NOT_PENDING, Row, Decision

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_LABEL = ""      # 分包编号（config.json 的 package_label，比如 sasi大亮一 / sasi大亮二），只用于窗口标题和日志文件名
CLOSED_SITES = ("q97", "brl77", "spin77")      # 已关停的台子：读配置时自动跳过（一键升级也会把它们从 config.json 里删掉）
_CLOSED_LOGGED: set = set()


def set_console_title(text: str) -> None:
    """Windows 命令行窗口标题；失败不影响运行。"""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(str(text))
        except Exception:
            pass


def default_package_label() -> str:
    """config.json 里没写 package_label 时：文件夹名以 sasi大亮 开头就用文件夹名，否则不带标签。"""
    folder = os.path.basename(HERE)
    return folder if folder.startswith("sasi大亮") else ""


# ---------------------------------------------------------------------------
# 允许点的批量按钮：写死在代码里，改配置改不掉
# ---------------------------------------------------------------------------
ALLOWED_BATCH = {
    CONFISCATE: {"label": "批量没收", "url_suffix": "/batch_confiscate", "confirm": "确定批量没收选中的提现订单吗？"},
    LOCK:       {"label": "批量锁定", "url_suffix": "/batch_locked",     "confirm": "确定批量禁用用户吗？"},
    PASS:       {"label": "批量通过", "url_suffix": "/batch_pass",       "confirm": "确定批量通过选中的提现订单吗？"},
}
PENDING_STATUS_VALUE = "0"        # 状态下拉框里「待提现」的 value（READ_JS 也是拿它核对）
FILTER_TEXT_FIELDS = ("search", "order_no", "card_number", "start_time", "end_time")
FILTER_SELECT_FIELDS = ("payment_id", "promotion_type_id", "agent_id", "channel_id")
FORBIDDEN_WORDS = ("拒绝", "拉黑", "封号", "重置", "导出", "删除")
SUBMIT_ORDER = (LOCK, CONFISCATE, PASS)   # 20261212c：先批量锁定，再批量没收，最后批量通过

# 表头（按文字认列，不按第几列）。required=必须有；optional=有就读
COLUMNS = {
    "uid": "UID", "agent": "总代", "account_status": "账号状态", "payout": "出款金额",
    "recharge": "总充值", "withdrawn": "总提现", "balance": "提现后余额", "device": "设备",
    "same_device": "同设备数", "status": "状态", "remark": "备注",
}
OPTIONAL_COLUMNS = {"channel": "渠道"}
TAG_COLUMNS = ("标签", "用户类型")     # 20261212c：可选，有就读，用来看是否含「网红」；没有不影响解析

CLICK_WAIT_MS = 8000          # 点一下最多等 8 秒，不连点
EXIT_STALLED = 3              # 整个浏览器真的死了、看门狗强制退出时的退出码（循环运行.bat 会自动重开）
SITE_STUCK_S = 300            # 一个站 5 分钟没有任何进展 = 卡住：关掉这个站的标签页，去下一个台子（不重启）
SITE_MAX_S = 1200             # 一个站一圈最多 20 分钟（就算一直有进展也不能占着不放）
HARD_STALL_MIN_S = 900        # 整个脚本 15 分钟一点进展都没有，才算浏览器真的死了，才强制退出重开
_PROGRESS = {"t": time.time()}
_LOCK = threading.Lock()
# 当前正在审的站（给「站点卡住」守卫线程看的）。fired=True 表示这个站的标签页已被强制关掉。
_SITE: Dict[str, Any] = {"name": None, "t0": 0.0, "last": 0.0, "stuck_s": SITE_STUCK_S, "max_s": SITE_MAX_S,
                         "fired": False, "target": None, "host": "", "reason": ""}
_RUN: Dict[str, Any] = {"done": None, "started": ""}     # 本圈已审完的站（看门狗退出前写进 resume.json）
_DEBUG = {"port": 0}                                      # 浏览器本机调试端口（只用来关掉卡死的标签页）


def touch_progress() -> None:
    now = time.time()
    _PROGRESS["t"] = now
    _SITE["last"] = now


class SiteDeadline(BaseException):
    """一个站卡了 5 分钟：放弃这个站（不是 Exception，免得被中途的 except Exception 吞掉）。"""


def free_local_port() -> int:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def browser_rss_mb(user_data_dir: str) -> Optional[float]:
    """这个浏览器（按 --user-data-dir 认）所有进程占的内存，单位 MB；读不到返回 None（读不到就不按内存重启，只按圈数重启）。
    只读，不碰任何网页。Linux 读 /proc；Windows 用 PowerShell 查 chrome.exe 的 WorkingSet。"""
    key = "--user-data-dir=" + user_data_dir
    try:
        if os.name == "nt":
            import subprocess
            q = user_data_dir.replace("'", "''")
            cmd = ("$s=(Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
                   "Where-Object { $_.CommandLine -like '*--user-data-dir=" + q + "*' } | "
                   "Measure-Object WorkingSetSize -Sum).Sum; if ($s) { [math]::Round($s/1MB) } else { 0 }")
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True,
                                 text=True, timeout=25, creationflags=0x08000000).stdout.strip()
            v = float(out)
            return v if v > 0 else None
        total = 0
        page = os.sysconf("SC_PAGE_SIZE")
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as fh:
                    cmdline = fh.read().decode("utf-8", "replace")
                if key not in cmdline:
                    continue
                with open(f"/proc/{pid}/statm") as fh:
                    total += int(fh.read().split()[1]) * page
            except (OSError, ValueError, IndexError):
                continue
        return round(total / 1048576, 1) if total else None
    except Exception:
        return None


def need_browser_restart(rounds_since_restart: int, every_rounds: int, rss_mb: Optional[float], max_rss_mb: float) -> str:
    """要不要在这一圈开头重启浏览器。返回原因文字，空字符串 = 不用重启。"""
    if every_rounds and rounds_since_restart >= every_rounds:
        return f"已经连续审了 {rounds_since_restart} 圈"
    if max_rss_mb and rss_mb is not None and rss_mb > max_rss_mb:
        return f"浏览器占内存 {rss_mb:.0f}MB，超过 {max_rss_mb:.0f}MB"
    return ""


def _http_get(port: int, path: str, timeout: float = 5.0) -> bytes:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return r.read()


def close_tab_http(port: int, target_id: Optional[str], host: str) -> str:
    """不经过 Playwright（它那边正卡着），直接用浏览器本机调试口关掉这个站的标签页：
    只关这一个标签页，浏览器和别的站的登录都不动。绝不关最后一个标签页。返回说明文字。"""
    if not port:
        return "没有调试端口，没法关标签页"
    try:
        tabs = [t for t in _json.loads(_http_get(port, "/json/list").decode("utf-8", "replace")) if t.get("type") == "page"]
    except Exception as e:
        return f"读不到标签页列表（{type(e).__name__}）"
    mine = [t for t in tabs if target_id and t.get("id") == target_id]
    if not mine and host:
        mine = [t for t in tabs if (urlparse(str(t.get("url") or "")).hostname or "") == host]
    if not mine:
        return "找不到这个站的标签页"
    if len(tabs) <= len(mine):
        return "只剩这一个标签页，不关"
    n = 0
    for t in mine:
        try:
            _http_get(port, "/json/close/" + str(t["id"]))
            n += 1
        except Exception:
            pass
    return f"已关掉 {n} 个标签页"


def begin_site(name: str, host: str, target_id: Optional[str], stuck_s: float = SITE_STUCK_S, max_s: float = SITE_MAX_S) -> None:
    with _LOCK:
        now = time.time()
        _SITE.update(name=name, t0=now, last=now, stuck_s=float(stuck_s), max_s=float(max_s),
                     fired=False, target=target_id, host=host, reason="")


def end_site() -> None:
    with _LOCK:
        _SITE.update(name=None, fired=False, target=None, host="", reason="")


def site_fired() -> bool:
    return bool(_SITE["name"]) and bool(_SITE["fired"])


def site_over(now: Optional[float] = None) -> str:
    """这个站是不是该放弃了：返回原因文字，没超时返回空串。"""
    if not _SITE["name"]:
        return ""
    now = now or time.time()
    if now - _SITE["last"] > _SITE["stuck_s"]:
        return f"{_SITE['stuck_s'] / 60:g}分钟没有任何进展"
    if now - _SITE["t0"] > _SITE["max_s"]:
        return f"这一圈在这个站已经用了 {_SITE['max_s'] / 60:g} 分钟"
    return ""


def raise_if_fired() -> None:
    """守卫线程已经把这个站的标签页关了：别的 except 里发现了就马上放弃这个站。"""
    if site_fired():
        raise SiteDeadline(_SITE.get("reason") or "卡住")


def site_check() -> None:
    """在每一步之间调用：已经被关掉、或者超时了，就放弃这个站。"""
    raise_if_fired()
    why = site_over()
    if why:
        _SITE["reason"] = why
        raise SiteDeadline(why)


def start_site_guard(logger: "Logger") -> None:
    """守卫线程：一个站 5 分钟没有进展（Playwright 某个调用卡死、连超时都不报）时，
    从旁边把这个站的标签页关掉，让卡住的调用报错返回，主线程就能放弃这个站、接着审下一个。不重启、不重新登录。"""
    def run() -> None:
        while True:
            time.sleep(2)
            try:
                with _LOCK:
                    name = _SITE["name"]
                    why = site_over() if name and not _SITE["fired"] else ""
                    if why:
                        _SITE["fired"] = True
                        _SITE["reason"] = why
                        tid, host = _SITE["target"], _SITE["host"]
                if why:
                    msg = close_tab_http(_DEBUG["port"], tid, host)
                    logger.log(f"[{name}] {why}，强制关掉这个站的标签页（{msg}）")
            except Exception:
                pass

    threading.Thread(target=run, daemon=True).start()


def start_watchdog(limit_s: float, logger: "Logger") -> None:
    """整个浏览器真的死了（连关标签页都没用）时才用：超过 limit_s 秒（最少 15 分钟）一点进展都没有，就强制退出，
    循环运行.bat 会自动重开。退出前把卡住的那个站记成「已审过」，重开后跳过它，不重做。"""
    if limit_s <= 0:
        return
    limit_s = max(float(limit_s), HARD_STALL_MIN_S)

    def run() -> None:
        while True:
            time.sleep(5)
            idle = time.time() - _PROGRESS["t"]
            if idle > limit_s:
                try:
                    done = list(_RUN.get("done") or [])
                    if _SITE["name"] and _SITE["name"] not in done:
                        done.append(_SITE["name"])
                    if _RUN.get("done") is not None:
                        save_resume(done, str(_RUN.get("started") or ""))
                except Exception:
                    pass
                try:
                    logger.log(f"看门狗：{int(idle)} 秒没有任何进展，整个浏览器可能真的死了，强制退出（退出码 {EXIT_STALLED}）；重开后会跳过卡住的站")
                except Exception:
                    pass
                os._exit(EXIT_STALLED)

    threading.Thread(target=run, daemon=True).start()


class FatalStop(Exception):
    """要整个停下的错误（表头不对、配置不对）。"""


class PageStuck(Exception):
    """页面卡住，要 F5 重来。"""


class SubmitPending(Exception):
    """确认框已点确定、但页面一直没回来：提交很可能已经发出。这个站这一圈到此为止，不再动它，请回后台核对。"""


class BrowserDead(Exception):
    """浏览器窗口被关掉/崩溃了，整个脚本退出（退出码 3），循环运行.bat 会自动重开。"""


def is_browser_dead(e: BaseException) -> bool:
    if site_fired():       # 是我们自己关的这个站的标签页，不是浏览器死了
        return False
    m = str(e)
    return "has been closed" in m or "Target closed" in m or "Browser closed" in m or "Connection closed" in m


class FastPathMiss(Exception):
    """快速刷新核对没过：不要紧，退回完整流程（重进裸网址 → 选 100 条 → 清筛选 → 待提现 → 搜索）。"""


class SiteSkip(Exception):
    """这个站这一圈跳过（登录不上、页面结构不一样、打不开），不影响别的站。"""


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
DEFAULT_CONFIG: Dict[str, Any] = {
    "sites_file": "sites.txt",
    "login": {"username": "", "password": "", "otp": ""},
    "site_overrides": {},
    "sites": [],
    "rules": {},
    "manual_login_wait_s": 300,
    "loop_interval_s": 60,
    "browser_zoom_percent": 75,
    "user_data_dir": "browser-profile",
    "log_dir": "logs",
    "browser_channel": "",
    "proxy": "",
    "page_timeout_s": 30,                 # 旧项：20261212c 起只用于「提交后等页面回来」，不再用于打开页面
    "page_goto_timeout_ms": 15000,        # 20261212c：打开页面 / 常规页面加载最多等这么多毫秒（原来 30000）
    "max_reloads_per_round": 3,           # 旧项：20261212c 起改看 max_reload_retries_per_round
    "max_reload_retries_per_round": 1,    # 20261212c：一个站一圈里卡住/打开超时后，最多 F5 重来这么多次；再不行就跳过本站
    "flaky_cooldown_fail_threshold": 3,   # 20261212c：某站连续这么多圈打开超时/打不开 -> 进入冷却（<=0 关闭冷却）
    "flaky_cooldown_skip_rounds": 2,      # 20261212c：冷却期间跳过这么多圈，之后再试
    "timezone_offset_hours": 4,
    "stall_exit_s": 900,
    "site_stuck_s": 300,
    "site_max_s": 1200,
    "payout_column_fallback": "",
    "fast_path": True,                    # 上一圈这个站审得干净 → 这一圈直接打开带参数的待提现网址（1 次加载），核对不过自动退回完整流程
    "full_reset_every_rounds": 10,        # 每隔多少圈强制整套完整设置一次（0=不强制）
    "browser_restart_every_rounds": 5,    # 每审完这么多圈就重启一次浏览器释放内存（登录保存在 browser-profile，不会掉；0=不重启）
    "left_overdue_minutes": 10,           # 「留给你」的单超过这么多分钟还没处理 → 红标提醒（<=0 关闭；只记本地小文件，0 网络请求、0 等待）
    "browser_max_rss_mb": 3000,           # 浏览器总内存超过这么多 MB，下一圈开头也重启（0=不看内存；读不到内存就忽略）
}
SITE_DEFAULTS: Dict[str, Any] = {
    "enabled": True,
    "withdraw_path": "/pay/withdraws",
    "login_path": "/session/new",
    "username": "",
    "password": "",
    "otp": "",
    "page_size": "100",
}
PLACEHOLDERS = {"", "填账号", "填密码", "在这里填账号", "在这里填密码", "账号", "密码"}


def deep_merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def site_name_from_host(host: str) -> str:
    """admin-xxxx.s7p.games -> s7p；admin.xxxx.ok7.game -> ok7；agent-xxxx.njr.game -> njr"""
    labels = [x for x in (host or "").lower().split(".") if x]
    return labels[-2] if len(labels) >= 2 else (host or "")


def norm_base_url(text: str) -> str:
    t = (text or "").strip().rstrip("/")
    if t and "://" not in t:
        t = "https://" + t
    u = urlparse(t)
    local = u.hostname in ("127.0.0.1", "localhost")      # 只给本机测试用
    if not u.hostname or not (u.scheme == "https" or (local and u.scheme == "http")):
        raise FatalStop(f"网址不对：{text}（要 https:// 开头的后台地址）")
    return f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")


def read_sites_file(path: str) -> List[str]:
    """sites.txt：一行一个后台网址（可以不带 https://），# 开头的行和空行不算。"""
    out: List[str] = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            out.append(norm_base_url(line.split()[0]))
    return out


def closed_site_code(name: str, host: str) -> str:
    """台子名（或网址里的站名）是已关停的台子就返回它的名字，否则返回空字符串。"""
    for c in ((name or "").strip().lower(), site_name_from_host(host).lower()):
        if c in CLOSED_SITES:
            return c
    return ""


def load_config(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8-sig") as f:
        cfg = deep_merge(DEFAULT_CONFIG, json.load(f))
    raw_sites: List[Dict[str, Any]] = []
    sf = cfg.get("sites_file") or ""
    if sf:
        sp = sf if os.path.isabs(sf) else os.path.join(os.path.dirname(os.path.abspath(path)), sf)
        if os.path.exists(sp):
            raw_sites += [{"base_url": u} for u in read_sites_file(sp)]
        elif not cfg.get("sites"):
            raise FatalStop(f"找不到站点名单 {sp}")
    raw_sites += list(cfg.get("sites") or [])
    shared = {k: v for k, v in (cfg.get("login") or {}).items() if not str(k).startswith("_")}
    overrides = {str(k).strip().lower().rstrip("/").replace("https://", ""): v
                 for k, v in (cfg.get("site_overrides") or {}).items() if not str(k).startswith("_")}
    sites: List[Dict[str, Any]] = []
    seen = set()
    for s in raw_sites:
        base = norm_base_url(str(s.get("base_url", "")))
        host = urlparse(base).hostname or ""
        if host in seen:
            continue
        seen.add(host)
        closed = closed_site_code(str(s.get("name") or ""), host)
        if closed:
            if closed not in _CLOSED_LOGGED:
                _CLOSED_LOGGED.add(closed)
                print(f"{closed} 台子已关停，跳过。")
            continue
        merged = deep_merge(SITE_DEFAULTS, shared)
        merged = deep_merge(merged, s)
        name = str(s.get("name") or site_name_from_host(host))
        ov = overrides.get(host) or overrides.get(name.lower()) or {}
        merged = deep_merge(merged, {k: v for k, v in ov.items() if not str(k).startswith("_") and v != ""})
        merged["base_url"] = base
        merged["host"] = host
        merged["name"] = name
        merged["page_size"] = str(merged.get("page_size") or "100")
        sites.append(merged)
    names = [x["name"] for x in sites]
    for x in sites:
        if names.count(x["name"]) > 1:
            x["name"] = x["host"]
    cfg["sites"] = sites
    rules.merge_rules(cfg.get("rules"))
    return cfg


def is_placeholder(v: str) -> bool:
    return str(v or "").strip() in PLACEHOLDERS


# ---------------------------------------------------------------------------
# 表格解析
# ---------------------------------------------------------------------------
def norm_header(h: str) -> str:
    return "".join((h or "").replace("⥮", "").split())


def build_column_map(headers: Sequence[str], payout_fallback: str = "") -> Dict[str, int]:
    """payout_fallback：表里没有「出款金额」列时用哪一列代替（config 的 payout_column_fallback，默认空=不代替，跳过这个站）。"""
    normed = [norm_header(h) for h in headers]
    out: Dict[str, int] = {}
    for key, text in list(COLUMNS.items()) + list(OPTIONAL_COLUMNS.items()):
        idx = [i for i, h in enumerate(normed) if h == text]
        if not idx and key == "payout" and payout_fallback:
            idx = [i for i, h in enumerate(normed) if h == norm_header(payout_fallback)]
        if len(idx) > 1:
            raise SiteSkip(f"表头「{text}」出现了 {len(idx)} 次，认不准列，这个站跳过")
        if idx:
            out[key] = idx[0]
        elif key in COLUMNS:
            raise SiteSkip(f"页面结构不一样：表头里找不到「{text}」列（可能被列设置隐藏了），这个站跳过。现在的表头：{normed}")
    return out


def parse_rows(headers: Sequence[str], raw_rows: Sequence[Dict[str, Any]], payout_fallback: str = "") -> List[Row]:
    cmap = build_column_map(headers, payout_fallback)
    out: List[Row] = []
    for rr in raw_rows:
        cells = rr.get("cells") or []
        if not rr.get("wid"):
            continue

        def cell(k: str) -> str:
            i = cmap.get(k)
            return " ".join(str(cells[i]).split()) if i is not None and i < len(cells) else ""

        raw = {COLUMNS.get(k, OPTIONAL_COLUMNS.get(k, k)): cell(k) for k in cmap}
        tag_idx = [i for i, h in enumerate(headers) if norm_header(h) in TAG_COLUMNS]
        out.append(Row(
            wid=str(rr["wid"]).strip(),
            uid=cell("uid"),
            agent=cell("agent"),
            account_status=cell("account_status"),
            payout=rules.to_dec(cell("payout")),
            recharge=rules.to_dec(cell("recharge")),
            withdrawn=rules.to_dec(cell("withdrawn")),
            balance=rules.to_dec(cell("balance")),
            device=cell("device"),
            same_device=rules.to_dec(cell("same_device")),
            status=cell("status"),
            remark=cell("remark"),
            channel=cell("channel"),
            tags=" ".join(" ".join(str(cells[i]).split()) for i in tag_idx if i < len(cells)),
            raw=dict(raw, cb_uid=str(rr.get("cb_uid") or ""), checked=str(bool(rr.get("checked")))),
        ))
    return out


# 读表用的 JS：用 textContent（隐藏也读得到），不点任何东西
READ_JS = r"""
() => {
  const tables = [...document.querySelectorAll('table')].filter(t => t.querySelector('thead th[data-column-key]'));
  if (tables.length !== 1) return {error: 'table_count_' + tables.length};
  const t = tables[0];
  const headers = [...t.querySelectorAll('thead tr:first-child > th')].map(th => (th.textContent || '').trim());
  const rows = [...t.querySelectorAll('tbody > tr')].map(tr => {
    const cb = tr.querySelector('input[type=checkbox][name="ids[]"]');
    return {
      wid: cb ? cb.value : null,
      cb_uid: cb ? (cb.dataset.userId || '') : '',
      checked: cb ? cb.checked : false,
      cells: [...tr.children].map(td => (td.textContent || '').replace(/\s+/g, ' ').trim()),
    };
  });
  let pageNo = null, pageTotal = null;
  const m = (document.body.innerText || '').match(/第\s*(\d+)\s*\/\s*(\d+)\s*页/);
  if (m) { pageNo = +m[1]; pageTotal = +m[2]; }
  const st = document.querySelector('form[action$="/pay/withdraws"][method=get] select[name=status]');
  const sz = document.querySelector('select[name=size]');
  const nxt = document.querySelector('nav.pagy a[aria-label="Next"]');
  return {headers, rows, pageNo, pageTotal,
          statusValue: st ? st.value : null, sizeValue: sz ? sz.value : null,
          hasNext: !!(nxt && nxt.getAttribute('href') && nxt.getAttribute('aria-disabled') !== 'true')};
}
"""

# 快速刷新后核对筛选区：只有 1 个搜索表单，且除了「状态」以外的筛选全是空的（只读，不点任何东西）
FAST_CHECK_JS = r"""
(names) => {
  const forms = [...document.querySelectorAll('form[action$="/pay/withdraws"][method=get]')]
    .filter(f => f.querySelector('input[type=submit][value="搜索"]'));
  if (forms.length !== 1) return {formCount: forms.length, dirty: [], hasStatus: false};
  const f = forms[0];
  const dirty = [];
  for (const n of names) {
    const e = f.querySelector('[name="' + n + '"]');
    if (e && e.value !== '') dirty.push(n);
  }
  return {formCount: 1, dirty: dirty, hasStatus: !!f.querySelector('select[name=status]')};
}
"""

FLASH_JS = r"""
() => [...document.querySelectorAll('[role=alert], .alert, .toast, #flash, [id*=flash]')]
  .filter(e => !e.closest('dialog')).map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean).slice(0, 3)
"""


# ---------------------------------------------------------------------------
# 一圈的结果
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 20261212c：对付网络抽风站（打开超时 15 秒、当圈最多 F5 重来 1 次、连续抽风自动冷却）
# ---------------------------------------------------------------------------
def page_goto_timeout_ms(cfg: Dict[str, Any]) -> int:
    """打开页面 / 常规页面加载的超时（毫秒）。默认 15000；config 里写 page_goto_timeout_ms 可改。"""
    try:
        v = int(float(cfg.get("page_goto_timeout_ms", 15000) or 15000))
    except (TypeError, ValueError):
        v = 15000
    return v if v > 0 else 15000


def max_reload_retries(cfg: Dict[str, Any]) -> int:
    """一个站一圈里卡住后最多 F5 重来几次。默认 1。"""
    try:
        v = int(cfg.get("max_reload_retries_per_round", 1))
    except (TypeError, ValueError):
        v = 1
    return max(0, v)


def submitted_any(res: "SiteResult") -> bool:
    return any(res.done.get(k) for k in (CONFISCATE, LOCK, PASS))


_OPEN_FAIL_WORDS = ("Timeout", "timeout", "打不开", "ERR_", "net::", "NS_ERROR")


def is_open_failure(res: "SiteResult") -> bool:
    """这一圈这个站是不是「页面打开/加载超时、打不开」。
    只看打开阶段：这一圈已经提交过单的（提交后页面没回来等）不算；正常无单、登录不上、留给你都不算。"""
    if res is None or submitted_any(res):
        return False
    if getattr(res, "open_failed", False):
        return True
    if res.finished:
        return False
    text = " ".join(res.errors or [])
    if "提交" in text:
        return False
    return any(w in text for w in _OPEN_FAIL_WORDS)


class FlakyCooldown:
    """按站点记连续「打开失败」的圈数。连续 threshold 圈失败 -> 接下来跳过 skip_rounds 圈；
    冷却完再试：打开成功 -> 清零、恢复每圈必看；仍然失败 -> 再冷却 skip_rounds 圈。"""

    def __init__(self, cfg: Dict[str, Any]):
        try:
            self.threshold = int(cfg.get("flaky_cooldown_fail_threshold", 3))
        except (TypeError, ValueError):
            self.threshold = 3
        try:
            self.skip_rounds = int(cfg.get("flaky_cooldown_skip_rounds", 2))
        except (TypeError, ValueError):
            self.skip_rounds = 2
        self.fails: Dict[str, int] = {}
        self.cooldown: Dict[str, int] = {}     # 站 -> 还要跳过几圈
        self.probing: set = set()              # 冷却刚结束、这一圈是「再试一次」的站

    @property
    def enabled(self) -> bool:
        return self.threshold > 0 and self.skip_rounds > 0

    def skip_this_round(self, name: str) -> Optional[str]:
        """本圈要不要跳过这个站。要跳过就返回日志文字，并扣掉一次冷却。"""
        if not self.enabled:
            return None
        left = self.cooldown.get(name, 0)
        if left <= 0:
            return None
        self.cooldown[name] = left - 1
        if left - 1 <= 0:
            self.cooldown.pop(name, None)
            self.probing.add(name)
        n = self.fails.get(name, self.threshold)
        return f"[{name}] 连续 {n} 圈打开超时，冷却跳过本圈（剩余 {left} 圈）"

    def record(self, name: str, failed: bool) -> Optional[str]:
        """记下这个站这一圈的结果。返回要打印的日志（进入冷却时），没有就 None。"""
        if not self.enabled:
            return None
        was_probe = name in self.probing
        self.probing.discard(name)
        if not failed:
            self.fails.pop(name, None)
            self.cooldown.pop(name, None)
            return f"[{name}] 冷却后重新打开成功，恢复每圈必看" if was_probe else None
        self.fails[name] = self.fails.get(name, 0) + 1
        if was_probe or self.fails[name] >= self.threshold:
            self.cooldown[name] = self.skip_rounds
            if was_probe:
                return f"[{name}] 冷却后再打开仍然失败，再次冷却（接下来跳过 {self.skip_rounds} 圈）"
            return f"[{name}] 连续 {self.fails[name]} 圈打开超时，进入冷却（接下来跳过 {self.skip_rounds} 圈）"
        return None


@dataclass
class SiteResult:
    site: str
    done: Dict[str, List[Row]] = field(default_factory=lambda: {CONFISCATE: [], LOCK: [], PASS: []})
    left: List[Tuple[Row, Decision]] = field(default_factory=list)
    blank_agent: int = 0
    errors: List[str] = field(default_factory=list)
    table: List[Tuple[Row, Decision]] = field(default_factory=list)
    pages: int = 0
    finished: bool = False
    fast_used: int = 0          # 这一圈走快速刷新成功的次数
    fast_fallbacks: int = 0     # 快速刷新核对没过、退回完整流程的次数
    open_failed: bool = False   # 20261212c：这一圈这个站因为打开/加载超时、打不开而没审完（冷却计数用）
    left_info: Dict[str, Any] = field(default_factory=dict)   # 订单id -> LO.LeftInfo（首次发现时间、已等分钟、是否超时）


def summary_text(res: SiteResult, dry_run: bool) -> str:
    verb = "计划" if dry_run else ""
    if res.errors and res.errors[0].startswith("跳过这个站") and not res.table:
        return f"[{res.site}] {res.errors[0]}"
    lines = [f"[{res.site}] {verb}没收 {len(res.done[CONFISCATE])} 单，{verb}锁定 {len(res.done[LOCK])} 单，"
             f"{verb}通过 {len(res.done[PASS])} 单；空总代没动 {res.blank_agent} 单；留给你 {len(res.left)} 单。"
             + ("" if res.finished else "（这一圈没审完）")]
    if res.left:
        lines.append("  留给你的：")
        for row, dec in res.left:
            info = (res.left_info or {}).get(row.wid)
            tag = info.tag() if info is not None else ""
            lines.append(f"    UID {row.uid}  出款 {rules.fmt(row.payout)}  原因：{dec.reason}" + (f"  {tag}" if tag else ""))
    if res.errors:
        lines.append("  出错：")
        for e in res.errors:
            lines.append(f"    {e}")
    return "\n".join(lines)


def round_total_text(results: Sequence[SiteResult], dry_run: bool) -> str:
    verb = "计划" if dry_run else ""
    n = lambda k: sum(len(r.done[k]) for r in results)   # noqa: E731
    skipped = [r.site for r in results if r.errors and any(e.startswith("跳过这个站") for e in r.errors)]
    lines = [f"本圈合计（{len(results)} 个站）：{verb}没收 {n(CONFISCATE)}，{verb}锁定 {n(LOCK)}，{verb}通过 {n(PASS)}；"
             f"空总代没动 {sum(r.blank_agent for r in results)}；留给你 {sum(len(r.left) for r in results)}。"]
    if skipped:
        lines.append(f"跳过的站 {len(skipped)} 个：" + "、".join(skipped))
    errs = [r.site for r in results if r.errors and r.site not in skipped]
    if errs:
        lines.append("有出错的站：" + "、".join(errs))
    return "\n".join(lines)


def left_items(res: SiteResult) -> List[Dict[str, Any]]:
    """这个站这一圈的留单，整理成 LeftTracker 要的格式（唯一键 = 订单id wid，站点另外拼）。"""
    return [{"key": str(row.wid), "uid": str(row.uid), "order_no": str(row.wid),
             "amount": rules.fmt(row.payout), "reason": dec.reason} for row, dec in res.left]


def site_review_clean(res: SiteResult, deadline_hit: bool, tab_dead: bool, fatal: Any) -> bool:
    """这个站这一圈是不是「完整正常审完」：没审完 / 有错 / 跳过 / 卡住 / 整体出错停下，都不算（旧计时保留，不清零）。"""
    return bool(res.finished and not res.errors and not deadline_hit and not tab_dead and not fatal)


def track_left(tracker: Any, site: str, res: SiteResult, deadline_hit: bool, tab_dead: bool, fatal: Any) -> Dict[str, Any]:
    """记录这个站这一圈的留单首次发现时间，返回 {订单id: LeftInfo}。任何异常都当没有（不影响审单）。"""
    try:
        return tracker.observe_site(site, left_items(res), site_review_clean(res, deadline_hit, tab_dead, fatal))
    except Exception:
        return {}


def overdue_text(all_res: Sequence[SiteResult], minutes: float) -> str:
    """圈末「🔴 超时未处理」区块（纯文本）；没有超时单或功能关闭时返回空串。"""
    infos: List[Any] = []
    for r in all_res:
        infos.extend((r.left_info or {}).values())
    return LO.overdue_block(infos, minutes)


def decision_line(row: Row, dec: Decision) -> str:
    return (f"UID {row.uid:<9} 订单{row.wid:<9} 出款 {rules.fmt(row.payout):>7} 充值 {rules.fmt(row.recharge):>7} "
            f"提现 {rules.fmt(row.withdrawn):>7} 余额 {rules.fmt(row.balance):>7} 设备 {row.device} 同设备 {rules.fmt(row.same_device)} "
            f"总代「{row.agent}」 账号 {row.account_status} 备注「{row.remark[:30]}」 -> {dec.action}（规则{dec.rule}：{dec.reason}）")


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------
class Logger:
    def __init__(self, cfg: Dict[str, Any]):
        self.dir = os.path.join(HERE, cfg["log_dir"])
        os.makedirs(self.dir, exist_ok=True)
        self.tz = timezone(timedelta(hours=float(cfg.get("timezone_offset_hours", 4))))

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def path(self) -> str:
        if PACKAGE_LABEL:
            return os.path.join(self.dir, f"{PACKAGE_LABEL}-{self.now():%Y%m%d}.log")
        return os.path.join(self.dir, f"s7p审核-{self.now():%Y%m%d}.log")

    def log(self, msg: str, echo: bool = True) -> None:
        touch_progress()
        line = f"[{self.now():%H:%M:%S}] {msg}"
        if echo:
            shown = LO.colorize_overdue(line)       # 黑窗口里超时的行红底白字（输出不是控制台时原样）
            try:
                print(shown, flush=True)
            except UnicodeEncodeError:
                print(shown.encode("gbk", "replace").decode("gbk"), flush=True)
        with open(self.path(), "a", encoding="utf-8") as f:
            f.write(LO.strip_ansi(line) + "\n")        # 日志文件永远是纯文本：不写 ANSI 转义符


RESUME_MAX_AGE_S = 3600


def resume_path() -> str:
    return os.path.join(HERE, "resume.json")


def load_resume() -> Dict[str, Any]:
    """浏览器崩溃/卡死后重开：接着上一圈没审完的站往下审，不从头再来（resume.json 超过 1 小时就不用）。"""
    try:
        with open(resume_path(), encoding="utf-8") as f:
            d = json.load(f)
        if time.time() - float(d.get("t", 0)) < RESUME_MAX_AGE_S and isinstance(d.get("done"), list):
            return d
    except Exception:
        pass
    return {}


def save_resume(done: Sequence[str], started: str) -> None:
    try:
        with open(resume_path(), "w", encoding="utf-8") as f:
            json.dump({"t": time.time(), "started": started, "done": list(done)}, f, ensure_ascii=False)
    except OSError:
        pass


def clear_resume() -> None:
    try:
        os.remove(resume_path())
    except OSError:
        pass


def stop_requested() -> bool:
    return os.path.exists(os.path.join(HERE, "stop.txt"))


# ---------------------------------------------------------------------------
# 浏览器操作
# ---------------------------------------------------------------------------
class SiteReviewer:
    def __init__(self, cfg: Dict[str, Any], site: Dict[str, Any], page: Any, logger: Logger, dry_run: bool,
                 interactive: bool, fast_ok: bool = False):
        self.cfg = cfg
        self.site = site
        self.page = page
        self.L = logger
        self.dry_run = dry_run
        self.interactive = interactive
        self.rules = rules.merge_rules(cfg.get("rules"))
        self.timeout_ms = page_goto_timeout_ms(cfg)                  # 20261212c：打开/加载 15 秒
        self.submit_timeout_ms = int(float(cfg.get("page_timeout_s", 30)) * 1000)   # 提交后等页面回来：保持原来的 30 秒
        self.expect_confirm: Optional[str] = None
        self.res: Optional[SiteResult] = None
        self.inflight: Optional[Tuple[str, str]] = None      # 正在点的批量按钮（标签页被关时用来提醒回后台核对）
        self.dialog_events: List[Tuple[str, str, str]] = []
        self.fast_ok = bool(fast_ok)      # 上一圈这个站审得干净才为 True；这一圈只要出过一次错就变回 False
        page.on("dialog", self._on_dialog)

    # ---- 原生弹窗：只认一模一样的确认文字，一次性 ----
    def _on_dialog(self, d: Any) -> None:
        msg = (d.message or "").strip()
        exp = self.expect_confirm
        try:
            if (d.type == "confirm" and exp and msg == exp and not any(w in msg for w in FORBIDDEN_WORDS)
                    and not self.dry_run):
                self.expect_confirm = None
                d.accept()
                self.dialog_events.append(("确定", d.type, msg))
            else:
                d.dismiss()
                self.dialog_events.append(("取消", d.type, msg))
        except Exception as e:      # 弹窗已经没了
            self.dialog_events.append(("出错", d.type, f"{msg} {e}"))

    # ---- 基础 ----
    def url(self, path: str) -> str:
        return self.site["base_url"] + path

    def on_login_page(self) -> bool:
        p = self.page
        try:
            if self.site["login_path"] in urlparse(p.url).path:
                return True
            return p.locator('input[name="password"]').count() > 0 and p.locator('input[name="email_address"]').count() > 0
        except Exception:
            return False

    def wait_loaded(self) -> None:
        self.page.wait_for_load_state("load", timeout=self.timeout_ms)

    def login_if_needed(self) -> None:
        p = self.page
        if not self.on_login_page():
            return
        user, pwd, otp = self.site.get("username", ""), self.site.get("password", ""), self.site.get("otp", "")
        if not is_placeholder(user) and not is_placeholder(pwd):
            self.L.log(f"[{self.site['name']}] 出现登录页，用 config.json 里的账号自动登录")
            p.locator('input[name="email_address"]').fill(user, timeout=CLICK_WAIT_MS)
            p.locator('input[name="password"]').fill(pwd, timeout=CLICK_WAIT_MS)
            if otp and p.locator('input[name="otp"]').count():
                p.locator('input[name="otp"]').fill(str(otp), timeout=CLICK_WAIT_MS)
            btn = p.locator('form button[type="submit"]', has_text="登录")
            if btn.count() != 1:
                raise SiteSkip("登录页找不到唯一的「登录」按钮（页面结构不一样）")
            try:
                with p.expect_navigation(timeout=self.timeout_ms):
                    btn.click(timeout=CLICK_WAIT_MS)
                p.wait_for_load_state("load", timeout=self.timeout_ms)
            except Exception:
                pass
            p.wait_for_timeout(1000)
            if self.on_login_page():
                raise SiteSkip("用 config.json 的账号登录没成功（账号密码不对、要验证码，或这个站账号不一样），这一圈跳过")
            self.L.log(f"[{self.site['name']}] 登录成功")
            return
        wait_s = float(self.cfg.get("manual_login_wait_s", 300) or 0)
        if wait_s <= 0:
            raise SiteSkip("没填账号密码，登录不上，这一圈跳过")
        self.L.log(f"[{self.site['name']}] 账号密码没填，请在浏览器里手动登录，最多等 {wait_s:g} 秒……")
        end = time.time() + wait_s
        while time.time() < end and self.on_login_page():
            touch_progress()
            if stop_requested():
                raise SiteSkip("收到停止信号")
            p.wait_for_timeout(2000)
        if self.on_login_page():
            raise SiteSkip(f"{wait_s:g} 秒内没登录上，这一圈跳过")
        self.L.log(f"[{self.site['name']}] 已登录")

    def read(self) -> Dict[str, Any]:
        touch_progress()
        data = self.page.evaluate(READ_JS)
        if data.get("error"):
            raise PageStuck(f"读不到提现订单表格（{data['error']}）")
        return data

    # ---- 每次的设置：状态=待提现，清空用户ID，100条/页，搜索点两下 ----
    def fast_setup(self) -> Dict[str, Any]:
        """快速刷新：直接打开 /pay/withdraws?status=0&size=100（只读的 GET 网址，和筛选表单点「搜索」出来的是同一个列表），
        只加载 1 次。任何一项核对不过都抛 FastPathMiss，由 setup() 退回完整流程。不点任何按钮。"""
        p = self.page
        size = self.site["page_size"]
        wp = self.site["withdraw_path"]
        try:
            resp = p.goto(self.url(wp) + "?status=" + PENDING_STATUS_VALUE + "&size=" + size,
                          timeout=self.timeout_ms, wait_until="domcontentloaded")
        except Exception as e:
            if is_browser_dead(e):
                raise BrowserDead(str(e)[:120])
            raise FastPathMiss(f"打开失败 {type(e).__name__}: {str(e).splitlines()[0][:80]}")
        if resp is not None and resp.status >= 400:
            raise FastPathMiss(f"HTTP {resp.status}")
        site_check()
        if self.on_login_page():
            raise FastPathMiss("出现登录页")
        if wp not in urlparse(p.url).path:
            raise FastPathMiss("没停在提现订单页")
        try:
            p.wait_for_selector('table thead th[data-column-key]', state="attached", timeout=self.timeout_ms)
            p.wait_for_selector('form[action$="/pay/withdraws"][method="get"] input[type="submit"][value="搜索"]',
                                state="attached", timeout=self.timeout_ms)
        except Exception as e:
            if is_browser_dead(e):
                raise BrowserDead(str(e)[:120])
            raise FastPathMiss("表格/筛选区没出来")
        chk = p.evaluate(FAST_CHECK_JS, list(FILTER_TEXT_FIELDS + FILTER_SELECT_FIELDS))
        if chk.get("formCount") != 1 or not chk.get("hasStatus"):
            raise FastPathMiss("找不到唯一的搜索筛选区")
        if chk.get("dirty"):
            raise FastPathMiss("筛选没清干净：" + "、".join(chk["dirty"]))
        try:
            data = self.read()
        except PageStuck as e:
            raise FastPathMiss(str(e))
        if data.get("statusValue") != PENDING_STATUS_VALUE:
            raise FastPathMiss(f"状态不是待提现（现在是 {data.get('statusValue')}）")
        if data.get("sizeValue") != size:
            raise FastPathMiss(f"每页条数是 {data.get('sizeValue')}，不是 {size}")
        return data

    def setup(self) -> Dict[str, Any]:
        name = self.site["name"]
        if self.fast_ok:
            try:
                data = self.fast_setup()
                if self.res is not None:
                    self.res.fast_used += 1
                return data
            except (FatalStop, SiteSkip, BrowserDead):
                raise
            except Exception as e:
                raise_if_fired()
                if is_browser_dead(e):
                    raise BrowserDead(str(e)[:120])
                self.fast_ok = False        # 这一圈后面都走完整流程
                if self.res is not None:
                    self.res.fast_fallbacks += 1
                self.L.log(f"[{name}] 快速刷新核对没过（{str(e)[:120]}），退回完整流程")
        return self.full_setup()

    def settle(self) -> None:
        """快速刷新只等到 DOM 出来；要勾选/点批量按钮之前，先等页面脚本都加载完（和原来一样等 load）。"""
        self.page.wait_for_load_state("load", timeout=self.timeout_ms)

    def full_setup(self) -> Dict[str, Any]:
        p = self.page
        name = self.site["name"]
        try:
            try:
                resp = p.goto(self.url(self.site["withdraw_path"]), timeout=self.timeout_ms, wait_until="load")
            except Exception as e0:
                if "interrupted by another navigation" not in str(e0):
                    raise
                # 上一步提交的页面还在跳转：等它跳完再进，不要硬打断
                try:
                    p.wait_for_load_state("load", timeout=self.timeout_ms)
                except Exception:
                    pass
                p.wait_for_timeout(2000)
                resp = p.goto(self.url(self.site["withdraw_path"]), timeout=self.timeout_ms, wait_until="load")
        except Exception as e:
            if is_browser_dead(e):
                raise BrowserDead(str(e)[:120])
            if "ERR_HTTP_RESPONSE_CODE_FAILURE" in str(e) or "ERR_NAME_NOT_RESOLVED" in str(e) or "ERR_CONNECTION" in str(e):
                raise SiteSkip(f"打不开后台（{str(e).splitlines()[0][:100]}）")
            raise
        if resp is not None and resp.status >= 400:
            raise SiteSkip(f"打不开后台（HTTP {resp.status}）")
        site_check()
        self.login_if_needed()
        if self.site["withdraw_path"] not in urlparse(p.url).path:
            p.goto(self.url(self.site["withdraw_path"]), timeout=self.timeout_ms, wait_until="load")
            self.login_if_needed()
        site_check()
        self.apply_zoom()
        size = self.site["page_size"]
        sz = p.locator('select[name="size"]')
        if sz.count() == 1 and sz.input_value(timeout=CLICK_WAIT_MS) != size:
            with p.expect_navigation(timeout=self.timeout_ms):
                sz.select_option(size, timeout=CLICK_WAIT_MS)     # 这个下拉框选了会自己提交
            self.wait_loaded()
        for n in (1, 2):
            site_check()
            form = p.locator('form[action$="/pay/withdraws"][method="get"]').filter(
                has=p.locator('input[type="submit"][value="搜索"]'))
            if form.count() != 1:
                raise SiteSkip("页面结构不一样：找不到提现订单的搜索筛选区，这个站跳过")
            for nm in ("search", "order_no", "card_number", "start_time", "end_time"):
                loc = form.locator(f'input[name="{nm}"]')
                if loc.count() == 1 and loc.input_value() != "":
                    loc.fill("", timeout=CLICK_WAIT_MS)
            for nm in ("payment_id", "promotion_type_id", "agent_id", "channel_id"):
                loc = form.locator(f'select[name="{nm}"]')
                if loc.count() == 1 and loc.input_value() != "":
                    loc.select_option("", timeout=CLICK_WAIT_MS)
            st = form.locator('select[name="status"]')
            if st.count() != 1:
                raise PageStuck("找不到状态下拉框")
            st.select_option(label=self.rules["pending_status_text"], timeout=CLICK_WAIT_MS)
            btn = form.locator('input[type="submit"][value="搜索"]')
            with p.expect_navigation(timeout=self.timeout_ms):
                btn.click(timeout=CLICK_WAIT_MS)
            self.wait_loaded()
            self.login_if_needed()
        data = self.read()
        if data.get("statusValue") != "0":
            raise PageStuck(f"状态没选上待提现（现在是 {data.get('statusValue')}）")
        if data.get("sizeValue") not in (None, size):
            self.L.log(f"[{name}] 注意：每页条数是 {data.get('sizeValue')}，不是 {size}（照样每页都审）")
        return data

    def apply_zoom(self) -> None:
        """75% 缩放：启动前已写进浏览器配置（和 APEX 一样），这里不再动页面。"""
        # CSS zoom 会让勾选框点击变慢、坐标不准，所以不用；缩放只靠浏览器配置（有界面时生效）。
        return

    def goto_page(self, target: int) -> Dict[str, Any]:
        """从第 1 页点「>」翻到第 target 页。"""
        data = self.read()
        cur = data.get("pageNo") or 1
        while cur < target:
            site_check()
            if not data.get("hasNext"):
                break
            nxt = self.page.locator('nav.pagy a[aria-label="Next"]')
            if nxt.count() != 1:
                break
            with self.page.expect_navigation(timeout=self.timeout_ms):
                nxt.click(timeout=CLICK_WAIT_MS)
            self.wait_loaded()
            self.login_if_needed()
            data = self.read()
            new = data.get("pageNo") or cur
            if new <= cur:
                raise PageStuck(f"翻页没反应（停在第 {cur} 页）")
            cur = new
        if data.get("statusValue") != "0":
            raise PageStuck("翻页后状态筛选丢了")
        return data

    # ---- 勾选 ----
    def checked_wids(self) -> List[str]:
        return self.page.evaluate("() => [...document.querySelectorAll('input[name=\"ids[]\"]:checked')].map(c => c.value)")

    def uncheck_all(self) -> None:
        for wid in self.checked_wids():
            cb = self.page.locator(f'input[type="checkbox"][name="ids[]"][value="{wid}"]')
            if cb.count() == 1:
                cb.click(timeout=CLICK_WAIT_MS)
        if self.checked_wids():
            raise PageStuck("取消勾选没成功")

    def tick(self, row: Row) -> None:
        site_check()
        cb = self.page.locator(f'input[type="checkbox"][name="ids[]"][value="{row.wid}"]')
        if cb.count() != 1:
            raise RuntimeError(f"找不到 UID {row.uid} 的勾选框")
        if (cb.get_attribute("data-user-id") or "").strip() != row.uid:
            raise RuntimeError(f"勾选框的 UID 对不上（{row.uid}）")
        if not cb.is_checked():
            cb.click(timeout=CLICK_WAIT_MS)      # 只点一下
        self.page.wait_for_timeout(150)
        if not cb.is_checked():
            raise RuntimeError(f"UID {row.uid} 没勾上")

    # ---- 提交一批 ----
    def submit_batch(self, kind: str, rows: List[Row], res: SiteResult) -> bool:
        """返回 True=页面已经提交/变化，需要重新设置。"""
        spec = ALLOWED_BATCH.get(kind)
        if spec is None:
            raise FatalStop(f"不允许的动作 {kind}")
        name = self.site["name"]
        uids = "、".join(r.uid for r in rows)
        if self.dry_run:
            self.L.log(f"[{name}] 【只看】本该点「{spec['label']}」{len(rows)} 单：{uids}")
            res.done[kind].extend(rows)
            return False
        p = self.page
        self.settle()
        self.uncheck_all()
        try:
            for r in rows:
                self.tick(r)
            # 提交前复核：勾上的 = 要提交的；每一行重新读、重新判，动作不变
            data = self.read()
            now_rows = {r.wid: r for r in parse_rows(data["headers"], data["rows"], self.cfg.get("payout_column_fallback") or "")}
            ticked = set(self.checked_wids())
            want = {r.wid for r in rows}
            if ticked != want:
                raise RuntimeError(f"勾选数不对：要 {len(want)} 单，实际勾了 {len(ticked)} 单")
            for wid in want:
                nr = now_rows.get(wid)
                if nr is None:
                    raise RuntimeError(f"订单 {wid} 复核时不在表里了")
                d = rules.decide(nr, self.cfg.get("rules"))
                if d.action != kind or nr.uid != nr.raw.get("cb_uid"):
                    raise RuntimeError(f"UID {nr.uid} 复核时结果变成「{d.action}」，不提交")
            # 找按钮：提交地址 + 文字 + 确认文字 三样都要对
            btn = p.locator(f'button[data-batch-action-url-value$="{spec["url_suffix"]}"]')
            if btn.count() != 1:
                raise RuntimeError(f"找不到唯一的「{spec['label']}」按钮")
            label = " ".join((btn.inner_text(timeout=CLICK_WAIT_MS) or "").split())
            conf = (btn.get_attribute("data-batch-action-confirm-value") or "").strip()
            if label != spec["label"]:
                raise RuntimeError(f"按钮文字是「{label}」，不是「{spec['label']}」，不点")
            if conf != spec["confirm"]:
                raise RuntimeError(f"「{spec['label']}」的确认文字变成了「{conf}」，和预期不一样，不点")
            if not btn.is_enabled():
                raise RuntimeError(f"「{spec['label']}」按钮是灰的")
        except Exception as e:
            raise_if_fired()
            try:
                self.uncheck_all()
            except Exception:
                pass
            res.errors.append(f"{spec['label']} 没提交（{e}），这些单这圈不再动：{uids}")
            self.L.log(f"[{name}] {spec['label']} 没提交：{e}")
            return False

        n_events = len(self.dialog_events)
        self.expect_confirm = spec["confirm"]
        self.L.log(f"[{name}] 点「{spec['label']}」{len(rows)} 单：{uids}")
        navigated = True
        self.inflight = (spec["label"], uids)
        try:
            with p.expect_navigation(timeout=self.submit_timeout_ms):
                btn.click(timeout=CLICK_WAIT_MS)       # 只点一下，不连点
        except Exception as e:
            raise_if_fired()
            if is_browser_dead(e):
                raise BrowserDead(str(e)[:120])
            # 点击最多等 8 秒就报超时，但提交可能已经发出、页面只是慢：再耐心等页面加载完（不再点第二下）
            self.L.log(f"[{name}] 点完 8 秒还没结果（{type(e).__name__}），继续等页面加载，不再点")
            try:
                p.wait_for_load_state("load", timeout=self.submit_timeout_ms)
                p.wait_for_timeout(1500)
                navigated = bool(self.dialog_events[n_events:]) and p.evaluate("() => document.querySelectorAll('input[name=\"ids[]\"]:checked').length") == 0
            except Exception as e2:
                raise_if_fired()
                if is_browser_dead(e2):
                    raise BrowserDead(str(e2)[:120])
                navigated = False
        finally:
            self.expect_confirm = None
        self.inflight = None
        events = self.dialog_events[n_events:]
        accepted = [e for e in events if e[0] == "确定"]
        others = [e for e in events if e[0] != "确定"]
        for e in others:
            res.errors.append(f"{spec['label']}：出现不认识的弹窗「{e[2]}」，已点取消")
        if not accepted:
            res.errors.append(f"{spec['label']} 没有出现预期的确认框，没提交：{uids}")
            return True
        if not navigated:
            res.errors.append(f"{spec['label']} 已确认但页面一直没回来（提交很可能已发出，没有重试），请回后台核对：{uids}")
            res.done[kind].extend(rows)
            raise SubmitPending(uids)
        try:
            self.wait_loaded()
            flash = p.evaluate(FLASH_JS)
        except Exception:
            flash = []
        res.done[kind].extend(rows)
        self.L.log(f"[{name}] 「{spec['label']}」已确认提交 {len(rows)} 单" + (f"，页面提示：{' / '.join(flash)}" if flash else ""))
        return True

    # ---- 审一个站一圈 ----
    def review(self) -> SiteResult:
        name = self.site["name"]
        res = SiteResult(name)
        self.res = res
        handled: Dict[str, str] = {}       # 订单id -> 这一圈的处理
        submitted: Dict[str, str] = {}
        reloads = 0
        locked_wids: set = set()           # 20261212c：这一圈本站已经提交过「锁定」的单
        lock_unconfirmed: set = set()      # 20261212c：提交过锁定、但再读时账号还没变成锁定的单（不再重复锁）
        page_no = 1
        guard = 0
        need_setup = True
        data: Dict[str, Any] = {}
        while True:
            guard += 1
            site_check()
            if guard > 300:
                res.errors.append("循环次数过多，这一圈先停")
                break
            if stop_requested():
                res.errors.append("收到停止信号，这一圈没审完")
                break
            try:
                if need_setup:
                    data = self.setup()
                    if page_no > 1:
                        data = self.goto_page(page_no)
                    need_setup = False
                else:
                    data = self.read()
                rows = parse_rows(data["headers"], data["rows"], self.cfg.get("payout_column_fallback") or "")
                res.pages = max(res.pages, data.get("pageNo") or 1)
                # 核对：上次提交过的单，是不是还挂着
                for r in rows:
                    k = submitted.get(r.wid)
                    if not k or rules.decide(r, self.cfg.get("rules")).action == NOT_PENDING:
                        continue
                    if k in (PASS, CONFISCATE):
                        res.errors.append(f"UID {r.uid} 已提交「{k}」，但还是待提现，请核对")
                    elif k == LOCK and not rules.status_is_locked(r.account_status, self.rules):
                        # 20261212c：锁定后状态可能是「锁定 个人」这类复合状态，带「锁定」就算锁上了
                        res.errors.append(f"UID {r.uid} 已提交「锁定」，但账号状态还是「{r.account_status}」，请核对")
                        lock_unconfirmed.add(r.wid)
                    submitted.pop(r.wid, None)
                plan: Dict[str, List[Row]] = {k: [] for k in SUBMIT_ORDER}
                for r in rows:
                    if r.wid in handled:
                        continue
                    if r.wid in lock_unconfirmed:
                        # 刚锁过但账号没变成锁定：不再重复提交锁定，留给下一圈
                        handled[r.wid] = LOCK
                        continue
                    d = rules.decide(r, self.cfg.get("rules"))
                    if r.wid in locked_wids and d.action == LOCK:
                        handled[r.wid] = LOCK
                        continue
                    if d.action == NOT_PENDING:
                        handled[r.wid] = d.action
                        continue
                    res.table.append((r, d))
                    self.L.log(f"[{name}] 第{data.get('pageNo') or 1}页 " + decision_line(r, d), echo=False)
                    if d.action in plan:
                        plan[d.action].append(r)
                    else:
                        handled[r.wid] = d.action
                        if d.action == SKIP_BLANK_AGENT:
                            res.blank_agent += 1
                        else:
                            res.left.append((r, d))
                kind = next((k for k in SUBMIT_ORDER if plan[k]), None)
                if kind is None:
                    total = data.get("pageTotal") or 1
                    if page_no >= total or not data.get("hasNext"):
                        res.finished = True
                        break
                    data = self.goto_page(page_no + 1)
                    page_no += 1
                    continue
                if self.dry_run:
                    for k in SUBMIT_ORDER:
                        if plan[k]:
                            self.submit_batch(k, plan[k], res)
                            for r in plan[k]:
                                handled[r.wid] = k
                    continue        # 同一页再读一次，没有新单就翻页
                batch = plan[kind]
                for r in batch:
                    handled[r.wid] = kind
                changed = self.submit_batch(kind, batch, res)
                if changed:
                    done_ids = {x.wid for x in res.done[kind]}
                    for r in batch:
                        if r.wid in done_ids:
                            submitted[r.wid] = kind
                            if kind == LOCK:
                                # 20261212c：锁定成功的单不再算已处理，重新读表后若已变成锁定 -> 接着批量没收
                                locked_wids.add(r.wid)
                                handled.pop(r.wid, None)
                    need_setup = True      # 页面已经提交跳转，重新设置并回到这一页
            except SubmitPending:
                self.L.log(f"[{name}] 提交后页面没回来，这个站这一圈先停，不重试（避免重复提交）")
                break
            except (FatalStop, SiteSkip, BrowserDead):
                raise
            except Exception as e:
                raise_if_fired()
                if is_browser_dead(e):
                    raise BrowserDead(str(e)[:120])
                reloads += 1
                self.fast_ok = False        # 出过错，这个站这一圈后面都走完整流程
                msg = f"{type(e).__name__}: {str(e)[:160]}"
                self.L.log(f"[{name}] 页面卡住/出错：{msg}")
                if reloads > max_reload_retries(self.cfg):
                    res.errors.append(f"重来 {reloads - 1} 次还是不行，这一圈先停，去下一个站：{msg}")
                    res.open_failed = not submitted_any(res)
                    break
                res.errors.append(f"卡住后 F5 重来（第{reloads}次）：{msg}")
                try:
                    self.page.reload(timeout=self.timeout_ms, wait_until="load")
                except Exception:
                    pass
                need_setup = True
        return res


# ---------------------------------------------------------------------------
# 浏览器缩放（和 APEX 脚本一样，写进浏览器配置）
# ---------------------------------------------------------------------------
def set_profile_browser_zoom(user_data_dir: str, percent: float, hosts: Sequence[str] = ()) -> str:
    if not percent or abs(percent - 100) < 0.01:
        return "不缩放（100%）"
    level = math.log(percent / 100.0) / math.log(1.2)
    pref_dir = os.path.join(user_data_dir, "Default")
    os.makedirs(pref_dir, exist_ok=True)
    path = os.path.join(pref_dir, "Preferences")
    prefs: Dict[str, Any] = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                prefs = json.load(f)
        except Exception:
            return "Preferences 读不了，没设缩放"
    part = prefs.setdefault("partition", {})
    part.setdefault("default_zoom_level", {})["x"] = level
    per_host = part.setdefault("per_host_zoom_levels", {}).setdefault("x", {})
    for h in hosts:
        per_host[h] = {"zoom_level": level, "last_modified": str(int((time.time() + 11644473600) * 1e6))}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(prefs, f, ensure_ascii=False, separators=(",", ":"))
    return f"浏览器缩放设为 {percent:g}%"


def sleep_with_stop(seconds: float) -> bool:
    end = time.time() + max(0.0, seconds)
    while time.time() < end:
        touch_progress()
        if stop_requested():
            return True
        time.sleep(min(1.0, end - time.time()) if end > time.time() else 0)
    return stop_requested()


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    global PACKAGE_LABEL
    PACKAGE_LABEL = str(cfg.get("package_label") or default_package_label()).strip()   # 大亮一 / 大亮二 的标签来自本机 config.json
    if PACKAGE_LABEL:
        set_console_title(PACKAGE_LABEL + (" - 只看" if args.dry_run else ""))
    L = Logger(cfg)
    if PACKAGE_LABEL:
        L.log(f"【{PACKAGE_LABEL}】")
    dry_run = bool(args.dry_run)
    overdue_min = LO.overdue_minutes(cfg)
    tracker = LO.LeftTracker(os.path.join(HERE, LO.SEEN_FILE_NAME), overdue_min, tz=L.tz)
    sites = [s for s in cfg["sites"] if s.get("enabled", True)]
    if args.sites:
        want = [x.strip() for x in args.sites.split(",") if x.strip()]
        sites = [s for s in sites if s["name"] in want]
    if not sites:
        print("config.json 里没有要审的站（sites 为空或都 enabled=false）。")
        return 1
    for s in sites:
        if is_placeholder(s.get("username", "")) or is_placeholder(s.get("password", "")):
            L.log(f"[{s['name']}] config.json 里账号/密码还没填，出现登录页时要你手动登录")
    if dry_run:
        L.log("【只看模式】只读表、只打印，不勾选、不点任何批量按钮。")
    else:
        L.log("【真提交】会真的点 批量没收 / 批量锁定 / 批量通过。要停：双击 停止.bat")
    if stop_requested() and not args.keep_stop:
        try:
            os.remove(os.path.join(HERE, "stop.txt"))
        except OSError:
            pass

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        udd = os.path.join(HERE, cfg["user_data_dir"])
        zoom = float(cfg.get("browser_zoom_percent", 100) or 100)
        L.log("缩放：" + set_profile_browser_zoom(udd, zoom, [urlparse(s["base_url"]).hostname for s in sites]), echo=False)
        cfg["_zoom_by_prefs_ok"] = not args.headless
        kwargs: Dict[str, Any] = dict(headless=bool(args.headless), no_viewport=not args.headless,
                                      args=([] if args.headless else ["--start-maximized"]) + [
                                          "--disable-backgrounding-occluded-windows",
                                          "--disable-renderer-backgrounding",
                                          "--disable-background-timer-throttling"])  # 浏览器最小化也全速跑
        if args.headless:
            kwargs["viewport"] = {"width": 1900, "height": 1000}
        if cfg.get("browser_channel"):
            kwargs["channel"] = cfg["browser_channel"]
        base_args = list(kwargs["args"])
        if args.browser_path:
            kwargs["executable_path"] = args.browser_path
        proxy = args.proxy or cfg.get("proxy") or ""
        if proxy:
            kwargs["proxy"] = {"server": proxy}

        def launch_browser() -> Any:
            """开浏览器（登录保存在 browser-profile 里，重开也不会掉）。第一次开和后面定期重启用的是同一套参数。"""
            _DEBUG["port"] = free_local_port()      # 浏览器本机调试口（只监听 127.0.0.1），只用来在某个站卡死时关掉它的标签页
            kwargs["args"] = base_args + [f"--remote-debugging-port={_DEBUG['port']}"]
            c = p.chromium.launch_persistent_context(udd, **kwargs)
            c.set_default_timeout(page_goto_timeout_ms(cfg))
            return c

        try:
            ctx = launch_browser()
        except Exception as e:
            L.log(f"浏览器打不开：{str(e).splitlines()[0][:200]}")
            L.log("常见原因：已经有一个审核窗口在跑（同一个文件夹只能开一个），或者浏览器没装好（双击 安装.bat）。")
            return 1
        start_watchdog(float(cfg.get("stall_exit_s", 900) or 0), L)
        start_site_guard(L)
        pages: Dict[str, Any] = {}
        tids: Dict[str, Optional[str]] = {}
        round_no = 0
        site_last_ok: set = set()               # 上一圈审得干净（完整审完、没出错、没跳过、没卡住）的站 → 这一圈可以走快速刷新
        fast_enabled = bool(cfg.get("fast_path", True))
        full_every = int(cfg.get("full_reset_every_rounds", 10) or 0)
        restart_every = int(cfg.get("browser_restart_every_rounds", 5) or 0)
        max_rss = float(cfg.get("browser_max_rss_mb", 3000) or 0)
        rounds_since_restart = 0
        flaky = FlakyCooldown(cfg)              # 20261212c：连续打开超时的站自动冷却
        interval = float(args.interval if args.interval else cfg.get("loop_interval_s", 60))
        try:
            while True:
                if round_no > 0 and not stop_requested():
                    why_restart = need_browser_restart(rounds_since_restart, restart_every,
                                                       browser_rss_mb(udd) if max_rss else None, max_rss)
                    if why_restart:
                        L.log(f"重启浏览器释放内存（{why_restart}）；登录保存在 browser-profile 里，不会掉登录。")
                        pages.clear()
                        tids.clear()
                        try:
                            ctx.close()
                        except Exception:
                            pass
                        touch_progress()
                        try:
                            ctx = launch_browser()
                        except Exception as e:
                            L.log(f"浏览器重启失败：{str(e).splitlines()[0][:200]}。退出（退出码 {EXIT_STALLED}），循环运行.bat 会自动重开。")
                            return EXIT_STALLED
                        touch_progress()
                        rounds_since_restart = 0
                round_no += 1
                rounds_since_restart += 1
                full_reset_round = bool(full_every and round_no % full_every == 0)
                start = L.now()
                L.log(f"===== 第{round_no}圈开始 {start:%Y-%m-%d %H:%M:%S}（UTC{cfg.get('timezone_offset_hours', 4):+g}）=====")
                fatal = None
                all_res: List[SiteResult] = []
                rs = load_resume()
                done_names: List[str] = list(rs.get("done", []))
                _RUN["done"] = done_names
                _RUN["started"] = f"{start:%H:%M:%S}"
                if done_names:
                    L.log(f"接着上次没审完的这一圈往下审：已审过 {len(done_names)} 个站，从下一个开始（开始时间 {rs.get('started', '?')}）")
                    start = L.now()
                for s in sites:
                    if stop_requested():
                        break
                    if s["name"] in done_names:
                        continue
                    cool_msg = flaky.skip_this_round(s["name"])
                    if cool_msg:
                        # 20261212c：冷却中的抽风站，本圈不开它的页面，直接去下一个站
                        L.log(cool_msg)
                        done_names.append(s["name"])
                        save_resume(done_names, f"{start:%H:%M:%S}")
                        continue
                    if s["name"] not in pages:
                        try:
                            pg = ctx.pages[0] if (not pages and ctx.pages) else ctx.new_page()    # 每个站一圈用完就关，所以这里基本总是拿备用空白页
                        except Exception as e:
                            if is_browser_dead(e):
                                L.log(f"浏览器被关掉或崩溃了：{str(e)[:100]}。退出（退出码 {EXIT_STALLED}），循环运行.bat 会自动重开。")
                                return EXIT_STALLED
                            raise
                        pages[s["name"]] = pg
                        tids[s["name"]] = None
                        try:
                            sess = ctx.new_cdp_session(pg)
                            tids[s["name"]] = sess.send("Target.getTargetInfo")["targetInfo"]["targetId"]
                            sess.detach()
                        except Exception:
                            pass
                    try:
                        if len(ctx.pages) < 2:      # 永远留一个备用空白标签页，这样卡死的标签页能关掉、浏览器窗口不会跟着没
                            ctx.new_page()
                    except Exception:
                        pass
                    use_fast = fast_enabled and not full_reset_round and s["name"] in site_last_ok
                    rv = SiteReviewer(cfg, s, pages[s["name"]], L, dry_run, interactive=not args.loop, fast_ok=use_fast)
                    begin_site(s["name"], s["host"], tids.get(s["name"]),
                               float(cfg.get("site_stuck_s", SITE_STUCK_S) or SITE_STUCK_S),
                               float(cfg.get("site_max_s", SITE_MAX_S) or SITE_MAX_S))
                    deadline_hit = False
                    why = ""
                    try:
                        res = rv.review()
                    except BrowserDead as e:
                        L.log(f"浏览器被关掉或崩溃了：{e}。退出（退出码 {EXIT_STALLED}），循环运行.bat 会自动重开。")
                        return EXIT_STALLED
                    except SiteSkip as e:
                        res = SiteResult(s["name"], errors=[f"跳过这个站：{e}"])
                        L.log(f"[{s['name']}] 跳过：{e}（{s['base_url']}）")
                    except FatalStop as e:
                        fatal = str(e)
                        res = SiteResult(s["name"], errors=[f"停下：{e}"])
                    except SiteDeadline as e:
                        deadline_hit = True
                        why = str(e)
                        res = rv.res or SiteResult(s["name"])
                    except Exception as e:
                        res = SiteResult(s["name"], errors=[f"{type(e).__name__}: {str(e)[:200]}"])
                    finally:
                        fired = site_fired()
                        fired_why = str(_SITE.get("reason") or "")
                        stuck_min = f"{_SITE['stuck_s'] / 60:g}"
                        end_site()
                        try:
                            pages[s["name"]].remove_listener("dialog", rv._on_dialog)
                        except Exception:
                            pass
                    tab_dead = fired
                    if fired and not deadline_hit and not res.finished:
                        deadline_hit = True
                        why = fired_why
                    if deadline_hit:
                        tab_dead = True
                        if not fired:
                            # 主线程自己发现超时（没卡死、只是太慢）：也从旁边把这个站的标签页关掉
                            close_tab_http(_DEBUG["port"], tids.get(s["name"]), s["host"])
                        res.errors.append(f"卡了{stuck_min}分钟（{why}），跳过，去下一个台子")
                        if rv.inflight:
                            res.errors.append(f"卡住时正在点「{rv.inflight[0]}」：{rv.inflight[1]}，可能已提交，这一圈不再重点，请回后台核对")
                        L.log(f"[{s['name']}] 卡了{stuck_min}分钟，跳过，去下一个台子（浏览器不重启，别的站的登录都保留）")
                    # 单站超时被关掉：只有一页表都没读到（页面一直打不开）才算打开失败
                    dl_open_fail = (deadline_hit and not submitted_any(res) and not res.finished and not res.table
                                    and "提交" not in " ".join(res.errors))
                    cool_note = flaky.record(s["name"], is_open_failure(res) or dl_open_fail)
                    if cool_note:
                        L.log(cool_note)
                    res.left_info = track_left(tracker, s["name"], res, deadline_hit, tab_dead, fatal)
                    all_res.append(res)
                    L.log("\n" + summary_text(res, dry_run))
                    if res.fast_used or res.fast_fallbacks:
                        L.log(f"[{s['name']}] 快速刷新：成功 {res.fast_used} 次，退回完整流程 {res.fast_fallbacks} 次", echo=False)
                    if res.finished and not res.errors and not deadline_hit and not tab_dead and not fatal:
                        site_last_ok.add(s["name"])        # 干净：下一圈可以快速刷新
                    else:
                        site_last_ok.discard(s["name"])    # 出过错/跳过/卡住/没审完：下一圈走完整流程
                    done_names.append(s["name"])
                    save_resume(done_names, f"{start:%H:%M:%S}")
                    pending = any("页面一直没回来" in e for e in res.errors)
                    if tab_dead:
                        pages.pop(s["name"], None)      # 标签页已经没了，下一圈开新的
                        tids.pop(s["name"], None)
                    elif not stop_requested():
                        # 每个站审完一圈就把它的标签页关掉，下一圈再开新的（不让 26 个标签页的网页一直占着内存）。
                        # 提交后页面没回来的站不去关它的标签页（关一个正忙的页面会把整个浏览器卡住），留着不管。
                        pg_old = pages.pop(s["name"], None)
                        tids.pop(s["name"], None)
                        if not pending:
                            try:
                                if pg_old is not None and len(ctx.pages) > 1:
                                    pg_old.close(run_before_unload=False)
                            except Exception:
                                pass
                    if fatal:
                        break
                if not fatal and not stop_requested():
                    clear_resume()
                L.log("\n" + round_total_text(all_res, dry_run))
                od_block = overdue_text(all_res, overdue_min)
                if od_block:
                    L.log(od_block)
                tracker.prune_unknown_sites([x["name"] for x in cfg["sites"]])
                end = L.now()
                L.log(f"第{round_no}圈结束 {end:%H:%M:%S}，用时 {int((end - start).total_seconds())} 秒。日志：{L.path()}")
                if fatal:
                    L.log(f"出错停下：{fatal}")
                    return 2
                if not args.loop or stop_requested() or (args.max_rounds and round_no >= args.max_rounds):
                    if stop_requested():
                        L.log("收到停止信号，已停止。")
                    return 0
                L.log(f"等 {interval:g} 秒后开始下一圈（要停：双击 停止.bat）")
                if sleep_with_stop(interval):
                    L.log("收到停止信号，已停止。")
                    return 0
        except KeyboardInterrupt:
            L.log("手动停止。")
            return 0
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="s7p 提现订单 待提现 自动审核（默认真提交）")
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--loop", action="store_true", help="一圈接一圈跑（间隔看 config 的 loop_interval_s）")
    ap.add_argument("--interval", type=float, default=0, help="循环间隔秒数，不填用 config")
    ap.add_argument("--max-rounds", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true", help="只看模式：只读表、只打印，不点批量按钮")
    ap.add_argument("--sites", default="", help="只审这几个站（逗号分隔，填 config 里的 name）")
    ap.add_argument("--headless", action="store_true", help="不显示浏览器（测试用）")
    ap.add_argument("--browser-path", default="", help="指定浏览器程序（测试用）")
    ap.add_argument("--proxy", default="", help="代理（测试用），例如 http://127.0.0.1:18080")
    ap.add_argument("--keep-stop", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--check-config", action="store_true", help="只检查配置，不开浏览器")
    args = ap.parse_args(argv)
    if not os.path.exists(args.config):
        print(f"找不到 {args.config}")
        return 1
    try:
        import upgrade_helper
        gone = upgrade_helper.clean_closed_sites(args.config, CLOSED_SITES)
        if gone:
            print("已从 config.json 里删掉已关停的台子：" + "、".join(gone) + "（删之前已备份）")
    except Exception as e:          # 清不掉也没关系：读配置时本来就会跳过它们
        print(f"清理已关停台子时出错（不影响运行）：{e}")
    try:
        if args.check_config:
            cfg = load_config(args.config)
            print("配置 OK。要审的站：")
            for s in cfg["sites"]:
                print(f"  {s['name']}  {'开' if s.get('enabled', True) else '关'}  账号{'未填' if is_placeholder(s.get('username', '')) else '已填'}")
            print("规则阈值：", json.dumps(rules.merge_rules(cfg.get("rules")), ensure_ascii=False))
            return 0
        return run(args)
    except FatalStop as e:
        print(f"停下：{e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
