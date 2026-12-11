# -*- coding: utf-8 -*-
"""
ban_rules.py —— 脚本二（7x「会员管理 → IP和设备」页 同号禁用）的判断规则（纯函数，不碰浏览器）。2026-12-08 定稿。

  * 时间/日期一律以平台显示时间为准（巴西站，UTC-3，见 config.json 的 platform_utc_offset_hours）：注册时间筛「平台当天」。
  * 四个标签：同注册IP / 同设备 / 同手机号 / 同CPF。某一项的数量 >= 3（正好 3 也查）就点开「查看用户」看这一组。
  * 组里充值金额是空的或「暂无数据」：只记录，不禁。
  * 差值按全组所有账号算（已经禁用的也算进去）。
  * 全部一致，或 最高 - 最低 <= 50（正好 50 也禁）：把组里「启用」的账号整组全禁（已禁用的跳过）。
  * 保护：单个账号充值 >= 500（含 500）不禁，只列进报表；组里其它不够 500 的照常禁。
    protect_mode 可以改成 "group"（组里只要有一个 >= 500，整组都不禁）；阈值和「含不含 500」都在 config 里可调。
  * 差值 > 50：只记录。差值在 50~120 之间的叫「区间组」，要在播报里写出来给用户看（红字）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

COUNT_THRESHOLD = Decimal(3)      # 数量 >= 3 就开组（正好 3 也查）
DIFF_LIMIT = Decimal(50)          # 最高-最低 <= 50 禁（正好 50 也禁）
PROTECT_MIN = Decimal(500)        # 单个账号充值 >= 500 保护（含 500）
PROTECT_INCLUSIVE = True
PROTECT_MODE = "account"          # "account"=单个账号保护；"group"=组里有一个够线整组保护
RANGE_REPORT_MAX = Decimal(120)   # 差值在 (DIFF_LIMIT, RANGE_REPORT_MAX] 的叫区间组，要播报
PLATFORM_UTC_OFFSET_HOURS = 0     # 平台走 UTC+0
DISABLED_WORD = "禁用"
EMPTY_WORDS = ("暂无数据",)

# 三个标签（逻辑名 -> 页面上标签文字）。2026-12-09c：删掉「同CPF」标签，不再扫 CPF
TABS: Tuple[Tuple[str, str], ...] = (("reg_ip", "同注册IP"), ("device", "同设备"), ("phone", "同手机号"))

# 组的结论
BAN = "ban"                    # 有启用的号要禁
ALL_DISABLED = "all_disabled"  # 差值够小，但组里已经全是禁用 / 没有可禁的
PROTECTED = "protected"        # 差值够小，但要禁的都被 >=500 保护了
EMPTY = "empty"                # 有充值金额空/暂无数据 -> 只记录
RANGE = "range"                # 差值 > 50 且 <= 区间上限 -> 只记录，但要播报（红字）
TOO_FAR = "too_far"            # 差值 > 区间上限 -> 只记录
UNREADABLE = "unreadable"      # 列表读不全/读不懂 -> 不动，记异常
ZERO_TOO_FEW = "zero_too_few"  # 剔除 0 充值账号后，充过值的不足 3 个 -> 不禁

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_number(text: Any) -> Optional[Decimal]:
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


def parse_deposit(raw: Any, empty_words: Sequence[str] = EMPTY_WORDS) -> Optional[Decimal]:
    s = str(raw or "").strip()
    if not s or any(w in s for w in empty_words):
        return None
    return parse_number(s)


def is_disabled(status: Any) -> bool:
    return DISABLED_WORD in str(status or "")


INFLUENCER_WORD = "网红"


def is_influencer(a: Any) -> bool:
    """用户类型 或 备注 含「网红」：受保护账号，一律不禁（2026-12-12 用户确认，最高优先级）。"""
    return (INFLUENCER_WORD in (getattr(a, "user_type", "") or "")
            or INFLUENCER_WORD in (getattr(a, "remark", "") or ""))


def split_influencer(to_ban: Sequence[str], accounts: Sequence[Account]) -> Tuple[List[str], List[str]]:
    """从要禁的 UID 里剔除网红账号 -> (真正要禁的 UID, 因网红跳过的 UID)。"""
    infl = {a.uid for a in accounts if a.uid and is_influencer(a)}
    return [u for u in to_ban if u not in infl], [u for u in to_ban if u in infl]


def fmt_dec(d: Optional[Decimal]) -> str:
    if d is None:
        return "空"
    return format(d.normalize(), "f")


def platform_today(now_utc: datetime, offset_hours: float = PLATFORM_UTC_OFFSET_HOURS) -> str:
    """平台当天日期（YYYY-MM-DD）。now_utc 必须带时区；平台走 UTC+0，offset_hours 默认 0。"""
    if now_utc.tzinfo is None:
        raise ValueError("now_utc 需要带时区")
    return now_utc.astimezone(timezone(timedelta(hours=offset_hours))).strftime("%Y-%m-%d")


@dataclass
class Account:
    uid: str
    deposit_raw: str = ""
    status_raw: str = ""
    user_type: str = ""     # 用户类型（列表有这一列才有；没有 = ""）
    remark: str = ""        # 备注（列表有这一列才有；没有 = ""）

    @property
    def deposit(self) -> Optional[Decimal]:
        return parse_deposit(self.deposit_raw)

    @property
    def disabled(self) -> bool:
        return is_disabled(self.status_raw)


@dataclass
class GroupDecision:
    action: str
    amounts: List[Optional[Decimal]] = field(default_factory=list)
    diff: Optional[Decimal] = None
    to_ban: List[str] = field(default_factory=list)          # 要禁的 UID（启用的、没被保护的）
    protected: List[Tuple[str, Decimal]] = field(default_factory=list)   # 被 >=500 保护没禁的 (UID, 金额)
    already_disabled: int = 0
    enabled: int = 0
    reason: str = ""
    zero_excluded: List[str] = field(default_factory=list)   # 充值 = 0、当不存在剔除的 UID
    nonzero_count: int = -1                                   # 剔除 0 充值后剩下的账号数（-1=没遇到 0 充值）


def is_protected_amount(a: Optional[Decimal], protect_min: Decimal = PROTECT_MIN, inclusive: bool = PROTECT_INCLUSIVE) -> bool:
    if a is None:
        return False
    return a >= protect_min if inclusive else a > protect_min


def evaluate_group(accounts: Sequence[Account], expected_count: Optional[int] = None,
                   list_total: Optional[int] = None, count_must_match: bool = True,
                   diff_limit: Decimal = DIFF_LIMIT, protect_min: Decimal = PROTECT_MIN,
                   protect_inclusive: bool = PROTECT_INCLUSIVE, protect_mode: str = PROTECT_MODE,
                   range_max: Decimal = RANGE_REPORT_MAX, count_threshold: Decimal = COUNT_THRESHOLD) -> GroupDecision:
    """一个「查看用户」列表 -> 结论。expected_count=那一行上的数量；list_total=列表分页上的「共 N 条」。"""
    accs = list(accounts)
    amounts = [a.deposit for a in accs]
    disabled = sum(1 for a in accs if a.disabled)
    enabled_accs = [a for a in accs if not a.disabled]
    base = dict(amounts=amounts, already_disabled=disabled, enabled=len(enabled_accs))

    if len(accs) < 2:
        return GroupDecision(UNREADABLE, reason=f"列表只读到 {len(accs)} 个账号", **base)
    if list_total is not None and list_total > len(accs):
        return GroupDecision(UNREADABLE, reason=f"列表共 {list_total} 条但只读到 {len(accs)} 条（有分页没读全）", **base)
    if count_must_match and expected_count is not None and expected_count != len(accs):
        return GroupDecision(UNREADABLE, reason=f"列表有 {len(accs)} 个账号，和数字 {expected_count} 对不上", **base)
    if any(not a.uid for a in accs):
        return GroupDecision(UNREADABLE, reason="有账号读不到 UID", **base)
    if any(not str(a.status_raw or "").strip() for a in accs):
        return GroupDecision(UNREADABLE, reason="有账号读不到账号状态", **base)
    if any(x is None for x in amounts):
        return GroupDecision(EMPTY, reason="组里有充值金额是空的或「暂无数据」，只记录", **base)

    # 新规则（2026-12-09e，用户确认）：充值 = 0 的账号完全当不存在——不计入人数、不参与差值、不禁。
    # 上面的读全/对数字/读不到 UID 等检查仍按全组（含 0）做。
    zero_accs = [a for a in accs if a.deposit == 0]
    if zero_accs:
        zero_uids = [a.uid for a in zero_accs]
        base["zero_excluded"] = zero_uids
        kept = [a for a in accs if a.deposit != 0]
        base["nonzero_count"] = len(kept)
        if len(kept) < int(count_threshold):
            return GroupDecision(ZERO_TOO_FEW, reason=f"剔除 {len(zero_accs)} 个 0 充值账号后只剩 {len(kept)} 个充过值的，"
                                                      f"不足 {int(count_threshold)} 个，不禁", **base)
        accs = kept
        amounts = [a.deposit for a in accs]
        disabled = sum(1 for a in accs if a.disabled)
        enabled_accs = [a for a in accs if not a.disabled]
        base.update(already_disabled=disabled, enabled=len(enabled_accs))

    diff = max(amounts) - min(amounts)        # 剔除 0 充值后的账号之间算，已禁用的也算
    if diff > diff_limit:
        act = RANGE if diff <= range_max else TOO_FAR
        return GroupDecision(act, diff=diff, reason=f"差 {fmt_dec(diff)} > {fmt_dec(diff_limit)}，不禁，只记录", **base)

    why = "充值金额全部一致" if diff == 0 else f"最高减最低 {fmt_dec(diff)} ≤ {fmt_dec(diff_limit)}"
    if not enabled_accs:
        return GroupDecision(ALL_DISABLED, diff=diff, reason=f"{why}，但组里已经全是禁用", **base)

    prot = [(a.uid, a.deposit) for a in enabled_accs if is_protected_amount(a.deposit, protect_min, protect_inclusive)]
    if protect_mode == "group":
        group_hit = any(is_protected_amount(x, protect_min, protect_inclusive) for x in amounts)
        if group_hit:
            return GroupDecision(PROTECTED, diff=diff, protected=[(a.uid, a.deposit) for a in enabled_accs],
                                 reason=f"{why}，但组里有账号充值 ≥ {fmt_dec(protect_min)}，整组保护不禁", **base)
        to_ban = [a.uid for a in enabled_accs]
        prot = []
    else:
        prot_uids = {u for u, _ in prot}
        to_ban = [a.uid for a in enabled_accs if a.uid not in prot_uids]
    if not to_ban:
        return GroupDecision(PROTECTED, diff=diff, protected=prot, reason=f"{why}，但要禁的都被保护了", **base)
    return GroupDecision(BAN, diff=diff, to_ban=to_ban, protected=prot, reason=why, **base)



def split_zero_deposit(to_ban: Sequence[str], accounts: Sequence[Account]) -> Tuple[List[str], List[str]]:
    """执行禁用前：把要禁的 UID 里「充值金额 = 0」的剔除（0 充值不禁）。
    判定阶段(evaluate_group)已经把 0 充值账号当不存在剔掉了，这里只是执行前的保险。
    -> (真正要禁的 UID, 因 0 充值跳过的 UID)。找不到该 UID 或充值读不出的，不算 0，原样保留（后面勾选时按 UID 匹配，找不到就报异常不禁）。"""
    dep: Dict[str, Optional[Decimal]] = {}
    for a in accounts:
        dep.setdefault(a.uid, a.deposit)
    keep: List[str] = []
    zero: List[str] = []
    for u in to_ban:
        d = dep.get(u)
        if d is not None and d == 0:
            zero.append(u)
        else:
            keep.append(u)
    return keep, zero

# ---- 「IP和设备」页的组行 ----
@dataclass
class GroupRow:
    tab: str                    # reg_ip / device / phone / cpf
    key: str                    # 这一组的 IP / 设备号 / 手机号 / CPF
    count: Optional[Decimal] = None
    dom_index: int = -1
    update_time_raw: str = ""       # 「更新数据时间」列原文（只有按这个筛的标签，如同CPF，才读）

    @property
    def ident(self) -> str:
        return f"{self.tab}|{self.key}"


def extract_date(text: Any) -> Optional[str]:
    """从「更新数据时间」这类文字里取出日期部分 -> YYYY-MM-DD。
    认 2026-12-08 / 2026/12/08 / 2026.12.08，后面可以跟时间；是 10/13 位时间戳的话按 tz_offset_hours 换成日期。认不出 -> None。"""
    s = str(text or "").strip()
    if not s:
        return None
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 2000 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return None


def update_time_is_today(raw: Any, today: str) -> Optional[bool]:
    """更新数据时间的日期 == 当天？None=这格读不出日期（当作不是当天，跳过）。"""
    d = extract_date(raw)
    if d is None:
        return None
    return d == today


def group_triggers(rows: Iterable[GroupRow], threshold: Decimal = COUNT_THRESHOLD) -> List[GroupRow]:
    """数量 >= 3（正好 3 也查）的组，按表格顺序。"""
    return [r for r in rows if r.count is not None and r.count >= threshold and r.key]


def tab_label(tab: str) -> str:
    return dict(TABS).get(tab, tab)


def should_skip_group(seen: Dict[str, Any], site: str, row: GroupRow) -> bool:
    """已检查过、这一组的数量没变 -> 跳过（不再打开）。"""
    return row.count is not None and seen.get(f"{site}|{row.ident}") == int(row.count)


def seen_key(site: str, row: GroupRow) -> str:
    return f"{site}|{row.ident}"
