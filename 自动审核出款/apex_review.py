# -*- coding: utf-8 -*-
"""
apex_review.py —— APEX 提现订单 待审核 半自动审单脚本（Python + Playwright）。

默认是「试运行」(DRY_RUN)：只读表、只打印判断表和每圈汇报，不勾选、不点任何按钮。
加 --submit 才会真的勾选并点 批量通过 / 批量拒绝（会先让你输入 YES 确认）。

安全约束（写死在代码里，不靠配置）：
  * 不保存、不填写任何账号密码。出现登录页就暂停，等你手动登录。
  * 永远不打开任何 tadagana / saas-mx 域名。
  * 只点这些按钮：查询、批量通过、批量拒绝，以及弹窗里的 确定(通过)/确认拒绝/取消。
    永远不点 批量没收、批量禁用、封号、没收、禁用。
  * 永远不点 同IP数/同设备数/同CPF数 的数字，不打开用户详情页（只点每行最前面的勾选框）。
  * 不 F5、不 reload（代码里没有 reload 调用）。不关标签页。
  * 2026-12-04：r9 渠道 14993 要「禁用+拒绝」的规则在 rules.py 里写好了，但实盘关着（只留单，不点禁用）；
    另有只读诊断 channel_probe（读页面 DOM 写 logs/，不点任何东西）。
  * 2026-12-09：站点+渠道黑名单（config.json 的 kill_channel_rule，enabled=true 才生效）：
    命中的单先在主列表勾上点「批量禁用」→ 弹窗核对（标题=批量禁用、用户数量=勾选 UID 数、UID 框=勾选的 UID、
    备注空、无 没收/封号/解封、唯一「确认禁用」）→ 确认 → 重新查询核对账号已禁用 → 再和其他驳回一起 批量拒绝 2.00。
    批量禁用 只许这条规则和 r9 校准用（Reviewer._click_ban_button 里核对）。
  * 2026-12-12 网红最高优先级：用户类型 或 备注（可选列）含「网红」-> 一律不动（不通过、不驳回、不禁用），
    排在 站点+渠道黑名单 前面；批量禁用的放行检查（is_ban_target）也不放网红。
  * 页面报错、出现 网络错误/请求失败/身份认证失败 弹窗、出现不认识的弹窗：响铃并停下，不点确定。
  * 20261212b：站点+渠道黑名单扩到 8 站 18 渠道（写在 rules.py 的 BUILTIN_KILL_CHANNELS，和 config 取并集）：
    og7 23858/15795/21302/25058/21281、n7 11722/8692、m7 7850/4075/11509、r9 14993、87b 176/9、u9 6256/688/2038、td7 2377、9n 26331。
  * 20261212a：10倍规则（config.json 的 ten_x_ban_rule，默认开，所有站点）：总充值/总提现/本次提现/提现后余额 都读到、总充值>0、
    本次提现+提现后余额+总提现 >= 总充值x10 -> 先批量禁用再批量拒绝 2.00（本人已禁用只驳回）；排在渠道黑名单、网红后面，分笔4倍前面。
  * 20261212a：净亏放行（config.json 的 net_loss_approve_rule，默认开，所有站点）：200 < 本次提现 <= 20000 且 总充值>0 且 本次提现+提现后余额+总提现 <= 总充值x1.3
    -> 直接批量通过（排在提现>=350 留单前面；已禁用/扣住组/同号不干净/今日70-110x2 不放行）。
  * 20261212a：分笔提款4倍规则（config.json 的 split_withdraw_ban_rule，默认开，所有站点）：总充值 30–200 且 总提现>0 且
    总提现+本次提现+提现后余额 >= 总充值x4 -> 先批量禁用再批量拒绝 2.00（本人已禁用只驳回）；排在网红后面、提现>=350 前面。
  * 20261211d：「留给你」的单记下首次发现时间（本地小文件 left_seen.json，0 网络请求、0 等待、不点任何按钮），
    超过 left_overdue_minutes（默认 10 分钟，<=0 关闭）还没处理的：黑窗口红底白字，汇报/日志里写「🔴 超时未处理」。
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

import left_overdue as LO
import rules
from rules import LEAVE, PASS, REJECT, Decision, Row

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------------
# 控制台颜色（2026-12-08）：只改黑窗口里字的颜色，不改文字内容，不改任何审核规则。
# 只有输出是真正的控制台窗口时才上色；输出重定向到日志文件（比如服务器后台循环）时一个颜色代码都不加。
# Windows：便携版 Python 没带 colorama，用 ctypes 给控制台打开 ANSI（VT）支持，失败就不上色。
# ---------------------------------------------------------------------------
_ANSI_RESET = "\x1b[0m"
_ANSI = {
    "green": "\x1b[32m",          # 单子 → 通过
    "red": "\x1b[31m",            # 单子 → 驳回 / 拒绝
    "yellow": "\x1b[33m",         # 单子 → 留
    "magenta": "\x1b[35m",        # [重试]、跳过、[卡住诊断]、出错
    "cyan": "\x1b[36m",           # 每站开头 "-- 站名 ..."
    "bright_green": "\x1b[92m",   # 批量通过 已确认
    "bright_red": "\x1b[91m",     # 批量拒绝 已确认
    "bold_white": "\x1b[1;37m",   # 每圈开始 / 每圈总结
    "overdue": "\x1b[1;41;97m",  # 留单超时未处理：红底白字（20261211d）
}
_RE_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_RE_ROUND_START = re.compile(r"^=+ 第\d+圈开始")
_RE_ROUND_END = re.compile(r"^第\d+圈审完了")
_RE_ROUND_NEXT = re.compile(r"^第\d+圈已经开始了")
_RE_SITE_HEADER = re.compile(r"^-- \S")
_RE_ORDER = re.compile(r"→ (通过|驳回|拒绝|留)(?: |$)")
_RE_BATCH_LINE = re.compile(r"^\s*\[[^\]]+\] 批量(通过|拒绝) (已确认|没提交)")
_RE_PROBLEM = re.compile(r"\[重试\]|跳过|\[卡住诊断\]|出错|失败|Traceback|^!!!|^={10,}$")
_RE_OBSERVE = re.compile(r"^\s*\[观察 ")     # 观察记录里提示文字常带「失败 0 笔」，不算出错
_COLOR_STATE: Dict[str, Optional[bool]] = {"on": None}


def _enable_windows_vt() -> bool:
    """Windows 控制台打开 ANSI 颜色支持。成功 True，失败 False。"""
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-11)          # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(handle, ctypes.byref(mode)):
            if k32.SetConsoleMode(handle, mode.value | 0x0004):   # ENABLE_VIRTUAL_TERMINAL_PROCESSING
                return True
        os.system("")                           # 老办法：让 cmd 打开 VT
        mode2 = ctypes.c_uint32()
        return bool(k32.GetConsoleMode(handle, ctypes.byref(mode2)) and mode2.value & 0x0004)
    except Exception:
        return False


def color_enabled(stream: Any = None) -> bool:
    """stdout 是控制台窗口才上色。结果缓存；任何异常都当作不上色。"""
    if _COLOR_STATE["on"] is None:
        on = False
        try:
            s = sys.stdout if stream is None else stream
            if hasattr(s, "isatty") and s.isatty():
                on = _enable_windows_vt() if os.name == "nt" else True
        except Exception:
            on = False
        _COLOR_STATE["on"] = on
    return bool(_COLOR_STATE["on"])


def _line_color(line: str, in_summary: bool) -> Optional[str]:
    line = line.lstrip("\a")              # 响铃字符 \a 可能粘在行首
    s = line.strip()
    if not s:
        return None
    if LO.line_is_overdue(line):          # 留单超时：红底白字，优先于别的颜色
        return "overdue"
    if in_summary or _RE_ROUND_START.match(s) or _RE_ROUND_NEXT.match(s):
        return "bold_white"
    if _RE_SITE_HEADER.match(line):
        return "cyan"
    m = _RE_ORDER.search(line)
    if m:
        return {"通过": "green", "驳回": "red", "拒绝": "red", "留": "yellow"}[m.group(1)]
    m = _RE_BATCH_LINE.match(line)
    if m:
        if m.group(2) == "没提交":
            return "magenta"
        return "bright_green" if m.group(1) == "通过" else "bright_red"
    if _RE_PROBLEM.search(s) and not _RE_OBSERVE.match(line):
        return "magenta"
    return None


def colorize(text: str, enabled: Optional[bool] = None) -> str:
    """给一段要打印的文字按行上色。不上色时原样返回（逐字相同）。"""
    if enabled is None:
        enabled = color_enabled()
    if not enabled or not text:
        return text
    parts = text.split("\n")
    in_summary = False
    out = []
    for ln in parts:
        s = ln.strip()
        if _RE_ROUND_END.match(s):
            in_summary = True
        elif in_summary and (not s or _RE_ROUND_START.match(s)) and not _RE_ROUND_NEXT.match(s):
            in_summary = False          # 总结块到空行为止（「第N+1圈已经开始了。」前面有空行，也算总结）
        c = _line_color(ln, in_summary)
        if c and "\x1b" not in ln:
            ln = _ANSI[c] + ln + _ANSI_RESET
        out.append(ln)
    return "\n".join(out)


def print(*args: Any, sep: Optional[str] = " ", end: Optional[str] = "\n",
          file: Any = None, flush: bool = False) -> None:
    """和内置 print 一样，只是 stdout 是控制台时按行上色。文字内容不变。"""
    import builtins
    stream = sys.stdout if file is None else file
    if stream is sys.stdout and color_enabled(stream):
        try:
            text = (sep if sep is not None else " ").join(str(a) for a in args)
            colored = colorize(text, True)
            if colored != text:
                builtins.print(colored, sep=sep, end=end, file=file, flush=flush)
                return
        except UnicodeEncodeError:
            pass
        except Exception:
            pass
    try:
        builtins.print(*args, sep=sep, end=end, file=file, flush=flush)
    except UnicodeEncodeError:          # 老式 gbk 控制台打不出 🔴 之类的符号：换成 ? 照样打印，不让脚本因为一个符号停下
        text = (sep if sep is not None else " ").join(str(a) for a in args)
        enc = getattr(stream, "encoding", None) or "utf-8"
        builtins.print(text.encode(enc, "replace").decode(enc, "replace"), end=end, file=file, flush=flush)



# ---------------------------------------------------------------------------
# 写死的安全名单
# ---------------------------------------------------------------------------
FORBIDDEN_HOST_PARTS = ("tadagana", "saas-mx")
FORBIDDEN_BUTTON_WORDS = ("没收", "禁用", "封号", "解封")

# 2026-12-08：每站审核流程里的点击最多等 8 秒（原来是 Playwright 默认 30 秒）。
# 页面偶尔在刷新/重新显示，等 30 秒没用；8 秒等不到就当作卡住，刷新后在同一圈重试一次。
# 保留较长等待的地方：打开站点 page.goto 30 秒、点确认后等弹窗关闭 10 秒、登录等待（自己的循环）。
CLICK_TIMEOUT_MS = 8000
# 唯一例外：r9 渠道 14993 的校准 + 渠道黑名单（kill_channel_rule）的禁用，只许点这一个按钮文字（见 Reviewer._click_ban_button）
BAN_BUTTON_TEXT = "批量禁用"
BAN_CONFIRM_BUTTON_TEXT = "确认禁用"     # 2026-12-08 r9 校准记录里 批量禁用 弹窗的确认按钮
BAN_DIALOG_FORBIDDEN_WORDS = ("没收", "封号", "解封")
SITE_RE = re.compile(r"^[a-z0-9]+-[a-z0-9]+$")


class FatalStop(Exception):
    """必须整个脚本停下（响铃、不点确定）。"""


class SiteSkip(Exception):
    """这个站这一圈跳过，继续下一个站。"""


class RetryFailed(Exception):
    """卡住后重试也失败：带着第一次已提交的部分结果（让汇报不漏数）。"""
    def __init__(self, msg: str, partial: Any):
        super().__init__(msg)
        self.partial = partial


class HeaderError(SiteSkip):
    pass


class ConfirmPopupStuck(Exception):
    """点了确认后 30 秒弹窗还没关：本站本圈不再提交，跳过这个站，下一圈再审（整个脚本不停）。
    带着这一站已经确认过的部分结果（让汇报不漏数）。"""
    def __init__(self, msg: str, partial: Any):
        super().__init__(msg)
        self.partial = partial


CONFIRM_CLOSE_WAIT_MS = 30000     # 点确认后最多等弹窗关闭 30 秒（原来 10 秒；后台慢时 10 秒不够）


# ---------------------------------------------------------------------------
# 小工具（纯函数，tests/test_helpers.py 里测）
# ---------------------------------------------------------------------------
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_number(text: Any) -> Optional[Decimal]:
    """'1,234.50' -> Decimal('1234.5')；'-'、'--'、空、没有数字 -> None（读不到，不是 0）。"""
    if text is None:
        return None
    s = str(text).strip().replace(",", "").replace("，", "").replace("\u00a0", "")
    s = re.sub(r"\s+", "", s)
    if s in ("", "-", "--", "—", "–"):
        return None
    m = _NUM_RE.search(s)
    if not m:
        return None
    try:
        return Decimal(m.group(0))
    except InvalidOperation:
        return None


def parse_uid(text: Any) -> str:
    s = re.sub(r"\s+", "", str(text or ""))
    m = re.search(r"\d{6,}", s)
    return m.group(0) if m else s


def uid_matches_shown(full: Any, shown: Any) -> bool:
    """弹窗 UID 框里的完整 UID 和列表上显示的 UID 是不是同一个。
    列表可能显示缩写（如 1152...46875 / 1152…46875）：前后两段数字都对上才算。"""
    f = re.sub(r"\s+", "", str(full or ""))
    sh = re.sub(r"\s+", "", str(shown or ""))
    if not f or not sh or not f.isdigit():
        return False
    if sh.isdigit():
        return f == sh
    m = re.fullmatch(r"(\d+)\D+(\d+)", sh)
    return bool(m) and len(f) >= len(m.group(1)) + len(m.group(2)) and f.startswith(m.group(1)) and f.endswith(m.group(2))


def norm_header(h: Any) -> str:
    return re.sub(r"\s+", "", str(h or ""))


REQUIRED_COLUMNS = (
    "uid", "status", "acct_status", "user_type", "amount", "balance_after",
    "deposit_today", "deposit_count", "bet_today", "total_deposit", "total_withdraw",
    "ip", "device", "cpf",
)
OPTIONAL_COLUMNS = ("order_no", "channel", "remark")
# config.json 里没写这些列的别名时用这里的默认值（旧的 config.json 不用改）
DEFAULT_COLUMN_ALIASES: Dict[str, List[str]] = {"channel": ["渠道", "提现渠道", "支付渠道"], "remark": ["备注"]}


def build_column_map(headers: Sequence[str], columns_cfg: Dict[str, Any]) -> Dict[str, int]:
    """按表头文字（完全匹配、去空白）找每个逻辑列的下标；找不到/重名 -> HeaderError。"""
    hs = [norm_header(h) for h in headers]
    out: Dict[str, int] = {}
    problems: List[str] = []
    for logical in REQUIRED_COLUMNS + OPTIONAL_COLUMNS:
        aliases = columns_cfg.get(logical) or DEFAULT_COLUMN_ALIASES.get(logical, [])
        found: Optional[int] = None
        for a in aliases:
            idxs = [i for i, h in enumerate(hs) if h == norm_header(a)]
            if len(idxs) > 1 and logical in ("channel", "remark"):
                break                    # 渠道列重名：当作没找到（不让整个站因此跳过），r9 上会按「读不到」留单
            if len(idxs) > 1:
                problems.append(f"表头「{a}」出现了 {len(idxs)} 次，分不清是哪一列")
                found = None
                break
            if len(idxs) == 1:
                found = idxs[0]
                break
        if found is None:
            if logical in REQUIRED_COLUMNS and not any("出现了" in p and f"「{a}」" in p for a in aliases for p in problems):
                problems.append(f"找不到列 {logical}（试过表头：{'、'.join(aliases) or '（没配置）'}）")
        else:
            out[logical] = found
    if problems:
        raise HeaderError("；".join(problems) + f"。当前表头：{'|'.join(headers)}")
    return out


def parse_rows(headers: Sequence[str], raw_rows: Sequence[Sequence[str]], columns_cfg: Dict[str, Any]) -> List[Row]:
    """表头名 -> 列 -> Row。列位置每个站、每次都按表头现找，绝不假设位置。"""
    cmap = build_column_map(headers, columns_cfg)
    rows: List[Row] = []

    def cell(cells: Sequence[str], name: str) -> str:
        i = cmap.get(name)
        return cells[i].strip() if i is not None and i < len(cells) else ""

    for cells in raw_rows:
        if len(cells) < len(headers) - 2:      # 展开行/合计行等，不是数据行
            continue
        rows.append(Row(
            uid=parse_uid(cell(cells, "uid")),
            order_no=re.sub(r"\s+", "", cell(cells, "order_no")),
            acct_status=cell(cells, "acct_status"),
            user_type=cell(cells, "user_type"),
            amount=parse_number(cell(cells, "amount")),
            balance_after=parse_number(cell(cells, "balance_after")),
            deposit_today=parse_number(cell(cells, "deposit_today")),
            deposit_count=parse_number(cell(cells, "deposit_count")),
            bet_today=parse_number(cell(cells, "bet_today")),
            total_deposit=parse_number(cell(cells, "total_deposit")),
            total_withdraw=parse_number(cell(cells, "total_withdraw")),
            ip=parse_number(cell(cells, "ip")),
            device=parse_number(cell(cells, "device")),
            cpf=parse_number(cell(cells, "cpf")),
            status=cell(cells, "status"),
            channel=(cell(cells, "channel") if "channel" in cmap else None),
            remark=cell(cells, "remark"),
        ))
    return rows


def site_short(site: str) -> str:
    return site.split("-")[0]


def validate_site(site: str) -> None:
    """站名检查：格式不对、或是 tadagana / saas-mx 一律拒绝。"""
    low = site.lower()
    if not SITE_RE.match(low) or any(p in low for p in FORBIDDEN_HOST_PARTS):
        raise ValueError(f"站名不允许: {site!r}")



class ConfigMissing(Exception):
    """config.json 少了必须的项（例如 base_domain）。"""


def require_base_domain(cfg: Dict[str, Any]) -> str:
    """后台域名只从 config.json 的 base_domain 读（config.example.json 里不放真实域名）。没有就停下，不猜。"""
    bd = str(cfg.get("base_domain") or "").strip()
    if not bd:
        raise ConfigMissing("config.json 里没有写 base_domain（后台域名）。请在 config.json 里加上这一项后再运行。")
    return bd


def site_host(cfg: Dict[str, Any], site: str) -> str:
    validate_site(site)
    return f"{site}.{require_base_domain(cfg)}"


def site_url(cfg: Dict[str, Any], site: str) -> str:
    return f"https://{site_host(cfg, site)}{cfg['path']}"


def host_matches(url: str, cfg: Dict[str, Any], site: str) -> bool:
    return (urlparse(url).hostname or "").lower() == site_host(cfg, site).lower()


def deep_merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


# 已关闭的平台（2026-12-10：boss7 已关闭）。只写站名（站名第一个 - 前面那段），不写网址、不写登录信息。
# 读站点列表时自动跳过这些站，所以 config.json 的 sites 里就算还留着它，也不会去跑。不分大小写。
CLOSED_SITES = {"boss7"}
_CLOSED_SITE_LOGGED: Set[str] = set()


def closed_site_code(site: str) -> str:
    """站名/域名/网址 -> 站名（主机名第一段里第一个 - 前面那段），小写。例如 boss7-xxxx -> boss7。"""
    s = str(site).strip().lower()
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)
    s = re.split(r"[/?#]", s, maxsplit=1)[0]
    s = s.split(":")[0].strip(".")
    return s.split(".")[0].split("-")[0]


def drop_closed_sites(sites: Sequence[str]) -> List[str]:
    """去掉 CLOSED_SITES 里的站；每个被跳过的站名只提示一次。"""
    kept: List[str] = []
    for s in sites:
        code = closed_site_code(s)
        if code in CLOSED_SITES:
            if code not in _CLOSED_SITE_LOGGED:
                _CLOSED_SITE_LOGGED.add(code)
                print(f"{code} 平台已关闭，跳过", flush=True)
            continue
        kept.append(s)
    return kept


def load_config(path: Optional[str]) -> Dict[str, Any]:
    with open(os.path.join(HERE, "config.example.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    if path:
        with open(path, encoding="utf-8") as f:
            cfg = deep_merge(cfg, json.load(f))
    for s in cfg["sites"]:
        validate_site(s)
    cfg["sites"] = drop_closed_sites(cfg["sites"])
    if "checkbox" not in cfg["selectors"]["row_checkbox"].lower():
        raise ValueError("selectors.row_checkbox 必须是勾选框（要包含 checkbox 字样），防止误点别的格子")
    return cfg


# ---- 每天第 1 圈 ----
def make_tz(name: str):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        if name == "Asia/Yerevan":
            return timezone(timedelta(hours=4))
        raise


def next_round_number(state: Dict[str, Any], today: str) -> int:
    """同一天接着数，换了一天就从第 1 圈开始。"""
    if state.get("date") == today:
        return int(state.get("round", 0)) + 1
    return 1


def load_state(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path: str, state: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)


# ---- 汇报 ----
@dataclass
class SiteResult:
    site: str
    skipped: Optional[str] = None            # 没读到表的原因
    approved: int = 0                        # 通过（试运行=计划数；--submit=点了确定的批量笔数）
    rejected: int = 0
    left: int = 0
    over350: int = 0
    banned: int = 0                          # 渠道黑名单：真禁成功（禁后查询核对过）的账号数
    banned_split: int = 0                    # 分笔4倍规则（2026-12-12）：真禁成功（禁后查询核对过）的账号数
    banned_tenx: int = 0                     # 10倍规则（2026-12-12）：真禁成功（禁后查询核对过）的账号数
    notes: List[str] = field(default_factory=list)       # 异常句子
    table: List[Tuple[Row, Decision]] = field(default_factory=list)
    left_info: Dict[str, Any] = field(default_factory=dict)   # 留单键 -> LO.LeftInfo（首次发现时间、已等分钟、是否超时）

    def is_zero(self) -> bool:
        return not (self.approved or self.rejected or self.left or self.banned or self.banned_split or self.banned_tenx)


def _counts_text(p: int, r: int, l: int, k: int) -> str:
    s = f"通过 {p}，驳回 {r}，留了 {l}"
    if k:
        s += f"（其中 {k} 单超过 350）"
    return s


def format_report(round_no: int, start: datetime, end: datetime,
                  results: Sequence[SiteResult], extra: Sequence[str] = (),
                  next_started: bool = False) -> str:
    lines = [f"第{round_no}圈审完了（埃里温时间 {start:%H:%M}–{end:%H:%M}）："]
    zeros: List[str] = []
    anomalies: List[str] = []
    for r in results:
        name = site_short(r.site)
        if r.skipped:
            anomalies.append(f"{name} 这圈跳过：{r.skipped}。")
            continue
        anomalies.extend(f"{name}：{n}" for n in r.notes)
        if r.is_zero():
            zeros.append(name)
        else:
            lines.append(f"- {name}：{_counts_text(r.approved, r.rejected, r.left, r.over350)}"
                         + (f"；渠道黑名单禁用 {r.banned} 个号" if r.banned else "")
                         + (f"；10倍禁用 {r.banned_tenx} 个号" if r.banned_tenx else "")
                         + (f"；分笔4倍禁用 {r.banned_split} 个号" if r.banned_split else ""))
    if zeros:
        lines.append(f"- {'、'.join(zeros)}：都是 0")
    tp = sum(r.approved for r in results)
    tr = sum(r.rejected for r in results)
    tl = sum(r.left for r in results)
    tk = sum(r.over350 for r in results)
    anomalies.extend(extra)
    tail = " ".join(anomalies) if anomalies else "这圈没有异常。"
    tb = sum(r.banned for r in results)
    ts = sum(r.banned_split for r in results)
    tt = sum(r.banned_tenx for r in results)
    lines.append(f"合计{_counts_text(tp, tr, tl, tk)}" + (f"，渠道黑名单禁用 {tb} 个号" if tb else "")
                 + (f"，10倍禁用 {tt} 个号" if tt else "")
                 + (f"，分笔4倍禁用 {ts} 个号" if ts else "") + f"。{tail}")
    if next_started:
        lines.append("")
        lines.append(f"第{round_no + 1}圈已经开始了。")
    return "\n".join(lines)


def fmt_uid(uid: str) -> str:
    return f"{uid[:4]}…{uid[-5:]}" if len(uid) >= 10 else uid



INCOMPLETE_NOTE_WORDS = ("没审完", "弹窗没关", "重试仍失败", "页面操作出错", "出错后整个脚本停下", "卡住后")


def left_order_key(row: Row) -> str:
    """留单的唯一键：有订单号用订单号，没有就用 UID|提现金额（站点由调用方另外拼）。"""
    return str(row.order_no) if row.order_no else f"{row.uid}|{row.amount}"


def site_review_clean(res: SiteResult, is_fatal_site: bool = False) -> bool:
    """这个站这一圈是不是「完整正常审完」：跳过 / 没读到表 / 中途出错 / 整体停下，都不算（旧计时保留，不清零）。"""
    if res.skipped or is_fatal_site:
        return False
    return not any(w in str(n) for n in (res.notes or []) for w in INCOMPLETE_NOTE_WORDS)


def left_items(res: SiteResult) -> List[Dict[str, Any]]:
    out = []
    for row, dec in res.table:
        if dec.verdict != LEAVE:
            continue
        out.append({"key": left_order_key(row), "uid": str(row.uid), "order_no": str(row.order_no or ""),
                    "amount": str(row.amount), "reason": dec.reason})
    return out


def track_left(tracker: Any, res: SiteResult, is_fatal_site: bool = False) -> Dict[str, Any]:
    """记录这个站这一圈留单的首次发现时间，返回 {留单键: LeftInfo}。任何异常都当没有（不影响审单）。"""
    try:
        return tracker.observe_site(res.site, left_items(res), site_review_clean(res, is_fatal_site), label=site_short(res.site))
    except Exception:
        return {}


def format_overdue_block(results: Sequence[SiteResult], minutes: float) -> str:
    """圈末「🔴 超时未处理」区块（纯文本）；没有超时单或功能关闭 → 空串。"""
    infos: List[Any] = []
    for r in results:
        infos.extend((getattr(r, "left_info", None) or {}).values())
    return LO.overdue_block(infos, minutes)


def format_left_list(results: Sequence[SiteResult]) -> str:
    """留给用户的单：先列 >=350，再列其余。没有留单就写「无」。"""
    over, other = [], []
    for res in results:
        if res.skipped:
            continue
        name = site_short(res.site)
        for row, dec in res.table:
            if dec.verdict != LEAVE:
                continue
            item = f"{name} {fmt_uid(row.uid)} 提现 {row.amount}，{dec.reason}"
            info = (getattr(res, "left_info", None) or {}).get(left_order_key(row))
            if info is not None and info.tag():
                item += f"  {info.tag()}"
            if rules.over_350(row):
                over.append(item)
            else:
                other.append(item)
    if not over and not other:
        return "留给你：无"
    lines = ["留给你："]
    if over:
        lines.append("≥350：")
        lines.extend(f"- {x}" for x in over)
    if other:
        if over:
            lines.append("其余：")
        lines.extend(f"- {x}" for x in other)
    return "\n".join(lines)


def default_report_txt_path() -> str:
    """Windows 用桌面；别的系统用家目录/Desktop。"""
    desktop = ""
    if os.name == "nt":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(None, 0, None, 0, buf)
            desktop = buf.value
        except Exception:
            desktop = ""
    if not desktop and os.name != "nt":            # Linux（box）：放在脚本目录 reports/ 里
        return os.path.join(HERE, "reports", "APEX审核报告.txt")
    if not desktop:
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    return os.path.join(desktop, "APEX审核报告.txt")


def resolve_report_txt_path(cfg: Dict[str, Any]) -> str:
    raw = str(cfg.get("report_txt_path") or "").strip()
    if not raw or raw.lower() in {"desktop", "desktop/apex审核报告.txt"}:
        return default_report_txt_path()
    if not os.path.isabs(raw):
        return os.path.join(HERE, raw)
    return raw


def append_report_txt(path: str, report: str, left_list: str, round_no: int) -> str:
    """追加一圈汇报到桌面文本（UTF-8，新文件带 BOM，方便记事本显示中文）。失败不抛，返回说明。"""
    body = report.replace("埃里温时间", "亚美尼亚时间").rstrip() + "\n\n" + left_list.rstrip() + "\n\n" + ("-" * 40) + "\n\n"
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        new_file = not (os.path.exists(path) and os.path.getsize(path) > 0)
        with open(path, "w" if new_file else "a", encoding="utf-8-sig" if new_file else "utf-8") as f:
            f.write(body)
        return path
    except Exception as e:
        return f"（没写上桌面报告：{type(e).__name__}: {e}）"


def decision_table(site: str, table: Sequence[Tuple[Row, Decision]]) -> str:
    out = [f"[{site_short(site)}] 读到 {len(table)} 单"]
    for r, d in table:
        out.append(f"  {fmt_uid(r.uid):<14} 提现{str(r.amount):>8}  {r.user_type or '?':<4} → {d.verdict}  {d.reason}")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 浏览器部分（playwright 在用到时才 import，这样没装 playwright 也能跑单元测试）
# ---------------------------------------------------------------------------
JS_EXTRACT = """
(cfg) => {
  const tables = [...document.querySelectorAll(cfg.table)];
  let ti = -1;
  for (let i = 0; i < tables.length; i++) {
    const ths = [...tables[i].querySelectorAll(cfg.table_header_cells)];
    if (ths.some(th => (th.innerText || '').replace(/\\s+/g, '') === cfg.must)) { ti = i; break; }
  }
  if (ti < 0) return null;
  const t = tables[ti];
  const headers = [...t.querySelectorAll(cfg.table_header_cells)].map(th => (th.innerText || '').trim());
  const rows = [];
  [...t.querySelectorAll(cfg.table_body_rows)].forEach((tr, di) => {
    const cells = [...tr.querySelectorAll(cfg.row_cells)].map(td => (td.innerText || '').trim());
    rows.push({dom_index: di, cells: cells, checked: tr.querySelector(cfg.checked) !== null});
  });
  return {table_index: ti, headers: headers, rows: rows};
}
"""

JS_DIALOG_DUMP = r"""
(sel) => {
  const vis = e => { const s = getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0; };
  const txt = e => (e.innerText || '').trim();
  const labelOf = (inp) => {
    const fi = inp.closest('.el-form-item');
    if (fi) { const l = fi.querySelector('.el-form-item__label'); if (l) return txt(l); }
    if (inp.id) { const l = document.querySelector('label[for="' + inp.id + '"]'); if (l) return txt(l); }
    return inp.getAttribute('aria-label') || inp.getAttribute('placeholder') || '';
  };
  return [...document.querySelectorAll(sel)].filter(vis).map(d => ({
    root_class: typeof d.className === 'string' ? d.className : '',
    tag: d.tagName.toLowerCase(),
    title: [...d.querySelectorAll('.el-dialog__title, .el-message-box__title, .el-drawer__title, header')].map(txt).filter(Boolean),
    body: [...d.querySelectorAll('.el-dialog__body, .el-message-box__message, .el-message-box__content, .el-drawer__body')].map(txt).filter(Boolean),
    text: txt(d).slice(0, 4000),
    count_matches: (txt(d).match(/\d+\s*(笔|个|条|人|位|名|用户|账号|单)/g) || []),
    buttons: [...d.querySelectorAll('button')].map(b => ({text: txt(b), cls: b.className, disabled: !!b.disabled || b.getAttribute('aria-disabled') === 'true', aria: b.getAttribute('aria-label') || '', visible: vis(b)})),
    inputs: [...d.querySelectorAll('input, textarea, select')].map(i => ({tag: i.tagName.toLowerCase(), type: i.type || '', value: i.value, checked: !!i.checked, placeholder: i.getAttribute('placeholder') || '', label: labelOf(i), readonly: !!i.readOnly, disabled: !!i.disabled, visible: vis(i)})),
    radios_checked: [...d.querySelectorAll('.el-radio.is-checked, .el-checkbox.is-checked, .el-switch.is-checked')].map(txt),
    html: d.outerHTML.slice(0, 12000)
  }));
}
"""

JS_PROBE = r"""
(cfg) => {
  const clip = (s, n) => { s = String(s == null ? '' : s); return s.length > n ? s.slice(0, n) + '...[+' + (s.length - n) + ']' : s; };
  const vis = (e) => { const st = getComputedStyle(e); return st.display !== 'none' && st.visibility !== 'hidden' && e.getClientRects().length > 0; };
  const path = (e) => { const parts = []; let n = e; for (let i = 0; n && n.nodeType === 1 && i < 5; i++, n = n.parentElement) { let t = n.tagName.toLowerCase(); if (n.id) t += '#' + n.id; const c = (typeof n.className === 'string' ? n.className : '').trim().split(/\s+/).filter(Boolean).slice(0, 3); if (c.length) t += '.' + c.join('.'); parts.unshift(t); } return parts.join(' > '); };
  const attrs = (e) => { const o = {}; for (const a of e.attributes) { if (a.name === 'class' || a.name === 'style') continue; o[a.name] = clip(a.value, 120); } return o; };
  const ctl = (e) => ({tag: e.tagName.toLowerCase(), text: clip((e.innerText || e.value || '').trim(), 80), cls: typeof e.className === 'string' ? clip(e.className, 160) : '', attrs: attrs(e), visible: vis(e), disabled: !!e.disabled || /is-disabled/.test(typeof e.className === 'string' ? e.className : ''), path: path(e), html: clip(e.outerHTML, 500)});
  const CTL = 'button, a, [role=button], .el-button, .el-switch, .el-dropdown, .el-dropdown-link, .el-select, .el-checkbox, .el-radio, [class*=btn], [class*=action], [class*=operate]';
  const KEY = /禁用|会员状态|账号状态|操作|批量|封|没收|冻结|拉黑|启用|状态/;
  const out = {url: location.href, title: document.title, at: new Date().toISOString()};
  const tables = [...document.querySelectorAll(cfg.table)];
  out.tables = tables.map((t, i) => ({index: i, cls: clip(t.className, 120), parent_cls: clip((t.parentElement && t.parentElement.className) || '', 120),
    headers: [...t.querySelectorAll(cfg.header_cells)].map(th => (th.innerText || '').trim()), body_rows: t.querySelectorAll(cfg.body_rows).length}));
  const main = tables[cfg.ti];
  out.main_table_index = cfg.ti;
  if (main) {
    const hcs = [...main.querySelectorAll(cfg.header_cells)];
    const heads = hcs.map(th => (th.innerText || '').trim().replace(/\s+/g, ''));
    out.main_headers = heads;
    out.header_html = {};
    heads.forEach((h, i) => { if (/渠道|账号状态|会员状态|操作|UID|状态/.test(h)) out.header_html[i + ':' + h] = clip(hcs[i].outerHTML, 600); });
    const trs = [...main.querySelectorAll(cfg.body_rows)].slice(0, cfg.max_rows);
    out.rows = [];
    trs.forEach((tr, ri) => {
      const tds = [...tr.querySelectorAll(cfg.row_cells)];
      const texts = tds.map(td => clip((td.innerText || '').trim().replace(/\s+/g, ' '), 60));
      const has14993 = texts.some(t => /(^|\D)14993(\D|$)/.test(t));
      const e = {i: ri, cells: texts};
      if (ri < 3 || (has14993 && out.rows.filter(x => x.html).length < 6)) {
        e.html = clip(tr.outerHTML, 7000);
        e.key_cells_html = {};
        heads.forEach((h, ci) => { if (tds[ci] && /渠道|账号状态|会员状态|操作|UID/.test(h)) e.key_cells_html[ci + ':' + h] = clip(tds[ci].outerHTML, 900); });
        e.controls = [...tr.querySelectorAll(CTL)].slice(0, 40).map(ctl);
      }
      out.rows.push(e);
    });
  }
  // 其他表（固定列的副本，常把「操作」放在这里）：看有没有 操作 列，抓前 3 行的控件
  out.other_tables_with_action = [];
  tables.forEach((t, i) => {
    if (i === cfg.ti) return;
    const heads = [...t.querySelectorAll(cfg.header_cells)].map(th => (th.innerText || '').trim().replace(/\s+/g, ''));
    if (!heads.some(h => /操作|会员状态|账号状态|渠道/.test(h))) return;
    const trs = [...t.querySelectorAll(cfg.body_rows)].slice(0, 3);
    out.other_tables_with_action.push({index: i, headers: heads, rows: trs.map(tr => ({
      cells: [...tr.querySelectorAll(cfg.row_cells)].map(td => clip((td.innerText || '').trim().replace(/\s+/g, ' '), 60)),
      controls: [...tr.querySelectorAll(CTL)].slice(0, 40).map(ctl), html: clip(tr.outerHTML, 3000)}))});
  });
  // 工具栏 / 表格外的按钮
  const outside = [...document.querySelectorAll(CTL)].filter(e => !e.closest(cfg.table) && vis(e));
  out.toolbar_button_texts = outside.map(e => clip((e.innerText || '').trim(), 40)).filter(Boolean).slice(0, 100);
  out.toolbar_matches = outside.filter(e => KEY.test(e.innerText || '') || /ban|disable|forbid|status|freeze/i.test((typeof e.className === 'string' ? e.className : '') + ' ' + (e.getAttribute('data-v-') || ''))).slice(0, 30).map(ctl);
  out.form_labels = [...document.querySelectorAll('.el-form-item__label')].filter(vis).map(e => clip((e.innerText || '').trim(), 30)).slice(0, 40);
  out.menu_items = [...document.querySelectorAll('.el-menu-item, .el-submenu__title, .el-tabs__item')].filter(e => /会员|用户|玩家|禁用/.test(e.innerText || '')).slice(0, 20).map(e => ({text: clip((e.innerText || '').trim(), 40), path: path(e), href: e.getAttribute('href') || (e.querySelector('a') && e.querySelector('a').getAttribute('href')) || '', index: e.getAttribute('index') || ''}));
  return out;
}
"""

JS_VISIBLE_TEXTS = """
(sel) => [...document.querySelectorAll(sel)].filter(e => {
  const s = getComputedStyle(e);
  return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0;
}).map(e => (e.innerText || e.value || '').trim())
"""

JS_VISIBLE_INPUT_VALUES = """
(sel) => [...document.querySelectorAll(sel)].filter(e => {
  const s = getComputedStyle(e);
  return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0;
}).map(e => (e.value !== undefined && e.value !== '' ? e.value : (e.innerText || '')).trim())
"""


def beep() -> None:
    try:
        import winsound
        for _ in range(3):
            winsound.Beep(1200, 400)
    except Exception:
        print("\a\a\a", end="", flush=True)


def alarm(msg: str) -> None:
    print("\n" + "=" * 60)
    print("!!! " + msg)
    print("=" * 60, flush=True)
    beep()


NONINTERACTIVE = os.environ.get("APEX_NONINTERACTIVE") == "1"   # 后台跑（没人在控制台前）：不 input()，改成等 stop.txt


def ask(msg: str) -> str:
    beep()
    if NONINTERACTIVE:
        stop = os.path.join(HERE, "stop.txt")
        print(f"[后台模式] {msg} —— 新建 {stop} 即继续/退出", flush=True)
        while not os.path.exists(stop):
            time.sleep(2)
        return ""
    return input(msg)


class Reviewer:
    def __init__(self, cfg: Dict[str, Any], ctx: Any, dry_run: bool):
        self.cfg = cfg
        self.sel = cfg["selectors"]
        self.txt = cfg["texts"]
        self.ctx = ctx
        self.dry_run = dry_run
        self.pages: Dict[str, Any] = {}
        self.visited: set = set()
        self.problems: List[str] = []        # 页面脚本错误、原生弹窗
        self.cur: Optional["SiteResult"] = None
        self.last_note = ""
        self.confirm_in_flight = False       # 正在点批量弹窗里的确认（出错时不能重试）
        self.on_stuck = None                 # 卡住时的诊断回调 (site, exc)
        self.last_confirm_unknown = False    # 点「确认」时浏览器被关，不知道提交了没有（主循环据此不重试）

    # ---------------- 页面/标签页 ----------------
    def _attach(self, page: Any) -> None:
        def on_pageerror(err):
            self.problems.append(f"页面脚本错误: {str(err)[:200]}")

        def on_dialog(d):
            self.problems.append(f"原生弹窗({d.type}): {d.message[:200]}")
            try:
                d.dismiss()          # 取消，绝不 accept
            except Exception:
                pass

        page.on("pageerror", on_pageerror)
        page.on("dialog", on_dialog)

    def get_page(self, site: str) -> Any:
        if site in self.pages:
            return self.pages[site]
        pages = [p for p in self.ctx.pages if p.url in ("about:blank", "chrome://newtab/", "") and p not in self.pages.values()]
        page = pages[0] if pages else self.ctx.new_page()
        self._attach(page)
        self.pages[site] = page
        return page

    def vis(self, selector: str) -> str:
        """给逗号分隔的选择器每一段都加 :visible。"""
        return ", ".join(f"{s.strip()}:visible" for s in selector.split(",") if s.strip())

    def visible_texts(self, page: Any, selector: str) -> List[str]:
        return page.evaluate(JS_VISIBLE_TEXTS, selector)

    def check_fatal(self, page: Any) -> None:
        if self.cfg.get("stop_on_pageerror", True) and self.problems:
            msg = "；".join(self.problems)
            self.problems.clear()
            alarm(f"页面出错，停下：{msg}")
            raise FatalStop(msg)
        words = self.txt["fatal_popup_words"]
        for t in self.visible_texts(page, self.sel["popups"]):
            if any(w in t for w in words):
                alarm(f"出现错误弹窗，停下，我没有点确定：{t[:120]!r}")
                raise FatalStop(f"错误弹窗: {t[:120]}")

    def assert_no_dialog(self, page: Any) -> None:
        self.check_fatal(page)
        shown = [t for t in self.visible_texts(page, self.sel["dialog_root"]) if t]
        if shown and all(t.strip().startswith((self.txt["title_approve"], self.txt["title_reject"])) for t in shown):
            # 上一次没走完留下的 批量通过/批量拒绝 确认框（例如 m7「出款下单」）：点取消、清勾选，再按正常流程重新核对后提交
            print(f"  发现上次留下的确认框，点取消后重新走正常流程：{shown[0][:80]!r}", flush=True)
            self._cancel_dialogs(page)
            page.wait_for_timeout(1500)
            try:
                self.uncheck_all(page)
            except Exception:
                pass
            shown = [t for t in self.visible_texts(page, self.sel["dialog_root"]) if t]
        if shown:
            alarm(f"页面上有不认识的弹窗，停下，我没有点任何按钮：{shown[0][:120]!r}")
            raise FatalStop("不认识的弹窗")

    # ---------------- 登录 / 进入页面 ----------------
    def _login_visible(self, page: Any) -> bool:
        try:
            return page.locator(self.vis(self.sel["login_indicator"])).count() > 0
        except Exception:
            return False

    def _table_visible(self, page: Any) -> bool:
        try:
            return self.extract(page) is not None
        except Exception:
            return False

    def _goto(self, page: Any, site: str) -> None:
        url = site_url(self.cfg, site)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:                       # IP 封了/网络错误：跳过这个站，汇报网址
            raise SiteSkip(f"打不开 {url}（{type(e).__name__}）")

    def open_site(self, site: str) -> Any:
        page = self.get_page(site)
        if window_focus_enabled(self.cfg):      # 默认不置顶、不抢焦点（20261211c）
            try:
                page.bring_to_front()
            except Exception:
                pass
        url = site_url(self.cfg, site)
        if site not in self.visited:
            self._goto(page, site)
            self.visited.add(site)
        elif not host_matches(page.url, self.cfg, site) or "paymentWithdraw" not in page.url:
            self._goto(page, site)
        for attempt in range(4):
            deadline = time.time() + 15
            while time.time() < deadline:
                if not host_matches(page.url, self.cfg, site):
                    raise SiteSkip(f"标签页域名不对（{urlparse(page.url).hostname}），不动它。网址 {url}")
                if self._table_visible(page):
                    self.check_fatal(page)
                    return page
                if self._login_visible(page) or "login" in page.url.lower():
                    break
                time.sleep(0.5)
            if self._login_visible(page) or "login" in page.url.lower():
                alarm(f"{site_short(site)} 需要登录：请在浏览器里手动登录（脚本不会填任何账号密码）。")
                if NONINTERACTIVE:      # 后台模式：最多等 10 分钟，自己看登录页消失
                    t_end = time.time() + 600
                    while time.time() < t_end and (self._login_visible(page) or "login" in page.url.lower()):
                        time.sleep(2)
                    if "paymentWithdraw" not in page.url:
                        self._goto(page, site)
                    continue
                ans = ask("登录好以后回到这里按回车继续；输入 s 再回车=跳过这个站：")
                if ans.strip().lower() == "s":
                    raise SiteSkip(f"需要登录，已跳过。网址 {url}")
                if "paymentWithdraw" not in page.url:
                    self._goto(page, site)
                continue
            break
        raise SiteSkip(f"没有看到提现订单表格（选择器可能要改）。网址 {url}")

    # ---------------- 读表 ----------------
    def extract(self, page: Any) -> Optional[Dict[str, Any]]:
        s = self.sel
        return page.evaluate(JS_EXTRACT, {
            "table": s["table"], "table_header_cells": s["table_header_cells"],
            "table_body_rows": s["table_body_rows"], "row_cells": s["row_cells"],
            "checked": s["row_checkbox_checked"], "must": s["table_must_have_header"],
        })

    def read_page_rows(self, page: Any) -> Tuple[List[str], List[Row], Dict[str, Any]]:
        raw = self.extract(page)
        if raw is None:
            raise SiteSkip("读不到表格")
        rows = parse_rows(raw["headers"], [r["cells"] for r in raw["rows"]], self.cfg["columns"])
        return raw["headers"], rows, raw

    def _filters_ok(self, page: Any) -> Tuple[bool, bool]:
        pend = self.txt["pending_status"]
        status_ok = any(pend in t for t in self.visible_texts(page, self.sel["status_select"]))
        sizes = page.evaluate(JS_VISIBLE_INPUT_VALUES, self.sel["page_size_input"])
        size_ok = any("100" in v for v in sizes)
        return status_ok, size_ok

    def _pick_option(self, page: Any, select_loc: Any, option_text: str) -> bool:
        """点开一个 el-select，选文字完全等于 option_text 的选项。只做这一件事。"""
        select_loc.first.click(timeout=5000)
        time.sleep(0.4)
        opts = page.locator(".el-select-dropdown__item:visible").filter(has_text=re.compile(rf"^\s*{re.escape(option_text)}\s*$"))
        if opts.count() < 1:
            texts = page.evaluate(JS_VISIBLE_TEXTS, ".el-select-dropdown__item")
            print(f"  找不到选项「{option_text}」，当前下拉选项：{texts[:20]}")
            page.keyboard.press("Escape")
            return False
        opts.first.click(timeout=CLICK_TIMEOUT_MS)
        time.sleep(0.4)
        return True

    def auto_set_filters(self, page: Any, status_ok: bool, size_ok: bool) -> None:
        """把 状态 设成 待审核、每页设成 100 条/页（只动这两个下拉框，不点查询）。"""
        if not status_ok:
            label = page.locator(".el-form-item__label").filter(has_text=re.compile(r"^\s*状态\s*$"))
            item = page.locator(".el-form-item").filter(has=label)
            self._pick_option(page, item.locator(".el-select"), self.txt["pending_status"])
        if not size_ok:
            self._pick_option(page, page.locator(".el-pagination__sizes .el-select:visible"), "100条/页")

    def ensure_filters(self, page: Any, site: str) -> None:
        """每站每圈都真的读一次：状态=待审核、每页 100 条。能自动设就自动设，不行再让你手动设一下。"""
        for attempt in range(3):
            status_ok, size_ok = self._filters_ok(page)
            if status_ok and size_ok:
                return
            if attempt == 0 and self.cfg.get("auto_filters", True):
                try:
                    self.auto_set_filters(page, status_ok, size_ok)
                except Exception as e:
                    print(f"  自动设筛选失败：{type(e).__name__}: {str(e)[:120]}", flush=True)
                    try:
                        dbg = page.evaluate("""() => ({
                          url: location.href,
                          pagination: [...document.querySelectorAll('[class*=pagination]')].map(e => e.outerHTML.slice(0, 2500)).slice(0, 4),
                          dropdown_items: [...document.querySelectorAll('.el-select-dropdown__item')].map(e => [e.innerText, e.getBoundingClientRect().width > 0]),
                          selects: [...document.querySelectorAll('.el-select')].map(e => [e.innerText, e.getBoundingClientRect().width > 0, e.parentElement.className])})""")
                        with open(os.path.join(HERE, "logs", "filter-debug.json"), "w", encoding="utf-8") as f:
                            json.dump(dbg, f, ensure_ascii=False, indent=1)
                    except Exception:
                        pass
                continue
            if NONINTERACTIVE:
                raise SiteSkip(f"状态/每页条数没设对（状态{'OK' if status_ok else '不是待审核'}，每页{'OK' if size_ok else '不是100'}）")
            if attempt == 1:
                alarm(f"{site_short(site)}：状态下拉框{'OK' if status_ok else '不是「待审核」'}，"
                      f"每页条数{'OK' if size_ok else '不是 100 条/页'}。")
                ask("请在浏览器里手动设成 待审核 + 100条/页（别按 F5），设好后按回车：")
        raise SiteSkip("状态/每页条数没设对（待审核 + 100条/页）")

    def click_button(self, scope: Any, key: str, text: str) -> None:
        """只点允许的按钮；点之前核对按钮上的文字完全一致。"""
        if any(w in text for w in FORBIDDEN_BUTTON_WORDS):
            raise FatalStop(f"拒绝点按钮：{text}")
        css = self.sel.get(key, "") if key else ""
        loc = scope.locator(css) if css else scope.get_by_role("button", name=text, exact=True)
        if loc.count() < 1:
            raise SiteSkip(f"找不到按钮「{text}」")
        btn = loc.first
        label = (btn.inner_text() or "").strip()
        if re.sub(r"\s+", "", label) != re.sub(r"\s+", "", text):
            alarm(f"按钮文字不对：想点「{text}」，实际是「{label}」，没有点。")
            raise FatalStop(f"按钮文字不符 {label!r} != {text!r}")
        if btn.is_disabled():
            raise SiteSkip(f"按钮「{text}」是灰的")
        btn.click(timeout=CLICK_TIMEOUT_MS)

    @staticmethod
    def empty_table_reread_wait(wait_s: Any) -> float:
        """查询后 0 条时要不要再等再读：<=0 则立即去下一站，不再 sleep、也不多读一次。"""
        try:
            w = float(wait_s or 0)
        except (TypeError, ValueError):
            w = 0.0
        return w if w > 0 else 0.0

    def query(self, page: Any) -> None:
        """每次检查只点一次 查询。"""
        self.click_button(page, "btn_query", "查询")
        try:
            page.locator(self.sel["loading_mask"]).first.wait_for(state="hidden", timeout=int(self.cfg["query_timeout_s"] * 1000))
        except Exception:
            pass

    def _pager_total(self, page: Any) -> Optional[int]:
        ts = self.visible_texts(page, self.sel["pager_total"])
        for t in ts:
            n = parse_number(t)
            if n is not None:
                return int(n)
        return None

    def read_site(self, site: str) -> Tuple[Any, List[Row], int]:
        """进站、核对、点一次查询、读表（含重读规则）。返回 (page, 全部行, 第1页行数)。"""
        page = self.open_site(site)
        self.assert_no_dialog(page)
        self.ensure_filters(page, site)
        self.query(page)
        self.check_fatal(page)

        _, rows, raw = self.read_page_rows(page)
        wait = self.empty_table_reread_wait(self.cfg.get("reread_wait_s", 0))
        if not rows and wait:   # >0 才等再读；0 = 空表立刻去下一站，不二次点查询
            time.sleep(wait)
            _, rows, raw = self.read_page_rows(page)
        for _ in range(3):   # 关联数显示 - ：等一下重读
            if all(r.ip is not None and r.device is not None and r.cpf is not None for r in rows):
                break
            time.sleep(2)
            _, rows, raw = self.read_page_rows(page)
        pend = self.txt["pending_status"]
        if any(pend not in r.status for r in rows):
            time.sleep(2)
            _, rows, raw = self.read_page_rows(page)
            if any(pend not in r.status for r in rows):
                raise SiteSkip("列表里有不是「待审核」的行，列表不稳定，没动")
        first_page = len(rows)

        total = self._pager_total(page)
        pages_read = 1
        while total is not None and len(rows) < total and pages_read < 50:
            nxt = page.locator(self.sel["pager_next"])
            if nxt.count() < 1 or nxt.first.is_disabled():
                break
            nxt.first.click(timeout=CLICK_TIMEOUT_MS)
            pages_read += 1
            time.sleep(1.0)
            _, more, _ = self.read_page_rows(page)
            if not more:
                break
            rows.extend(more)
        if pages_read > 1:
            prev = page.locator(self.sel["pager_prev"])
            for _ in range(pages_read - 1):
                if prev.count() < 1 or prev.first.is_disabled():
                    break
                prev.first.click(timeout=CLICK_TIMEOUT_MS)
                time.sleep(1.0)
        if total is not None and len(rows) != total:
            self.last_note = f"表格共 {total} 条但只读到 {len(rows)} 条"
        self.channel_probe(page, site, raw)      # 只读诊断：出任何错都不影响审单
        return page, rows, first_page

    # ---------------- 勾选 ----------------
    def _find_index(self, raw: Dict[str, Any], key: str) -> Optional[int]:
        rows = parse_rows(raw["headers"], [r["cells"] for r in raw["rows"]], self.cfg["columns"])
        # parse_rows 可能跳过不是数据行的行，所以用 cells 数量同样的规则对齐
        data = [r for r in raw["rows"] if len(r["cells"]) >= len(raw["headers"]) - 2]
        for rr, d in zip(rows, data):
            if rr.key == key:
                return d["dom_index"]
        return None

    def _row_locator(self, page: Any, raw: Dict[str, Any], dom_index: int) -> Any:
        s = self.sel
        return page.locator(s["table"]).nth(raw["table_index"]).locator(s["table_body_rows"]).nth(dom_index)

    def checked_keys(self, page: Any) -> List[str]:
        raw = self.extract(page)
        if raw is None:
            raise SiteSkip("读不到表格")
        rows = parse_rows(raw["headers"], [r["cells"] for r in raw["rows"]], self.cfg["columns"])
        data = [r for r in raw["rows"] if len(r["cells"]) >= len(raw["headers"]) - 2]
        return [rr.key for rr, d in zip(rows, data) if d["checked"]]

    def uncheck_all(self, page: Any) -> None:
        for _ in range(400):
            raw = self.extract(page)
            if raw is None:
                return
            target = next((r for r in raw["rows"] if r["checked"]), None)
            if target is None:
                return
            self._row_locator(page, raw, target["dom_index"]).locator(self.sel["row_checkbox"]).first.click(timeout=CLICK_TIMEOUT_MS)
        raise FatalStop("取消勾选一直不成功")

    def check_row(self, page: Any, key: str) -> bool:
        """每次都重新读表、按 订单号+UID+提现金额 重新找行，再点这一行最前面的勾选框。"""
        raw = self.extract(page)
        if raw is None:
            return False
        idx = self._find_index(raw, key)
        if idx is None:
            return False
        self._row_locator(page, raw, idx).locator(self.sel["row_checkbox"]).first.click(timeout=CLICK_TIMEOUT_MS)
        return True

    # ---------------- 弹窗 ----------------
    def _dialog(self, page: Any) -> Any:
        loc = page.locator(self.vis(self.sel["dialog_root"]))
        return loc

    def _cancel_dialogs(self, page: Any) -> None:
        cancel = self.txt["cancel_button"]
        try:
            n = self._dialog(page).count()
            for i in range(n):
                d = self._dialog(page).nth(i)
                b = d.get_by_role("button", name=cancel, exact=True)
                if b.count():
                    b.first.click(timeout=CLICK_TIMEOUT_MS)
        except Exception:
            pass

    def submit_batch(self, page: Any, site: str, kind: str, rows: List[Row], res: SiteResult) -> None:
        name = site_short(site)
        title = self.txt["title_reject" if kind == "reject" else "title_approve"]
        btn_key = "btn_batch_reject" if kind == "reject" else "btn_batch_approve"
        plan = len(rows)
        keys = [r.key for r in rows]

        def skip(msg: str) -> None:
            res.notes.append(f"{title}（计划 {plan} 笔）没有提交：{msg}，这批留到下一圈。")
            print(f"  [{name}] {title} 没提交：{msg}")

        self.assert_no_dialog(page)
        self.uncheck_all(page)
        for k in keys:
            if not self.check_row(page, k):
                self.uncheck_all(page)
                return skip("计划的单在勾选时已经不在列表里")
        got = self.checked_keys(page)
        if sorted(got) != sorted(keys):
            self.uncheck_all(page)
            return skip(f"勾上的单和计划不一致（勾了 {len(got)} 笔，计划 {plan} 笔）")

        self.check_fatal(page)
        self.click_button(page, btn_key, title)
        try:
            page.locator(self.vis(self.sel["dialog_root"])).first.wait_for(state="visible", timeout=5000)
        except Exception:
            self.check_fatal(page)
            self.uncheck_all(page)
            return skip("点了按钮但没弹出弹窗")

        dlg_loc = self._dialog(page)
        if dlg_loc.count() != 1:
            self._cancel_dialogs(page)
            alarm(f"弹窗数量不对（{dlg_loc.count()} 个可见），已点取消，停下。")
            raise FatalStop("弹窗数量不对")
        dlg = dlg_loc.first
        titles = [t.strip() for t in dlg.locator(self.sel["dialog_title"]).all_inner_texts() if t.strip()]
        titles = list(dict.fromkeys(titles))   # 外壳里若有重复标题节点，去重后再比
        if titles != [title]:
            self._cancel_dialogs(page)
            alarm(f"弹窗标题不对：{titles}，应该只有「{title}」。已点取消，停下。")
            raise FatalStop(f"弹窗标题不对 {titles}")

        body = " ".join(dlg.locator(self.sel["dialog_body"]).all_inner_texts())
        m = re.search(r"(\d+)\s*笔", body)
        shown = int(m.group(1)) if m else None
        if shown != plan:
            self._cancel_dialogs(page)
            self.uncheck_all(page)
            return skip(f"弹窗笔数 {shown} 和计划 {plan} 不一样，已点取消")

        if kind == "reject":
            ok = self._set_multiplier(dlg)
            if not ok:
                self._cancel_dialogs(page)
                self.uncheck_all(page)
                return skip("倍数框不是正好 2.00（输入两次都不对），已点取消")
            if not self._remark_empty(dlg):
                self._cancel_dialogs(page)
                self.uncheck_all(page)
                return skip("备注框不是空的，已点取消")

        confirm = self.txt["reject_confirm_button" if kind == "reject" else "approve_confirm_button"]
        btn = dlg.get_by_role("button", name=confirm, exact=True)
        if btn.count() != 1:
            self._cancel_dialogs(page)
            self.uncheck_all(page)
            return skip(f"弹窗里找不到唯一的「{confirm}」按钮，已点取消")
        # 点确认这一下保留默认 30 秒；如果这一下出错/超时，不知道提交没提交 → 这一站本圈不重试
        self.confirm_in_flight = True
        btn.first.click()           # 批量不重试
        self.confirm_in_flight = False
        if not getattr(self, "_first_confirm_observed", False):
            self._first_confirm_observed = True
            try:
                self._observe_after_confirm(page, site, kind, plan, confirm)
            except Exception as e:
                print(f"  [观察 after-click] 失败（不影响提交）：{type(e).__name__}: {e}", flush=True)
        try:
            page.locator(self.vis(self.sel["dialog_root"])).first.wait_for(state="hidden", timeout=CONFIRM_CLOSE_WAIT_MS)
        except Exception as e:
            if is_closed_error(e):
                raise                      # 浏览器被关：交给自动恢复
            self.confirm_in_flight = False
            print(f"  [{name}] 点了确认后 30 秒弹窗还没关，可能后台慢；不重复提交，本圈跳过这个站，下一圈再审", flush=True)
            res.notes.append(f"{title}（计划 {plan} 笔）点了确认后 30 秒弹窗还没关：这一批算没确认（不知道交没交上），"
                             f"确认后弹窗没关，已跳过，下一圈再审。")
            self._cleanup_after_stuck_confirm(page, site)
            raise ConfirmPopupStuck("确认后弹窗没关，已跳过，下一圈再审", res)
        if getattr(self, "_first_confirm_observed", False) and not getattr(self, "_first_confirm_after_close", False):
            self._first_confirm_after_close = True
            try:
                self._observe_after_confirm(page, site, kind, plan, confirm, tag="after-close")
            except Exception as e:
                print(f"  [观察 after-close] 失败（不影响提交）：{type(e).__name__}: {e}", flush=True)

        done = plan
        if self.cfg.get("read_toast"):
            done = self._toast_success(page, plan)
        if kind == "reject":
            res.rejected += done
        else:
            res.approved += done
        print(f"  [{name}] {title} 已确认 {plan} 笔（记 {done}）")
        self.check_fatal(page)


    def _cleanup_after_stuck_confirm(self, page: Any, site: str) -> None:
        """确认后弹窗没关时收拾页面：只点「取消」（绝不点确认/确定），再重新打开这个站的提现页。
        下一圈进站时会照常刷新、重新读表、重新判断：单还在就再审，不在就说明已经交上去了。"""
        try:
            shown = [t for t in self.visible_texts(page, self.sel["dialog_root"]) if t]
            if shown and all(t.strip().startswith((self.txt["title_approve"], self.txt["title_reject"])) for t in shown):
                self._cancel_dialogs(page)
                page.wait_for_timeout(1000)
        except Exception as e:
            if is_closed_error(e):
                raise
        try:
            page.goto(site_url(self.cfg, site), wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            if is_closed_error(e):
                raise
            print(f"  [{site_short(site)}] 收拾页面时重新打开没成功（{type(e).__name__}），下一圈进站时会照常重新打开", flush=True)

    def _observe_after_confirm(self, page: Any, site: str, kind: str, plan: int, confirm: str, tag: str = "after-click") -> None:
        """第一次点确认后只看不点。失败不影响提交和写报告。假页面没有 evaluate 就直接跳过。"""
        if not callable(getattr(page, "evaluate", None)):
            return
        time.sleep(0.7)
        info: Dict[str, Any] = {"site": site, "kind": kind, "plan": plan, "confirm": confirm, "tag": tag, "time": datetime.now().isoformat(timespec="seconds")}
        try:
            info["page"] = page.evaluate(r"""() => {
              const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
                return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && e.getClientRects().length > 0; };
              const txt = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
              return {
                url: location.href,
                dialogs: [...document.querySelectorAll('.el-overlay.is-message-box, .el-overlay.el-modal-dialog, .el-message-box__wrapper, .el-dialog__wrapper')].filter(vis).map(e => ({cls: e.className, text: txt(e).slice(0, 400)})),
                toasts: [...document.querySelectorAll('.el-message, .el-notification, .el-message__content')].filter(vis).map(e => ({cls: e.className, text: txt(e).slice(0, 400)})),
                visible_pop_text: [...document.querySelectorAll('.el-message, .el-notification, .el-message-box, .el-dialog')].filter(vis).map(e => txt(e).slice(0, 400))
              };
            }""")
        except Exception as e:
            info["page_error"] = f"{type(e).__name__}: {e}"
        try:
            raw = self.extract(page)
            if raw:
                pend = self.txt["pending_status"]
                rows = parse_rows(raw["headers"], [r["cells"] for r in raw["rows"]], self.cfg["columns"])
                info["list_rows"] = len(rows)
                info["list_pending"] = sum(1 for r in rows if pend in (r.status or ""))
                try:
                    info["ticked"] = len(self.checked_keys(page))
                except Exception:
                    info["ticked"] = None
        except Exception as e:
            info["list_error"] = f"{type(e).__name__}: {e}"
        try:
            os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
            path = os.path.join(HERE, "logs", f"first-confirm-{tag}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False, indent=1)
        except Exception:
            path = "(write failed)"
        page_info = info.get("page") if isinstance(info.get("page"), dict) else None
        print(f"  [观察 {tag}] 第一次确认后：对话框={page_info.get('dialogs') if page_info else info.get('page_error')} 提示={page_info.get('toasts') if page_info else ''} 列表行数={info.get('list_rows')} 已勾选={info.get('ticked')} 记录={path}", flush=True)

    def _toast_success(self, page: Any, fallback: int) -> int:
        deadline = time.time() + 3
        while time.time() < deadline:
            for t in self.visible_texts(page, self.sel["toast"]):
                m = re.search(r"成功\s*(\d+)", t)
                if m:
                    return int(m.group(1))
            time.sleep(0.3)
        return fallback

    def _form_input(self, dlg: Any, label: str) -> Optional[Any]:
        item = dlg.locator(self.sel["form_item"], has_text=label)
        if item.count() < 1:
            return None
        inp = item.first.locator(self.sel["form_item_input"])
        return inp.first if inp.count() else None

    def _set_multiplier(self, dlg: Any) -> bool:
        """倍数框必须正好显示 2.00；不是就重新输入，最多两次，还不行返回 False（调用方点取消）。"""
        inp = self._form_input(dlg, self.txt["multiplier_label"])
        if inp is None:
            return False
        accept = [a.strip() for a in self.txt["multiplier_accept"]]
        if inp.input_value().strip() in accept:
            return True
        for _ in range(2):
            inp.click(timeout=CLICK_TIMEOUT_MS)
            inp.fill("")
            inp.fill("2")
            inp.press("Tab")
            if inp.input_value().strip() in accept:
                return True
        return False

    def _remark_empty(self, dlg: Any) -> bool:
        inp = None
        item = dlg.locator(self.sel["form_item"], has_text=self.txt["remark_label"])
        if item.count():
            f = item.first.locator("input, textarea")
            inp = f.first if f.count() else None
        return inp is None or inp.input_value().strip() == ""

    # ---------------- 一个站 ----------------
    # ---------------- 只读诊断：渠道列 / r9 的 禁用 控件（2026-12-04 阶段 1，不点任何东西）----------------
    def channel_probe(self, page: Any, site: str, raw: Dict[str, Any]) -> None:
        try:
            self._channel_probe(page, site, raw)
        except Exception as e:
            print(f"[诊断] {site_short(site)} 渠道诊断出错（不影响审单）：{type(e).__name__}: {str(e)[:150]}", flush=True)

    def _channel_probe(self, page: Any, site: str, raw: Dict[str, Any]) -> None:
        log_dir = os.path.join(HERE, self.cfg["log_dir"])
        os.makedirs(log_dir, exist_ok=True)
        headers = list(raw.get("headers") or [])
        ch_idx = [i for i, h in enumerate(headers) if "渠道" in norm_header(h)]
        uid_alias = [norm_header(a) for a in (self.cfg["columns"].get("uid") or ["UID"])]
        uid_idx = next((i for i, h in enumerate(headers) if norm_header(h) in uid_alias), None)
        data = [r for r in raw["rows"] if len(r["cells"]) >= len(headers) - 2]

        def cell(r: Dict[str, Any], i: Optional[int]) -> str:
            return r["cells"][i].strip() if i is not None and i < len(r["cells"]) else ""

        values: Dict[str, int] = {}
        per_row = []
        for r in data:
            vals = [cell(r, i) for i in ch_idx]
            for v in vals:
                values[v] = values.get(v, 0) + 1
            per_row.append({"uid": parse_uid(cell(r, uid_idx)), "channel": vals[0] if len(vals) == 1 else vals})
        entry = {
            "seen_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "headers": headers,
            "channel_header_indexes": ch_idx,
            "channel_headers": [headers[i] for i in ch_idx],
            "exact_渠道_count": sum(1 for h in headers if norm_header(h) == "渠道"),
            "has_channel_col": bool(ch_idx),
            "rows_read": len(data),
            "channel_value_counts": dict(sorted(values.items(), key=lambda kv: -kv[1])[:40]),
            "blank_channel_cells": values.get("", 0),
            "rows_with_14993": sum(1 for pr in per_row if rules._CHANNEL_RE.search(str(pr["channel"]))),
        }
        # 每个站一条，覆盖写：看看 渠道 这一列在哪些站的提现表里有
        scan_path = os.path.join(log_dir, "channel-scan.json")
        try:
            with open(scan_path, encoding="utf-8") as f:
                scan = json.load(f)
        except Exception:
            scan = {}
        scan[site] = entry
        with open(scan_path, "w", encoding="utf-8") as f:
            json.dump(scan, f, ensure_ascii=False, indent=1)

        if not rules.is_r9_site(site, self.cfg):
            return
        existing = [n for n in os.listdir(log_dir) if n.startswith("r9-probe-") and n.endswith(".json")]
        if len(existing) >= 6:                      # 最多留 6 份，别刷屏
            return
        s = self.sel
        dom = page.evaluate(JS_PROBE, {
            "table": s["table"], "header_cells": s["table_header_cells"], "body_rows": s["table_body_rows"],
            "row_cells": s["row_cells"], "ti": raw.get("table_index", 0), "max_rows": 150,
        })
        out = {"site": site, "channel_summary": entry, "rows": per_row, "dom": dom}
        name = "r9-probe-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"
        with open(os.path.join(log_dir, name), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print(f"[诊断] r9 渠道/禁用控件诊断已写 logs/{name}（渠道列：{'有' if ch_idx else '没找到'}，读到 {len(data)} 行）", flush=True)

    # ---------------- r9 渠道 14993：批量禁用 弹窗校准（阶段 A：只打开、记录、取消，不真禁用）----------------
    def _ban_calib_done(self) -> bool:
        d = os.path.join(HERE, self.cfg["log_dir"])
        try:
            return any(n.startswith("r9-ban-calib-") and n.endswith(".json") for n in os.listdir(d))
        except Exception:
            return False

    def _ban_calib_failures(self) -> int:
        d = os.path.join(HERE, self.cfg["log_dir"])
        try:
            return sum(1 for n in os.listdir(d) if n.startswith("r9-bancalib-fail-"))
        except Exception:
            return 0

    def _write_ban_log(self, prefix: str, info: Dict[str, Any]) -> str:
        d = os.path.join(HERE, self.cfg["log_dir"])
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, prefix + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=1, default=str)
        return path

    def kill_cfg(self) -> Dict[str, Any]:
        """config.json 的 kill_channel_rule（站点+渠道黑名单）。没有就是 {}（规则关）。"""
        k = self.cfg.get("kill_channel_rule")
        return k if isinstance(k, dict) else {}

    def split_cfg(self) -> Dict[str, Any]:
        """config.json 的 split_withdraw_ban_rule（分笔提款 4 倍）。没有就是 {}（= 用默认：开，30–200，4 倍）。"""
        k = self.cfg.get("split_withdraw_ban_rule")
        return k if isinstance(k, dict) else {}

    def tenx_cfg(self) -> Dict[str, Any]:
        """config.json 的 ten_x_ban_rule（10 倍禁用驳回）。没有就是 {}（= 用默认：开，10 倍）。"""
        k = self.cfg.get("ten_x_ban_rule")
        return k if isinstance(k, dict) else {}

    def net_cfg(self) -> Dict[str, Any]:
        """config.json 的 net_loss_approve_rule（200–20000 净亏直接通过）。没有就是 {}（= 用默认：开）。"""
        k = self.cfg.get("net_loss_approve_rule")
        return k if isinstance(k, dict) else {}

    def _click_ban_button(self, page: Any, site: str, ticked_rows: Sequence[Row]) -> None:
        """点「批量禁用」的唯一入口，只认这一个按钮文字。只允许三种情况：
        (a) 勾上的全是 渠道黑名单（kill_channel_rule 开着、本站+渠道命中、账号还没禁用）的单；
        (a2) 勾上的全是 分笔提款4倍（split_withdraw_ban_rule 开着、命中、账号还没禁用，所有站点）的单；
        (a3) 勾上的全是 10倍规则（ten_x_ban_rule 开着、命中、账号还没禁用，所有站点）的单；
             (a)+(a2)+(a3) 混着勾也行，只要每一单都命中其中一条；
        (b) r9 上勾上的全是渠道 14993 的单（旧的阶段 A 校准）。"""
        kill_ok = bool(ticked_rows) and all(rules.is_ban_target(r, site, self.kill_cfg(), self.split_cfg(), self.tenx_cfg())
                                            and not rules.is_disabled(r) for r in ticked_rows)
        if not kill_ok:
            if not rules.is_r9_site(site, self.cfg):
                raise FatalStop(f"批量禁用只允许 渠道黑名单 / 10倍 / 分笔4倍 命中的单 / r9，当前是 {site}")
            if not ticked_rows or not all(rules.is_r9_ban_channel(r) for r in ticked_rows):
                raise FatalStop("勾上的单不全是渠道 14993，不点批量禁用")
        loc = page.locator(".gva-btn-list button").filter(has_text=BAN_BUTTON_TEXT)
        if loc.count() != 1:
            raise SiteSkip(f"找不到唯一的「{BAN_BUTTON_TEXT}」按钮（{loc.count()} 个）")
        btn = loc.first
        label = re.sub(r"\s+", "", btn.inner_text() or "")
        if label != BAN_BUTTON_TEXT or any(w in label for w in BAN_DIALOG_FORBIDDEN_WORDS):
            alarm(f"按钮文字不对：想点「{BAN_BUTTON_TEXT}」，实际是「{label}」，没有点。")
            raise FatalStop(f"按钮文字不符 {label!r}")
        if btn.is_disabled():
            raise SiteSkip(f"「{BAN_BUTTON_TEXT}」是灰的")
        btn.click(timeout=CLICK_TIMEOUT_MS)

    def _dump_dialogs(self, page: Any) -> List[Dict[str, Any]]:
        return page.evaluate(JS_DIALOG_DUMP, self.sel["dialog_root"] + ", .el-message-box, .el-dialog, .el-drawer")

    def _dialog_open(self, page: Any) -> bool:
        try:
            return page.locator(self.vis(self.sel["dialog_root"])).count() > 0
        except Exception:
            return False

    def _cancel_ban_dialog(self, page: Any) -> str:
        """只点 取消；没有取消就点右上角关闭；再不行按 Esc。返回用了哪种方法。"""
        cancel = self.txt["cancel_button"]
        dlg = self._dialog(page)
        if dlg.count() >= 1:
            b = dlg.first.get_by_role("button", name=cancel, exact=True)
            if b.count() == 1:
                b.first.click(timeout=CLICK_TIMEOUT_MS)
                return "取消"
            x = dlg.first.locator(".el-message-box__headerbtn, .el-dialog__headerbtn, .el-drawer__close-btn")
            if x.count() >= 1:
                x.first.click(timeout=CLICK_TIMEOUT_MS)
                return "右上角关闭"
        page.keyboard.press("Escape")
        return "Esc"

    def ban_calibrate(self, page: Any, site: str, ban_rows: List[Row], res: "SiteResult") -> None:
        """勾上这些 14993 单 -> 点批量禁用 -> 原样记录弹窗 -> 取消 -> 核对没禁用 -> 取消勾选。全程不点确认。"""
        name = site_short(site)
        info: Dict[str, Any] = {"site": site, "time": datetime.now().isoformat(timespec="seconds"),
                                "planned": [{"uid": r.uid, "order_no": r.order_no, "amount": str(r.amount),
                                             "channel": r.channel, "acct_status": r.acct_status, "key": r.key} for r in ban_rows]}
        keys = [r.key for r in ban_rows]
        clicked = False
        try:
            self.assert_no_dialog(page)
            self.uncheck_all(page)
            for k in keys:
                if not self.check_row(page, k):
                    raise SiteSkip("14993 的单勾选时已经不在列表里")
            got = self.checked_keys(page)
            info["ticked_keys"] = got
            if sorted(got) != sorted(keys):
                raise SiteSkip(f"勾上的单和计划不一致（勾了 {len(got)}，计划 {len(keys)}）")
            self.check_fatal(page)
            self._click_ban_button(page, site, ban_rows)
            clicked = True
            try:
                page.locator(self.vis(self.sel["dialog_root"])).first.wait_for(state="visible", timeout=5000)
                info["dialog_appeared"] = True
            except Exception:
                info["dialog_appeared"] = False
            time.sleep(0.5)
            info["dialogs"] = self._dump_dialogs(page)
            info["cancel_method"] = self._cancel_ban_dialog(page)
            try:
                page.locator(self.vis(self.sel["dialog_root"])).first.wait_for(state="hidden", timeout=5000)
            except Exception:
                pass
            time.sleep(0.5)
            info["dialog_closed"] = not self._dialog_open(page) and not self._dump_dialogs(page)
            if not info["dialog_closed"]:
                info["dialogs_after_cancel"] = self._dump_dialogs(page)
                self._write_ban_log("r9-bancalib-fail-", info)
                alarm("批量禁用 弹窗点了取消还没关，停下（没有点确认）。")
                raise FatalStop("批量禁用弹窗取消后没关")
            _, now_rows, _ = self.read_page_rows(page)
            after = {r.key: r.acct_status for r in now_rows}
            info["acct_status_after"] = {k: after.get(k) for k in keys}
            info["still_enabled"] = all(after.get(k) is not None and not rules.is_disabled(Row(acct_status=after.get(k) or "")) for k in keys)
            self.uncheck_all(page)
            info["unticked"] = self.checked_keys(page) == []
            path = self._write_ban_log("r9-ban-calib-", info)
            res.notes.append(f"r9 批量禁用 弹窗已校准（只打开看、点了取消，没禁用），记录在 {os.path.basename(path)}；"
                             f"这 {len(keys)} 笔 14993 留给你。" + ("" if info["still_enabled"] else "注意：取消后账号状态看着不是启用，请人工看一下！"))
            print(f"  [{name}] 批量禁用 弹窗校准完成：{path}", flush=True)
            if not info["still_enabled"]:
                alarm("r9 批量禁用 校准：点了取消，但账号状态不是启用，请人工检查。")
        except FatalStop:
            raise
        except Exception as e:
            info["error"] = f"{type(e).__name__}: {str(e)[:300]}"
            try:
                if clicked and self._dialog_open(page):
                    info["cancel_method_on_error"] = self._cancel_ban_dialog(page)
                self.uncheck_all(page)
            except Exception:
                pass
            try:
                self._write_ban_log("r9-bancalib-fail-", info)
            except Exception:
                pass
            res.notes.append(f"r9 批量禁用 校准没做成（{info['error'][:120]}），14993 的单留给你。")
            print(f"  [{name}] 批量禁用 校准没做成：{info['error']}", flush=True)

    # ---------------- 渠道黑名单：主列表里 批量禁用（2026-12-09）----------------
    def _ban_uid_values(self, dlg: Any) -> Optional[List[str]]:
        """批量禁用 弹窗里 UID 框的内容（逗号/空格/换行分隔）。找不到框 -> None。"""
        item = dlg.locator(self.sel["form_item"], has_text="UID")
        if item.count() < 1:
            return None
        f = item.first.locator("textarea, input")
        if f.count() < 1:
            return None
        return [u for u in re.split(r"[\s,，;；]+", f.first.input_value() or "") if u]

    def kill_channel_ban(self, page: Any, site: str, ban_rows: Sequence[Row], res: SiteResult) -> set:
        """渠道黑名单 / 10倍 / 分笔4倍 命中、账号还没禁用的单：按 UID 去重勾上 -> 批量禁用 -> 弹窗逐项核对 -> 确认禁用 -> 重新查询核对。
        返回禁后核对确实已禁用的 UID 集合（没做成返回空集合，单子由调用方留到下一圈）。
        只点：勾选框、批量禁用、确认禁用 / 取消、查询。"""
        name = site_short(site)
        uniq: List[Row] = []
        seen: set = set()
        for r in ban_rows:
            if r.uid and r.uid not in seen and rules.is_ban_target(r, site, self.kill_cfg(), self.split_cfg(), self.tenx_cfg()) \
                    and not rules.is_disabled(r):
                seen.add(r.uid)
                uniq.append(r)
        uniq = uniq[:50]
        if not uniq:
            return set()
        plan = len(uniq)
        kinds = {r.uid: rules.ban_kind(r, site, self.kill_cfg(), self.split_cfg(), self.tenx_cfg()) for r in uniq}   # uid -> kill / tenx / split
        tag = "+".join(n for k, n in (("kill", "渠道黑名单"), ("tenx", "10倍"), ("split", "分笔4倍")) if k in kinds.values())
        keys = [r.key for r in uniq]
        info: Dict[str, Any] = {"site": site, "time": datetime.now().isoformat(timespec="seconds"),
                                "planned": [{"uid": r.uid, "order_no": r.order_no, "amount": str(r.amount),
                                             "channel": r.channel, "acct_status": r.acct_status, "key": r.key} for r in uniq]}

        def skip(msg: str) -> set:
            info["skip"] = msg
            try:
                self._write_ban_log("killch-ban-skip-", info)
            except Exception:
                pass
            res.notes.append(f"{tag} 批量禁用（计划 {plan} 个号）没做：{msg}，这些单留到下一圈。")
            print(f"  [{name}] {tag} 批量禁用 没做：{msg}", flush=True)
            return set()

        clicked = confirmed = False
        try:
            self.assert_no_dialog(page)
            self.uncheck_all(page)
            for k in keys:
                if not self.check_row(page, k):
                    self.uncheck_all(page)
                    return skip("要禁的单在勾选时已经不在列表里")
            got = self.checked_keys(page)
            info["ticked_keys"] = got
            if sorted(got) != sorted(keys):
                self.uncheck_all(page)
                return skip(f"勾上的单和计划不一致（勾了 {len(got)} 笔，计划 {plan} 笔）")
            self.check_fatal(page)
            self._click_ban_button(page, site, uniq)
            clicked = True
            try:
                page.locator(self.vis(self.sel["dialog_root"])).first.wait_for(state="visible", timeout=5000)
            except Exception:
                self.check_fatal(page)
                self.uncheck_all(page)
                return skip("点了批量禁用但没弹出弹窗")
            dlg_loc = self._dialog(page)
            if dlg_loc.count() != 1:
                self._cancel_ban_dialog(page)
                alarm(f"批量禁用 弹窗数量不对（{dlg_loc.count()} 个可见），已点取消，停下。")
                raise FatalStop("批量禁用 弹窗数量不对")
            dlg = dlg_loc.first
            titles = list(dict.fromkeys(t.strip() for t in dlg.locator(self.sel["dialog_title"]).all_inner_texts() if t.strip()))
            info["titles"] = titles
            if titles != [BAN_BUTTON_TEXT]:
                self._cancel_ban_dialog(page)
                alarm(f"批量禁用 弹窗标题不对：{titles}，已点取消，停下。")
                raise FatalStop(f"批量禁用 弹窗标题不对 {titles}")
            body = " ".join(dlg.locator(self.sel["dialog_body"]).all_inner_texts())
            info["body"] = body
            bad = [w for w in BAN_DIALOG_FORBIDDEN_WORDS if w in body or any(w in t for t in titles)]
            if bad:
                self._cancel_ban_dialog(page)
                alarm(f"批量禁用 弹窗里有「{'、'.join(bad)}」，已点取消，停下。")
                raise FatalStop(f"批量禁用 弹窗里有 {bad}")
            m = re.search(r"用户数量\s*[:：]\s*(\d+)", body)
            shown = int(m.group(1)) if m else None
            if shown != plan:
                self._cancel_ban_dialog(page)
                self.uncheck_all(page)
                return skip(f"弹窗 用户数量 {shown} 和勾选的 {plan} 个号不一样，已点取消")
            uids = self._ban_uid_values(dlg)
            info["dialog_uids"] = uids
            if uids is None or len(set(uids)) != plan or len(uids) != plan or \
                    not all(sum(1 for u in uids if uid_matches_shown(u, r.uid)) == 1 for r in uniq):
                self._cancel_ban_dialog(page)
                self.uncheck_all(page)
                return skip(f"弹窗 UID 框和勾选的号对不上（框里 {len(uids or [])} 个），已点取消")
            if not self._remark_empty(dlg):
                self._cancel_ban_dialog(page)
                self.uncheck_all(page)
                return skip("弹窗 备注框不是空的，已点取消")
            btn = dlg.get_by_role("button", name=BAN_CONFIRM_BUTTON_TEXT, exact=True)
            if btn.count() != 1:
                self._cancel_ban_dialog(page)
                self.uncheck_all(page)
                return skip(f"弹窗里找不到唯一的「{BAN_CONFIRM_BUTTON_TEXT}」按钮，已点取消")
            # 点确认这一下出错/超时：不知道禁没禁 → 这一站本圈不重试（和 批量拒绝 一样）
            self.confirm_in_flight = True
            btn.first.click()              # 不重复提交
            self.confirm_in_flight = False
            confirmed = True
        except FatalStop:
            raise
        except Exception:
            if clicked and not confirmed:
                try:
                    if self._dialog_open(page):
                        self._cancel_ban_dialog(page)
                    self.uncheck_all(page)
                except Exception:
                    pass
            raise
        try:
            page.locator(self.vis(self.sel["dialog_root"])).first.wait_for(state="hidden", timeout=10000)
        except Exception:
            alarm("点了 确认禁用 但弹窗没关，停下（不重复提交）。")
            raise FatalStop("批量禁用 确认后弹窗没关")
        time.sleep(1.0)
        # 禁后核对：重新查询，按 订单号+UID+金额 找回这些单，看账号状态是不是「禁用」
        self.query(page)
        self.check_fatal(page)
        _, now_rows, _ = self.read_page_rows(page)
        now = {r.key: r for r in now_rows}
        ok = {r.uid for r in uniq if r.key in now and rules.is_disabled(now[r.key])}
        info["acct_status_after"] = {k: (now[k].acct_status if k in now else None) for k in keys}
        info["banned_ok"] = sorted(ok)
        try:
            self._write_ban_log("killch-ban-", info)
        except Exception:
            pass
        res.banned += sum(1 for u in ok if kinds.get(u) == "kill")
        res.banned_split += sum(1 for u in ok if kinds.get(u) == "split")
        res.banned_tenx += sum(1 for u in ok if kinds.get(u) == "tenx")
        miss = [r for r in uniq if r.uid not in ok]
        if miss:
            res.notes.append(f"{tag}：点了 确认禁用，但查询后 {len(miss)} 个号账号状态还不是禁用"
                             f"（{'、'.join(fmt_uid(r.uid) for r in miss)}），这些单这圈不驳回，没重复提交。")
        print(f"  [{name}] {tag} 批量禁用 已确认 {plan} 个号，核对已禁用 {len(ok)} 个", flush=True)
        return ok

    def review_site(self, site: str) -> SiteResult:
        res = SiteResult(site)
        self.cur = res                 # 万一中途 FatalStop，已经确认的批量还能算进汇报
        self.last_note = ""
        page, rows, first_page = self.read_site(site)
        # 渠道 14993（仅 r9）第 1 阶段：ban_reject_enabled 永远 False（不读配置，防止误开），这类单只会留
        # 2026-12-09：站点+渠道黑名单 kill_channel_rule（config.json，enabled=true 才生效）排在所有规则前面
        decisions = rules.judge_site(rows, self.cfg.get("hold_group_ignore_zero_deposit", False),
                                     site=site, ban_reject_enabled=False, kill_cfg=self.kill_cfg(), r9_cfg=self.cfg,
                                     split_cfg=self.split_cfg(), tenx_cfg=self.tenx_cfg(), net_cfg=self.net_cfg())
        decisions = [Decision(LEAVE, "R9_CH_14993_PENDING_BAN", "r9 渠道 14993 待禁用（脚本还没校准）")
                     if d.code == "R9_CH_14993_BAN_REJECT" else d for d in decisions]   # 双保险（旧 r9 规则）
        res.table = list(zip(rows, decisions))
        t = rules.tally(rows, decisions)
        if self.last_note:
            res.notes.append(self.last_note + "。")
        if first_page < len(rows) and not self.dry_run:
            res.notes.append(f"超过一页（共读到 {len(rows)} 条），--submit 只处理第 1 页的 {first_page} 条，其余留到下一圈。")
        res.left = t[LEAVE]
        res.over350 = t["over350"]
        if self.dry_run:
            res.approved, res.rejected = t[PASS], t[REJECT]
            return res

        # --submit：只处理第 1 页读到的单；先驳回，再通过（各提交一次）
        page_rows = list(zip(rows[:first_page], decisions[:first_page]))
        # 渠道黑名单 + 10倍 + 分笔4倍（2026-12-12，所有站点）：都走「先批量禁用、再批量拒绝 2.00」
        kill_ban = [r for r, d in page_rows if d.code in rules.BAN_REJECT_CODES and d.action == rules.ACTION_BAN_REJECT]
        # 网红最高优先级（2026-12-12）：同一个 UID 只要有一单是网红（用户类型或备注含「网红」），这个 UID 这圈不禁
        infl_uids = {r.uid for r in rows if rules.is_influencer(r)}
        kill_ban = [r for r in kill_ban if r.uid not in infl_uids and not rules.is_influencer(r)]
        rej = [r for r, d in page_rows if d.verdict == REJECT and d.code not in rules.BAN_REJECT_CODES]
        app = [r for r, d in page_rows if d.verdict == PASS]
        # 不在第 1 页的单这圈不动：不算通过/驳回，也不算留（它们留到下一圈）
        res.left = sum(1 for _, d in page_rows if d.verdict == LEAVE)
        res.over350 = sum(1 for r, d in page_rows if d.verdict == LEAVE and rules.over_350(r))
        # r9 渠道 14993：阶段 A 只做一次 批量禁用 弹窗校准（打开、记录、取消），单子照样留给用户
        ban_rows = [r for r, d in page_rows if d.code == "R9_CH_14993_PENDING_BAN"]
        # 网红最高优先级（2026-12-12）：r9 14993 校准只勾选看弹窗（点了取消），网红的单也不勾
        ban_rows = [r for r in ban_rows if not rules.is_influencer(r)]
        if ban_rows and rules.is_r9_site(site, self.cfg) and not self._ban_calib_done() and self._ban_calib_failures() < 3:
            self.ban_calibrate(page, site, ban_rows, res)
        # 渠道黑名单：先 批量禁用（按 UID 去重），禁后核对成功的号，它的单才进 批量拒绝 2.00；
        # 没禁成的单这圈不驳回（留到下一圈重新 禁用+驳回），免得单子驳掉了号却没禁。
        if kill_ban:
            ok_uids = self.kill_channel_ban(page, site, kill_ban, res)
            failed = [r for r in kill_ban if r.uid not in ok_uids]
            rej = [r for r in kill_ban if r.uid in ok_uids] + rej
            if failed:
                fk = {r.key for r in failed}
                fsplit = {r.key for r in failed if rules.ban_kind(r, site, self.kill_cfg(), self.split_cfg(), self.tenx_cfg()) == "split"}
                ftenx = {r.key for r in failed if rules.ban_kind(r, site, self.kill_cfg(), self.split_cfg(), self.tenx_cfg()) == "tenx"}
                why = "渠道黑名单：这圈 批量禁用 没做成/没核对上，这单先不驳回，下一圈重新 禁用+驳回"
                why_s = "分笔4倍：这圈 批量禁用 没做成/没核对上，这单先不驳回，下一圈重新 禁用+驳回"
                why_t = "10倍：这圈 批量禁用 没做成/没核对上，这单先不驳回，下一圈重新 禁用+驳回"
                res.table = [(r, (Decision(LEAVE, "TENX_BAN_NOT_DONE", why_t) if r.key in ftenx
                                  else Decision(LEAVE, "SPLIT4X_BAN_NOT_DONE", why_s) if r.key in fsplit
                                  else Decision(LEAVE, "KILL_CHANNEL_BAN_NOT_DONE", why)) if r.key in fk else d)
                             for r, d in res.table]
                res.left += len(failed)
        if rej:
            self.submit_batch(page, site, "reject", rej, res)
        if app:
            self.submit_batch(page, site, "approve", app, res)
        return res

    def prepare_retry(self, site: str) -> None:
        """卡住后重试前的收拾：只取消 批量通过/批量拒绝 的确认框，再取消所有勾选。
        别的弹窗一律不碰（进站时 assert_no_dialog 会照旧停下）。刷新（待审核+查询）由 review_site→read_site 照常做。"""
        page = self.get_page(site)
        shown = [t for t in self.visible_texts(page, self.sel["dialog_root"]) if t]
        if shown and all(t.strip().startswith((self.txt["title_approve"], self.txt["title_reject"])) for t in shown):
            self._cancel_dialogs(page)
            page.wait_for_timeout(1500)
        if [t for t in self.visible_texts(page, self.sel["dialog_root"]) if t]:
            return          # 还有别的弹窗：不点勾选框，交给 review_site 里的 assert_no_dialog 照旧处理
        try:
            self.uncheck_all(page)
        except FatalStop:
            raise
        except Exception as e:
            print(f"  [重试] 取消勾选没做成（{type(e).__name__}），继续按正常流程刷新重读", flush=True)

    def review_site_with_retry(self, site: str) -> "SiteResult":
        """review_site 碰到 Playwright 超时/出错：记诊断，刷新后同一圈重试一次（从头重新读表、重新判断）。
        第一次已经确认提交的笔数会加到重试结果里；第一次如果正卡在点「确认」那一下，就不重试（不知道提交没有）。"""
        try:
            return self.review_site(site)
        except (SiteSkip, FatalStop):
            raise
        except Exception as e:
            if not type(e).__module__.startswith("playwright"):
                raise
            if is_closed_error(e):
                # 浏览器/页面被关掉了：不在这里重试（没用），交给主循环的自动恢复（重新打开浏览器后再试这个站）
                if self.confirm_in_flight:
                    self.confirm_in_flight = False
                    self.last_confirm_unknown = True      # 正点「确认」时被关：不知道提没提交，主循环不重试这个站
                print(f"  [重试] {site_short(site)} 浏览器/页面被关掉了，交给自动恢复处理", flush=True)
                raise
            first = self.cur if (self.cur is not None and self.cur.site == site) else SiteResult(site)
            if self.on_stuck:
                self.on_stuck(site, e)
            name = site_short(site)
            if self.confirm_in_flight:
                self.confirm_in_flight = False
                print(f"  [重试] {name} 卡在点「确认」那一下，不知道有没有提交，这圈不重试，跳过", flush=True)
                raise
            print(f"  [重试] {name} 卡住，刷新后重试一次", flush=True)
            try:
                self.prepare_retry(site)
                res = self.review_site(site)
            except (SiteSkip, FatalStop) as e2:
                second = self.cur if (self.cur is not None and self.cur.site == site) else None
                self._merge_first(first, second)
                print(f"  [重试] {name} 重试仍失败，跳过", flush=True)
                if isinstance(e2, FatalStop):
                    raise
                raise RetryFailed(str(e2), second if second is not None else first) from e2
            except Exception as e2:
                if not type(e2).__module__.startswith("playwright"):
                    raise
                self.confirm_in_flight = False
                second = self.cur if (self.cur is not None and self.cur.site == site) else None
                self._merge_first(first, second)
                if self.on_stuck:
                    self.on_stuck(site, e2)
                print(f"  [重试] {name} 重试仍失败，跳过", flush=True)
                raise RetryFailed(f"页面操作出错 {type(e2).__name__}: {str(e2)[:120]}", second if second is not None else first) from e2
            self._merge_first(first, res)
            print(f"  [重试] {name} 重试成功", flush=True)
            return res

    @staticmethod
    def _merge_first(first: "SiteResult", second: Optional["SiteResult"]) -> None:
        """把第一次已经真的确认提交的笔数加到第二次结果里（第一次的 留/超350 不算，以重试时重新读到的为准）。
        直接改 second（也就是 self.cur），这样之后 FatalStop 的部分汇报也带上第一次的数。"""
        if second is None or second is first:
            return
        second.approved += first.approved
        second.rejected += first.rejected
        second.banned += first.banned
        second.banned_split += first.banned_split
        second.banned_tenx += first.banned_tenx
        if first.approved or first.rejected or first.banned or first.banned_split or first.banned_tenx:
            second.notes.insert(0, f"卡住前已提交：通过 {first.approved}，驳回 {first.rejected}"
                                   + (f"，渠道黑名单禁用 {first.banned} 个号" if first.banned else "")
                                   + (f"，10倍禁用 {first.banned_tenx} 个号" if first.banned_tenx else "")
                                   + (f"，分笔4倍禁用 {first.banned_split} 个号" if first.banned_split else "") + "（已算进本站合计）。")
        for n in first.notes:
            if n not in second.notes:
                second.notes.append(n)


def record_stuck(rv: "Reviewer", site: str, e: BaseException, tz: Any) -> None:
    """卡住诊断：截图 + 页面状态，只记录不点任何东西。"""
    try:   # 卡住诊断：截图 + 页面状态，只记录不点任何东西
        _pg = rv.get_page(site)
        _stamp = datetime.now(tz).strftime("%H%M%S")
        _base = os.path.join(HERE, "logs", f"stuck-{_stamp}-{site_short(site)}")
        _pg.screenshot(path=_base + ".png", timeout=8000)
        _info = _pg.evaluate("""() => ({
            url: location.href, online: navigator.onLine, ready: document.readyState,
            loading_masks: [...document.querySelectorAll('.el-loading-mask')].filter(e=>e.offsetParent!==null).length,
            overlays: [...document.querySelectorAll('.el-overlay,.el-message-box,.el-dialog')].filter(e=>e.offsetParent!==null).map(e=>e.innerText.slice(0,120)),
            toasts: [...document.querySelectorAll('.el-message')].map(e=>e.innerText.slice(0,120)),
            query_btn: [...document.querySelectorAll('button')].some(b=>b.innerText.trim()==='查询'),
            login: !!document.querySelector('input[type=password]'),
            rows: document.querySelectorAll('.el-table__body tr').length })""")
        _info["error"] = str(e)[:400]
        with open(_base + ".json", "w", encoding="utf-8") as _f:
            json.dump(_info, _f, ensure_ascii=False, indent=1)
        print(f"  [卡住诊断] 已记录 {_base}.png/.json：查询按钮={_info['query_btn']} 加载遮罩={_info['loading_masks']} 弹层={len(_info['overlays'])} 登录页={_info['login']} 在线={_info['online']}", flush=True)
    except Exception as _e:
        print(f"  [卡住诊断] 没记成：{type(_e).__name__}: {str(_e)[:120]}", flush=True)


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------
def write_log(cfg: Dict[str, Any], day: str, round_no: int, results: Sequence[SiteResult], report: str, dry_run: bool) -> str:
    d = os.path.join(HERE, cfg["log_dir"])
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"round-{day.replace('-', '')}-{round_no:03d}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# 第{round_no}圈 {day} {'（试运行）' if dry_run else '（--submit）'}\n\n")
        for r in results:
            f.write(f"## {r.site}\n")
            if r.skipped:
                f.write(f"跳过：{r.skipped}\n\n")
                continue
            for row, dec in r.table:
                f.write(f"- UID {row.uid} 订单 {row.order_no} 提现 {row.amount} {row.user_type} → **{dec.verdict}** ({dec.code}) {dec.reason}\n")
            for n in r.notes:
                f.write(f"- 备注：{n}\n")
            f.write("\n")
        f.write("## 汇报\n```\n" + report + "\n```\n")
    return path



def window_focus_enabled(cfg: Any) -> bool:
    """是否允许脚本把浏览器窗口拉到最前面（抢键盘鼠标焦点）。
    默认 False：绝不抢焦点。只有 config.json 里明确写 "bring_window_to_front": true 才会置顶。"""
    try:
        v = (cfg or {}).get("bring_window_to_front", False)
    except Exception:
        return False
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return v is True


def show_browser_windows(ctx: Any, cfg: Any = None) -> None:
    """默认什么都不做（不置顶、不改窗口状态、不抢键盘鼠标焦点）。
    只有 config.json 里写了 "bring_window_to_front": true 才把 Chromium 拉到前台并最大化。"""
    if not window_focus_enabled(cfg):
        return
    try:
        pages = list(getattr(ctx, "pages", []) or [])
    except Exception:
        return
    for page in pages:
        try:
            page.bring_to_front()
        except Exception:
            pass
        try:
            cdp = ctx.new_cdp_session(page)
            info = cdp.send("Browser.getWindowForTarget")
            wid = (info or {}).get("windowId")
            if wid is None:
                continue
            cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
            cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "maximized"}})
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 浏览器自动恢复（20261209h）：浏览器/窗口被关掉后自动重新打开，不再一直空转
# 只处理「出错之后怎么办」，不改任何禁用/驳回规则、阈值和点哪些按钮。
# ---------------------------------------------------------------------------
NO_TABLE_TEXTS = ("没有看到提现订单表格",)   # 读不到表格时 SiteSkip 里的字
NO_TABLE_LABEL = "没有看到提现订单表格"
NO_TABLE_STREAK_LIMIT = 5          # 连续这么多个站都看不到表格 → 当作浏览器坏了/掉登录，重开一次
RELAUNCH_ATTEMPTS = 3              # 重新打开浏览器最多试几次
RELAUNCH_RETRY_WAIT_S = 3.0
RESTART_DEFAULT_EVERY_ROUNDS = 5   # 圈间自动重启浏览器：默认每审完 5 圈重启一次（config 里 browser_restart_every_rounds，0=关闭）
RESTART_SETTLE_S = 1.5             # 关掉旧浏览器后等一下，让它的进程和资料夹锁释放干净再重开


def is_closed_error(e: BaseException) -> bool:
    """是不是「页面/浏览器/窗口被关掉了」这类错误。"""
    if type(e).__name__ == "TargetClosedError":
        return True
    msg = str(e)
    return ("has been closed" in msg or "Target closed" in msg
            or "Failed to open a new tab" in msg or "Browser closed" in msg)


def text_says_closed(text: Any) -> bool:
    t = str(text or "")
    return ("TargetClosedError" in t or "has been closed" in t or "Target closed" in t
            or "Failed to open a new tab" in t)


def browser_alive(ctx: Any) -> bool:
    """浏览器（持久窗口）还活着吗。注意：浏览器进程被杀时 page.is_closed() 和 browser.is_connected()
    都可能还是「正常」，但 ctx.pages 会变成空的；所以再用一次很轻的 evaluate 探一下。"""
    if ctx is None:
        return False
    try:
        b = getattr(ctx, "browser", None)
        if b is not None and not b.is_connected():
            return False
    except Exception as e:
        if is_closed_error(e):
            return False
    try:
        pages = list(ctx.pages)
    except Exception:
        return False
    if not pages:
        return False
    for pg in pages:
        try:
            if pg.is_closed():
                continue
            pg.evaluate("1")
            return True
        except Exception as e:
            if is_closed_error(e):
                continue
            return True                      # 别的错误（比如正在跳转），不当成浏览器死了
    return False


def page_alive(page: Any) -> bool:
    if page is None:
        return False
    try:
        if page.is_closed():
            return False
        page.evaluate("1")
        return True
    except Exception as e:
        return not is_closed_error(e)


def remove_stale_profile_locks(udd: str) -> List[str]:
    """只删「已经没有进程在用」的 SingletonLock/Socket/Cookie。有浏览器在用这个资料夹就不删。"""
    removed: List[str] = []
    lock = os.path.join(udd, "SingletonLock")
    if not os.path.lexists(lock):
        return removed
    try:
        target = os.readlink(lock)
    except OSError:
        return removed
    m = re.search(r"-(\d+)$", target)
    host = target[:m.start()] if m else ""
    if m and (not host or host == os.uname().nodename):
        try:
            os.kill(int(m.group(1)), 0)
            return removed                   # 那个进程还在，锁不是旧的
        except ProcessLookupError:
            pass
        except PermissionError:
            return removed
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        path = os.path.join(udd, name)
        try:
            if os.path.lexists(path):
                os.remove(path)
                removed.append(name)
        except OSError:
            pass
    return removed


def restart_every_rounds(cfg: Dict[str, Any]) -> int:
    """config 里 browser_restart_every_rounds：每审完几圈在圈与圈之间重启一次浏览器释放内存。
    没写 = 默认 5；写 0（或负数）= 关闭；写得看不懂 = 按默认 5。"""
    v = cfg.get("browser_restart_every_rounds", RESTART_DEFAULT_EVERY_ROUNDS)
    if v is None or isinstance(v, bool):
        return RESTART_DEFAULT_EVERY_ROUNDS
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return RESTART_DEFAULT_EVERY_ROUNDS
    return max(0, n)


def need_scheduled_restart(rounds_since_restart: int, every_rounds: int, will_continue: bool, stop_now: bool = False) -> bool:
    """这一圈全部审完之后，要不要在下一圈开始前重启浏览器：
    设置了圈数（>0）、已经连续审满这么多圈、而且还要继续下一圈、没收到停止信号，才重启。"""
    return bool(every_rounds and every_rounds > 0 and rounds_since_restart >= every_rounds
                and will_continue and not stop_now)


class BrowserKeeper:
    """记住怎么开浏览器；浏览器被关掉时用同样的设置、同一个资料夹重新打开。"""

    def __init__(self, p: Any, cfg: Dict[str, Any], sites: Sequence[str], bot: Optional[Any] = None,
                 browser_args: Optional[Sequence[str]] = None):
        self.p = p
        self.cfg = cfg
        self.sites = list(sites)
        self.bot = bot
        self.browser_args = list(browser_args) if browser_args else ["--start-maximized"]
        self.relaunches = 0
        self.restarts = 0                # 圈间定时重启过几次

    def launch(self) -> Any:
        kwargs: Dict[str, Any] = dict(headless=False, no_viewport=True, args=list(self.browser_args))
        if self.cfg.get("browser_channel"):
            kwargs["channel"] = self.cfg["browser_channel"]
        udd = os.path.join(HERE, self.cfg["user_data_dir"])
        print("缩放：" + set_profile_browser_zoom(udd, float(self.cfg.get("browser_zoom_percent", 100) or 100),
                                              [site_host(self.cfg, x) for x in self.sites]), flush=True)
        return self.p.chromium.launch_persistent_context(udd, **kwargs)

    def _drop_dead_site_page(self, site: str) -> None:
        """浏览器还活着，只是这个站的标签页被关了：丢掉这个站记下的标签页，下次给它开一个新标签页。"""
        bot = self.bot
        if bot is None:
            return
        bot.pages.pop(site, None)
        bot.visited.discard(site)

    def relaunch(self, site: Optional[str] = None, allow_drop_tab: bool = True, quiet_alive: bool = False) -> bool:
        """浏览器死了就整个重开；浏览器还活着只是这个站的标签页没了，就只换这个站的标签页。返回是否处理了。
        quiet_alive=True：浏览器还活着时什么都不动、不打印（连续看不到表格的保险用）。"""
        bot = self.bot
        old = bot.ctx if bot is not None else None
        if browser_alive(old):
            if quiet_alive:
                return False
            if site is not None and allow_drop_tab:
                self._drop_dead_site_page(site)
                print("  这个站的标签页被关掉了（浏览器还在），已给它开新标签页重试", flush=True)
                return True
            return False
        udd = os.path.join(HERE, self.cfg["user_data_dir"])
        try:
            if old is not None:
                old.close()
        except Exception:
            pass
        last_err: Optional[BaseException] = None
        for attempt in range(RELAUNCH_ATTEMPTS):
            try:
                ctx = self.launch()
            except Exception as e:
                last_err = e
                removed = remove_stale_profile_locks(udd)
                if removed:
                    print(f"  清掉了没人用的旧锁：{'、'.join(removed)}", flush=True)
                if attempt + 1 < RELAUNCH_ATTEMPTS:
                    time.sleep(RELAUNCH_RETRY_WAIT_S)
                continue
            show_browser_windows(ctx, self.cfg)
            if bot is not None:
                bot.ctx = ctx
                bot.pages.clear()
                bot.visited.clear()
            self.relaunches += 1
            print("浏览器被关掉了，已自动重新打开", flush=True)
            return True
        print(f"浏览器被关掉了，但自动重新打开失败（试了 {RELAUNCH_ATTEMPTS} 次）："
              f"{type(last_err).__name__}: {str(last_err)[:120]}。下一圈再试。", flush=True)
        return False


    def scheduled_restart(self, round_no: int) -> bool:
        """圈间定时重启：一整圈全部审完、下一圈还没开始时，关掉旧浏览器再用同一个 browser-profile 重新打开。
        登录保存在 browser-profile 里，不会掉；旧浏览器的内存整个释放。
        关旧浏览器出错只记一句、继续；重开失败不退出，浏览器标记成已关，下一圈开头会走「浏览器被关掉」的自动重开。"""
        bot = self.bot
        old = bot.ctx if bot is not None else None
        udd = os.path.join(HERE, self.cfg["user_data_dir"])
        print(f"已完成第 {round_no} 圈，按设置自动重启浏览器释放内存...", flush=True)
        if bot is not None:
            bot.pages.clear()
            bot.visited.clear()
        try:
            if old is not None:
                old.close()
        except Exception as e:
            print(f"  关闭旧浏览器时出错（已忽略，继续重开）：{type(e).__name__}: {str(e)[:100]}", flush=True)
        time.sleep(RESTART_SETTLE_S)
        last_err: Optional[BaseException] = None
        for attempt in range(RELAUNCH_ATTEMPTS):
            try:
                ctx = self.launch()
            except Exception as e:
                last_err = e
                removed = remove_stale_profile_locks(udd)
                if removed:
                    print(f"  清掉了没人用的旧锁：{'、'.join(removed)}", flush=True)
                if attempt + 1 < RELAUNCH_ATTEMPTS:
                    time.sleep(RELAUNCH_RETRY_WAIT_S)
                continue
            show_browser_windows(ctx, self.cfg)
            if bot is not None:
                bot.ctx = ctx
                bot.pages.clear()
                bot.visited.clear()
            self.restarts += 1
            print("浏览器重启完成，继续下一圈。", flush=True)
            return True
        print(f"浏览器重启失败（试了 {RELAUNCH_ATTEMPTS} 次）：{type(last_err).__name__}: {str(last_err)[:120]}。"
              f"下一圈开头会按「浏览器被关掉」再自动重开。", flush=True)
        return False


class NoTableWatch:
    """连续多个站都「没有看到提现订单表格」的保险：到 5 个就重开一次浏览器；重开后还是看不到就提示可能掉登录。"""

    def __init__(self, limit: int = NO_TABLE_STREAK_LIMIT):
        self.limit = limit
        self.streak = 0
        self.relaunched = False          # 这一段连续看不到表格里，已经重开过一次

    def site_ok(self) -> None:
        self.streak = 0
        self.relaunched = False

    def no_table(self) -> str:
        """返回 'relaunch'（该重开）、'warn'（重开后仍看不到，提示一次）、''（什么都不做）。"""
        self.streak += 1
        if self.streak < self.limit:
            return ""
        self.streak = 0
        if not self.relaunched:
            self.relaunched = True
            return "relaunch"
        return "warn"


def run_one_site(rv: "Reviewer", site: str) -> Tuple[SiteResult, Optional[str], str]:
    """跑一个站，把原来循环里的出错处理原样搬过来。
    返回 (结果, 要整个停下的原因或 None, 种类)：种类 ok / no_table / closed / skip / fatal。"""
    rv.cur = None
    rv.last_confirm_unknown = False
    closed = False
    kind = "skip"
    try:
        res = rv.review_site_with_retry(site)
        print(decision_table(site, res.table))
        kind = "ok"
    except SiteSkip as e:
        res = SiteResult(site, skipped=str(e))
        print(f"  跳过：{e}")
    except RetryFailed as e:
        part = rv.cur if (rv.cur is not None and rv.cur.site == site) else e.partial
        if part.approved or part.rejected:
            # 卡住前已经提交过的笔数要进汇报：不当成整站跳过，用备注说明
            res = part
            res.skipped = None
            res.notes.append(f"卡住后重试仍失败，这一站剩下的这圈没审完：{e}。")
            print(f"  跳过剩下的：{e}")
        else:
            res = SiteResult(site, skipped=str(e))
            print(f"  跳过：{e}")
    except ConfirmPopupStuck as e:
        part = e.partial if e.partial is not None else SiteResult(site)
        res = part
        res.skipped = None
        if not any("确认后弹窗没关" in n for n in res.notes):
            res.notes.append("确认后弹窗没关，已跳过，下一圈再审。")
        print(f"  跳过剩下的：{e}")
        kind = "ok"
    except FatalStop as e:
        part = rv.cur if (rv.cur is not None and rv.cur.site == site) else SiteResult(site)
        part.notes.append(f"出错后整个脚本停下：{e}。")
        if not part.table:
            part.skipped = f"出错停下：{e}"
        return part, str(e), "fatal"
    except Exception as e:     # playwright 超时、元素找不到等（卡在点确认那一下，不重试，直接到这里）
        if type(e).__module__.startswith("playwright"):
            part = rv.cur if (rv.cur is not None and rv.cur.site == site) else None
            msg = f"页面操作出错 {type(e).__name__}: {str(e)[:120]}。网址 {site_url(rv.cfg, site)}"
            if part is not None and (part.approved or part.rejected):
                res = part
                res.notes.append(f"这圈没审完：{msg}")
            else:
                res = SiteResult(site, skipped=msg)
            print(f"  跳过：{msg}")
            closed = is_closed_error(e)
        else:
            raise
    cur = rv.cur
    rec = cur if (cur is not None and cur.site == site) else res
    acted = bool(rec.approved or rec.rejected or rec.banned or res.approved or res.rejected or res.banned
                 or getattr(rv, "last_confirm_unknown", False))      # 这个站这圈已经提交过 / 可能正在提交
    texts = [res.skipped or ""] + [str(n) for n in (getattr(res, "notes", None) or [])]
    if kind != "ok" and any(t in x for x in texts for t in NO_TABLE_TEXTS):
        kind = "no_table"
    if not closed:
        closed = any(text_says_closed(t) for t in texts)
    if not closed and kind != "ok" and not acted:
        # 被关掉的错误可能在里面被吞掉、变成别的跳过原因：直接看看浏览器/这个站的标签页还在不在。
        if not browser_alive(rv.ctx):
            closed = True
        else:
            pg = rv.pages.get(site)
            if pg is not None and not page_alive(pg):
                closed = True
    if closed:
        kind = "skip" if acted else "closed"     # 已经提交过的站不重试，下一圈再来
    return res, None, kind


def run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    dry_run = not args.submit
    sites = cfg["sites"]
    if args.sites:
        sites = [s for s in args.sites.split(",") if s in cfg["sites"]]
        if not sites:
            print("--sites 里没有一个在 config 的 sites 里")
            return 1
    if not sites:
        print("config.json 里 sites 是空的，没有要审的站。先加站再开（见 README-box.md）。")
        return 1
    tz = make_tz(cfg["timezone"])
    state_path = os.path.join(HERE, cfg["state_file"])

    if args.submit:
        print("!!! --submit：脚本会真的勾选并点 批量通过 / 批量拒绝。")
        env_yes = os.environ.get("APEX_SUBMIT_CONFIRM", "").strip()
        if env_yes == "YES":
            print("已由启动脚本确认（APEX_SUBMIT_CONFIRM=YES），开始提交。")
        else:
            try:
                ok = input("确认请输入 YES 回车：").strip() == "YES"
            except EOFError:
                ok = False
            if not ok:
                print("没有确认，退出。")
                return 1
    else:
        print("【试运行 DRY_RUN】只读表、只打印，不点任何勾选框和按钮。")

    from playwright.sync_api import sync_playwright   # 用到时才 import

    with sync_playwright() as p:
        keeper = BrowserKeeper(p, cfg, cfg["sites"], browser_args=["--start-maximized", "--window-position=0,0"])
        ctx = keeper.launch()
        show_browser_windows(ctx, cfg)
        rv = Reviewer(cfg, ctx, dry_run)
        keeper.bot = rv
        watch = NoTableWatch()

        if args.probe:
            site = args.probe
            if site not in cfg["sites"]:
                print("--probe 的站不在 config 的 sites 里")
                return 1
            try:
                page, rows, _ = rv.read_site(site)
                raw = rv.extract(page)
                print("页面缩放自查：", page.evaluate(
                    "() => ({dpr: window.devicePixelRatio, innerWidth: window.innerWidth, outerWidth: window.outerWidth,"
                    " docZoom: document.documentElement.style.zoom,"
                    " opCol: (() => { const th = [...document.querySelectorAll('.el-table__header th')].find(t => (t.innerText||'').trim() === '操作');"
                    " if (!th) return null; const r = th.getBoundingClientRect(); return {left: r.left, right: r.right}; })()})"))
                try:
                    page.screenshot(path=os.path.join(HERE, "logs", "probe-shot.png"))
                except Exception as e:
                    print("截图失败", e)
                print("表头：", raw["headers"])
                print("列映射：", build_column_map(raw["headers"], cfg["columns"]))
                for r in rows[:3]:
                    print(r)
            except (SiteSkip, FatalStop) as e:
                print("失败：", e)
            ask("按回车退出（会关闭浏览器）：")
            return 0

        overdue_min = LO.overdue_minutes(cfg)
        tracker = LO.LeftTracker(os.path.join(HERE, LO.SEEN_FILE_NAME), overdue_min, tz=tz)
        rounds_done = 0
        restart_every = restart_every_rounds(cfg)
        rounds_since_restart = 0
        seen_relaunches = 0
        try:
            while True:
                now = datetime.now(tz)
                today = now.strftime("%Y-%m-%d")
                state = load_state(state_path)
                round_no = args.set_round if (args.set_round and rounds_done == 0) else next_round_number(state, today)
                save_state(state_path, {"date": today, "round": round_no})
                print(f"\n===== 第{round_no}圈开始 {now:%H:%M:%S}（埃里温时间）=====")

                results: List[SiteResult] = []
                fatal: Optional[str] = None
                rv.on_stuck = lambda _site, _e: record_stuck(rv, _site, _e, tz)
                for site in sites:
                    print(f"-- {site_short(site)} ...", flush=True)
                    res, fatal, kind = run_one_site(rv, site)
                    if fatal is None and kind == "closed":
                        # 浏览器/标签页被关掉了：重新打开后，这个站再试一次
                        if keeper.relaunch(site):
                            print(f"-- {site_short(site)} 重新打开后再试一次 ...", flush=True)
                            res, fatal, kind = run_one_site(rv, site)
                    if fatal is None:
                        if kind == "no_table":
                            act = watch.no_table()
                            if act == "relaunch":
                                print(f"  连续 {watch.limit} 个站都「{NO_TABLE_LABEL}」，当作浏览器坏了或掉登录，重新打开一次浏览器", flush=True)
                                if keeper.relaunch(site, quiet_alive=True) and browser_alive(rv.ctx):
                                    print(f"-- {site_short(site)} 重新打开后再试一次 ...", flush=True)
                                    res, fatal, kind = run_one_site(rv, site)
                                    if fatal is None and kind == "ok":
                                        watch.site_ok()
                                    elif fatal is None:
                                        print("浏览器恢复后仍看不到表格，可能掉登录", flush=True)
                                else:
                                    print("浏览器恢复后仍看不到表格，可能掉登录", flush=True)
                            elif act == "warn":
                                print("浏览器恢复后仍看不到表格，可能掉登录", flush=True)
                        elif kind == "ok":
                            watch.site_ok()
                    res.left_info = track_left(tracker, res, fatal is not None)
                    results.append(res)
                    if fatal is not None:
                        break

                end = datetime.now(tz)
                rounds_done += 1
                stop_now = os.path.exists(os.path.join(HERE, "stop.txt"))
                will_continue = (
                    not fatal
                    and not args.once
                    and not (args.max_rounds and rounds_done >= args.max_rounds)
                    and not stop_now
                )
                report = format_report(round_no, now, end, results, next_started=will_continue)
                if dry_run:
                    print("\n【试运行：下面是「计划数」，没有点任何按钮】")
                print("\n" + report)
                od_block = format_overdue_block(results, overdue_min)
                print("日志：", write_log(cfg, today, round_no, results, report + ("\n\n" + od_block if od_block else ""), dry_run))
                left_list = format_left_list(results)
                if od_block:
                    left_list = left_list.rstrip() + "\n\n" + od_block
                print(left_list)
                tracker.prune_unknown_sites(cfg["sites"])
                txt_path = resolve_report_txt_path(cfg)
                print("桌面报告：", append_report_txt(txt_path, report, left_list, round_no))
                if fatal:
                    alarm(f"已停止：{fatal}。浏览器保持打开，请手动检查。")
                    ask("检查好后按回车退出（会关闭浏览器）：")
                    return 2
                if not will_continue:
                    ask("按回车退出（会关闭浏览器）：")
                    return 0
                if keeper.relaunches != seen_relaunches:     # 这一圈里浏览器因为被关已经重开过：内存已清，重新数
                    seen_relaunches = keeper.relaunches
                    rounds_since_restart = 0
                else:
                    rounds_since_restart += 1
                if need_scheduled_restart(rounds_since_restart, restart_every, will_continue,
                                          os.path.exists(os.path.join(HERE, "stop.txt"))):
                    if keeper.scheduled_restart(round_no):
                        rounds_since_restart = 0
                    else:
                        rounds_since_restart = restart_every - 1     # 没重开成功：下一圈结束再试
                    seen_relaunches = keeper.relaunches
                time.sleep(max(0, cfg["round_delay_s"]))
        except KeyboardInterrupt:
            print("\n手动停止。")
            return 0


def set_profile_browser_zoom(user_data_dir: str, percent: float, hosts: Sequence[str] = ()) -> str:
    """
    浏览器自带的缩放（和 Chrome 右上角缩放气泡、Ctrl+减号 一样）：
    直接写进浏览器配置目录的 Preferences（partition.default_zoom_level，另外把各站的单独缩放也设成同样的值）。
    必须在浏览器没开着的时候写（Chrome 退出时会覆盖这个文件）。percent=100 或 0 表示不动。
    返回一句说明。
    """
    import math
    if not percent or abs(percent - 100) < 0.01:
        return "不缩放（100%）"
    level = math.log(percent / 100.0) / math.log(1.2)       # Chrome 的缩放级别：75% = -1.578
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
    return f"浏览器缩放设为 {percent:g}%（级别 {level:.4f}）"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="APEX 提现订单 待审核 半自动审单（默认试运行）")
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"), help="配置文件，默认 config.json")
    ap.add_argument("--submit", action="store_true", help="真的勾选并提交（默认只试运行）")
    ap.add_argument("--once", action="store_true", help="只审一圈就退出")
    ap.add_argument("--max-rounds", type=int, default=0, help="最多审几圈")
    ap.add_argument("--sites", default="", help="只审这几个站（逗号分隔，必须在 config 的 sites 里）")
    ap.add_argument("--probe", default="", help="只读一个站的表头和前 3 行，用来调选择器")
    ap.add_argument("--set-round", type=int, default=0, help="把这次开始的圈数设成 N")
    ap.add_argument("--check-config", action="store_true", help="只检查配置，不开浏览器")
    args = ap.parse_args(argv)
    try:
        return _main(args)
    except ConfigMissing as e:
        print(str(e))
        print("脚本已停止，没有做任何操作。")
        return 2


def _main(args: argparse.Namespace) -> int:
    if not os.path.exists(args.config):
        print(f"找不到 {args.config}。请先把 config.example.json 复制成 config.json。")
        return 1
    if args.check_config:
        cfg = load_config(args.config)
        require_base_domain(cfg)
        km = rules.kill_channel_map(cfg.get("kill_channel_rule"))
        print("渠道黑名单（kill_channel_rule）：" + ("开 " + "；".join(f"{k}→{'/'.join(v)}" for k, v in km.items()) if km else "关"))
        ss = rules.split_rule_setting(cfg.get("split_withdraw_ban_rule"))
        print("分笔提款4倍禁用驳回（split_withdraw_ban_rule）：" + (f"开 总充值 {ss[0]}–{ss[1]}，总提现+本次提现+余额 >= {ss[2]}x总充值（所有站点）" if ss else "关"))
        tx = rules.tenx_rule_setting(cfg.get("ten_x_ban_rule"))
        print("10倍禁用驳回（ten_x_ban_rule）：" + (f"开 本次提现+提现后余额+总提现 >= {tx}x总充值（所有站点）" if tx else "关"))
        nl = rules.net_loss_setting(cfg.get("net_loss_approve_rule"))
        print("净亏直接通过（net_loss_approve_rule）：" + (f"开 {nl[0]} < 本次提现 <= {nl[1]}，且 本次提现+提现后余额+总提现 <= {nl[2]}x总充值（所有站点）" if nl else "关"))
        print("配置 OK。要审的站（按顺序）：")
        for s in cfg["sites"]:
            print("  ", site_url(cfg, s))
        return 0
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
