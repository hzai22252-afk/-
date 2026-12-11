# -*- coding: utf-8 -*-
"""
left_overdue.py —— 「留给你」的单：首次发现时间记录 + 超时未处理红标提醒（20261211d）。

只做本地小文件读写和字符串拼接：0 个网络请求、0 秒等待、不点任何按钮、不碰任何页面。
记录放在脚本目录下的 left_seen.json（不进 git、不进升级包）；文件坏了/写不了就当没有，绝不影响审单。

规则：
  * 每个留单第一次被脚本看到的时间（epoch 秒）记下来，之后每圈都沿用这个时间。
  * 只有某个站这一圈「完整正常审完」（clean=True）时，才把这个站里已经不在留单列表里的旧记录清掉；
    这一圈跳过/出错/卡住的站，旧记录原样保留，计时不会清零。
  * 超过 left_overdue_minutes（默认 10 分钟，<=0 关闭）还留着的单 = 超时。关闭时不读不写文件，也不加任何标记。
  * 黑窗口里超时行用 红底白字 高亮（只在输出是真正的控制台窗口时）；日志文件/报告 txt 永远是纯文本，不写 ANSI 转义符。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

DEFAULT_OVERDUE_MINUTES = 10.0
SEEN_FILE_NAME = "left_seen.json"
STALE_UNKNOWN_SITE_DAYS = 7          # 不在当前站点名单里的旧站，记录超过这么多天才清

ANSI_OVERDUE = "\x1b[1;41;97m"       # 红底白字（亮）
ANSI_RESET = "\x1b[0m"
_RE_ANSI = re.compile(r"\x1b\[[0-9;]*m")
OVERDUE_MARKERS = ("【超时", "[超时 ", "🔴 超时未处理")


def overdue_minutes(cfg: Any) -> float:
    """读配置 left_overdue_minutes：缺省 10；<=0 关闭（返回 0）；不是数字就用默认 10。"""
    try:
        v = (cfg or {}).get("left_overdue_minutes", DEFAULT_OVERDUE_MINUTES)
    except Exception:
        return DEFAULT_OVERDUE_MINUTES
    if v is None or isinstance(v, bool):
        return DEFAULT_OVERDUE_MINUTES
    try:
        m = float(v)
    except (TypeError, ValueError):
        return DEFAULT_OVERDUE_MINUTES
    if m != m or m in (float("inf"), float("-inf")):      # NaN / 无穷
        return DEFAULT_OVERDUE_MINUTES
    return m if m > 0 else 0.0


def fmt_minutes(m: float) -> str:
    return f"{int(m)}"


def fmt_hm(ts: float, tz: Optional[timezone] = None) -> str:
    try:
        return datetime.fromtimestamp(ts, tz).strftime("%H:%M")
    except Exception:
        return "--:--"


class LeftInfo:
    """一笔留单的计时信息。"""
    __slots__ = ("site", "key", "uid", "order_no", "amount", "reason", "first_seen", "waited_min", "overdue", "tz")

    def __init__(self, site: str, key: str, uid: str, order_no: str, amount: str, reason: str,
                 first_seen: float, waited_min: float, overdue: bool, tz: Optional[timezone] = None):
        self.site = site
        self.key = key
        self.uid = uid
        self.order_no = order_no
        self.amount = amount
        self.reason = reason
        self.first_seen = first_seen
        self.waited_min = waited_min
        self.overdue = overdue
        self.tz = tz

    @property
    def first_seen_hm(self) -> str:
        return fmt_hm(self.first_seen, self.tz)

    def tag(self) -> str:
        """加在「留给你的：」那一行后面的标记；没超时返回空串。"""
        return f"[超时 {fmt_minutes(self.waited_min)} 分钟]" if self.overdue else ""

    def line(self) -> str:
        """圈末汇总区块里的一行（纯文本）。"""
        parts = [f"【超时 {fmt_minutes(self.waited_min)} 分钟】[{self.site}] UID {self.uid}"]
        if self.order_no:
            parts.append(f"订单 {self.order_no}")
        parts.append(f"金额 {self.amount}")
        parts.append(f"首次发现 {self.first_seen_hm}")
        if self.reason:
            parts.append(f"原因：{self.reason}")
        return "  ".join(parts)


def overdue_block(infos: Iterable[LeftInfo], minutes: float) -> str:
    """圈末的醒目区块（纯文本，不含 ANSI）。没有超时单、或功能关闭 → 空串。"""
    if minutes <= 0:
        return ""
    od = [i for i in infos if i.overdue]
    if not od:
        return ""
    od.sort(key=lambda i: i.first_seen)
    head = f"🔴 超时未处理（≥{minutes:g}分钟，共 {len(od)} 单）："
    return "\n".join([head] + [f"  {i.line()}" for i in od])


class LeftTracker:
    """left_seen.json 的读写。键 = 站点|订单键。所有 IO 出错都静默（当没记录）。"""

    def __init__(self, path: str, minutes: float, now_fn: Callable[[], float] = time.time,
                 tz: Optional[timezone] = None):
        self.path = path
        self.minutes = minutes
        self.now_fn = now_fn
        self.tz = tz
        self._data: Optional[Dict[str, Dict[str, Any]]] = None
        self._dirty = False

    @property
    def enabled(self) -> bool:
        return self.minutes > 0

    # ---- 文件 ----
    def _load(self) -> Dict[str, Dict[str, Any]]:
        if self._data is None:
            data: Dict[str, Dict[str, Any]] = {}
            try:
                with open(self.path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if isinstance(v, dict) and isinstance(v.get("t"), (int, float)) and not isinstance(v.get("t"), bool):
                            data[str(k)] = v
            except Exception:
                data = {}
            self._data = data
        return self._data

    def save(self) -> None:
        if not self._dirty or self._data is None:
            return
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False)
            os.replace(tmp, self.path)
            self._dirty = False
        except Exception:
            pass

    @staticmethod
    def make_key(site: str, order_key: str) -> str:
        return f"{site}|{order_key}"

    # ---- 主入口 ----
    def observe_site(self, site: str, items: Sequence[Dict[str, Any]], clean: bool,
                     label: Optional[str] = None) -> Dict[str, LeftInfo]:
        """items：本圈这个站的留单，每个 dict 至少有 key（订单键）、uid、amount（字符串）、reason，可选 order_no。
        返回 {订单键: LeftInfo}。label = 报告里显示的站名（缺省用 site）。clean=False（这个站这一圈没完整审完）时一条旧记录都不删。
        功能关闭时：不读不写文件，返回空字典。"""
        if not self.enabled:
            return {}
        try:
            return self._observe(site, items, clean, label or site)
        except Exception:
            return {}

    def _observe(self, site: str, items: Sequence[Dict[str, Any]], clean: bool, label: str) -> Dict[str, LeftInfo]:
        data = self._load()
        now = float(self.now_fn())
        out: Dict[str, LeftInfo] = {}
        present = set()
        for it in items:
            ok = str(it.get("key", ""))
            if not ok:
                continue
            fk = self.make_key(site, ok)
            present.add(fk)
            ent = data.get(fk)
            if ent is None:
                ent = {"t": now, "uid": str(it.get("uid", ""))}
                data[fk] = ent
                self._dirty = True
            first = float(ent["t"])
            waited = max(0.0, (now - first) / 60.0)
            out[ok] = LeftInfo(label, ok, str(it.get("uid", "")), str(it.get("order_no", "") or ""),
                               str(it.get("amount", "")), str(it.get("reason", "") or ""),
                               first, waited, waited >= self.minutes, self.tz)
        if clean:
            prefix = site + "|"
            for fk in [k for k in data if k.startswith(prefix) and k not in present]:
                del data[fk]
                self._dirty = True
        self.save()
        return out

    def prune_unknown_sites(self, known_sites: Iterable[str]) -> None:
        """名单里已经没有的站：记录超过 7 天才清（避免文件无限长，又不误清暂时没跑的站）。"""
        if not self.enabled:
            return
        try:
            data = self._load()
            known = {str(s) + "|" for s in known_sites}
            limit = float(self.now_fn()) - STALE_UNKNOWN_SITE_DAYS * 86400
            for fk in list(data):
                if not any(fk.startswith(p) for p in known) and float(data[fk]["t"]) < limit:
                    del data[fk]
                    self._dirty = True
            self.save()
        except Exception:
            pass


# ---- 黑窗口红标 ----
def line_is_overdue(line: str) -> bool:
    return any(m in line for m in OVERDUE_MARKERS)


def enable_windows_vt() -> bool:
    """Windows 控制台打开 ANSI（ENABLE_VIRTUAL_TERMINAL_PROCESSING）。失败返回 False，不报错。"""
    try:
        import ctypes
        k32 = ctypes.windll.kernel32            # 只有 Windows 有 windll；别的系统走 except
        handle = k32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(handle, ctypes.byref(mode)):
            if k32.SetConsoleMode(handle, mode.value | 0x0004):
                return True
        return False
    except Exception:
        return False


_COLOR_STATE: Dict[str, Optional[bool]] = {"on": None}


def console_color_enabled(stream: Any = None) -> bool:
    """stdout 是真正的控制台才上色（输出重定向到日志文件/管道时不上色）；结果缓存；任何异常都当不上色。"""
    if _COLOR_STATE["on"] is None:
        on = False
        try:
            s = sys.stdout if stream is None else stream
            if hasattr(s, "isatty") and s.isatty():
                on = enable_windows_vt() if os.name == "nt" else True
        except Exception:
            on = False
        _COLOR_STATE["on"] = on
    return bool(_COLOR_STATE["on"])


def colorize_overdue(text: str, enabled: Optional[bool] = None) -> str:
    """给含超时标记的行加红底白字。关闭/没有标记时原样返回（逐字相同）。"""
    if enabled is None:
        enabled = console_color_enabled()
    if not enabled or not text or not any(m in text for m in OVERDUE_MARKERS):
        return text
    out = []
    for ln in text.split("\n"):
        if line_is_overdue(ln) and "\x1b" not in ln:
            ln = ANSI_OVERDUE + ln + ANSI_RESET
        out.append(ln)
    return "\n".join(out)


def strip_ansi(text: str) -> str:
    return _RE_ANSI.sub("", text)
