# -*- coding: utf-8 -*-
"""
ban_rules.py —— APEX 同号禁用 的判断规则（纯函数，不碰浏览器）。

严格按 apex-2 手册（同号禁用）：
  * 只做两件事：禁用符合条件的关联账号；驳回 账号状态=禁用 的待审核单。不通过、不留单。
  * 同IP / 同设备 / 同CPF 任何一项 >= 3：打开那个数字的关联账号列表，一列一列查。
  * 组里有充值金额是空的或「暂无数据」：只记录，不禁用。
  * 差值按全组所有账号算（已经禁用的也算进去）。
  * 全部一致，或 最高 - 最低 < 50：组里启用的账号全部禁用（已禁用的跳过）。（2026-12-09f 由 30 改成 50）
  * 正好差 50：不禁，只记录。差 > 50：不动。
  * 2026-12-09f 新规则：充值金额 = 0 的账号完全当不存在——不计入人数、不参与差值、不禁；
    剔除 0 充值后不足 3 个，整组不禁（ZERO_TOO_FEW）。
  * 关联列表里有禁用号、但本单账号不是禁用的：不因此驳回（驳回只看本单自己的账号状态）。
  * 已检查过、触发 UID 和数量都没变的组可以跳过。

脚本一（老审核标准）2026-12-08 定稿，新增：
  * 规则②「新用户充提比直接禁」：新用户 + 今日充值次数正好 2 + 今日充值额和总充值额都在
    NEW_USER_AMOUNTS 里 + 总提现 >= 总充值 × 1.5 -> 直接禁用该账号（不看同号组）。
    集合外的数（比如 100）一律不处理。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

COUNT_THRESHOLD = Decimal(3)      # 同IP/同设备/同CPF >= 3 就开组
DIFF_LIMIT = Decimal(50)          # 最高-最低 < 50 禁；正好 50 不禁
# ② 新用户充提比直接禁（2026-12-08 定稿）
NEW_USER_WORD = "新用户"
NEW_USER_TODAY_COUNT = Decimal(2)          # 今日充值次数正好 2
NEW_USER_RATIO = Decimal("1.5")            # 总提现 >= 总充值 × 1.5
NEW_USER_AMOUNTS: Tuple[Decimal, ...] = tuple(Decimal(x) for x in (30, 40, 50, 70, 80, 110, 120, 130, 150, 170, 200, 250, 510))
DISABLED_WORD = "禁用"
EMPTY_WORDS = ("暂无数据",)

# 逻辑列 -> 中文名（汇报用）
COUNT_COLUMNS: Tuple[Tuple[str, str], ...] = (("ip", "同IP"), ("device", "同设备"), ("cpf", "同CPF"))

# 组的结论
BAN = "ban"              # 有启用的号要禁
ALL_DISABLED = "all_disabled"   # 差值够小，但组里已经全是禁用，没有要禁的
EMPTY = "empty"          # 有充值金额空/暂无数据 -> 只记录
DIFF_AT_LIMIT = "diff_at_limit"   # 正好差 diff_limit（50）-> 只记录
DIFF30 = DIFF_AT_LIMIT            # 旧名字，保留别名
TOO_FAR = "too_far"      # 差 > diff_limit -> 不动
ZERO_TOO_FEW = "zero_too_few"  # 剔除 0 充值账号后，充过值的不足 3 个 -> 不禁
UNREADABLE = "unreadable"  # 列表读不全/读不懂 -> 不动，记异常

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_number(text: Any) -> Optional[Decimal]:
    """'1,234.50' -> Decimal('1234.5')；'-'、空、没有数字 -> None。"""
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
    """关联列表里的 充值金额：空、「暂无数据」、读不出数字 -> None（= 空值，只记录不禁用）。"""
    s = str(raw or "").strip()
    if not s or any(w in s for w in empty_words):
        return None
    return parse_number(s)


def is_disabled(status: Any) -> bool:
    return DISABLED_WORD in str(status or "")


@dataclass
class Account:
    uid: str
    deposit_raw: str = ""
    status_raw: str = ""
    user_type: str = ""     # 用户类型（关联列表有这一列才有；没有 = ""）
    remark: str = ""        # 备注（关联列表有这一列才有；没有 = ""）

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
    to_ban: List[str] = field(default_factory=list)      # 要禁的 UID（启用的）
    already_disabled: int = 0
    enabled: int = 0
    reason: str = ""
    zero_excluded: List[str] = field(default_factory=list)   # 充值 = 0、当不存在剔除的 UID
    nonzero_count: int = -1                                   # 剔除 0 充值后剩下的账号数（-1=没遇到 0 充值）


def fmt_dec(d: Optional[Decimal]) -> str:
    if d is None:
        return "空"
    q = d.normalize()
    s = format(q, "f")
    return s


def evaluate_group(accounts: Sequence[Account], expected_count: Optional[int] = None,
                   list_total: Optional[int] = None, count_must_match: bool = True,
                   diff_limit: Decimal = DIFF_LIMIT, count_threshold: Decimal = COUNT_THRESHOLD) -> GroupDecision:
    """一个关联账号列表 -> 结论。expected_count=点开的那个数字；list_total=列表分页上的「共 N 条」。"""
    accs = list(accounts)
    amounts = [a.deposit for a in accs]
    disabled = sum(1 for a in accs if a.disabled)
    enabled_uids = [a.uid for a in accs if not a.disabled]
    base = dict(amounts=amounts, already_disabled=disabled, enabled=len(enabled_uids))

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

    # 新规则（2026-12-09f，用户确认）：充值 = 0 的账号完全当不存在——不计入人数、不参与差值、不禁。
    # 上面的读全/对数字/读不到 UID 等检查仍按全组（含 0）做。
    zero_accs = [a for a in accs if a.deposit == 0]
    if zero_accs:
        base["zero_excluded"] = [a.uid for a in zero_accs]
        kept = [a for a in accs if a.deposit != 0]
        base["nonzero_count"] = len(kept)
        if len(kept) < int(count_threshold):
            return GroupDecision(ZERO_TOO_FEW, reason=f"剔除 {len(zero_accs)} 个 0 充值账号后只剩 {len(kept)} 个充过值的，"
                                                      f"不足 {int(count_threshold)} 个，不禁", **base)
        accs = kept
        amounts = [a.deposit for a in accs]
        enabled_uids = [a.uid for a in accs if not a.disabled]
        base.update(already_disabled=sum(1 for a in accs if a.disabled), enabled=len(enabled_uids))

    diff = max(amounts) - min(amounts)        # 剔除 0 充值后的账号之间算，已禁用的也算
    if diff < diff_limit:
        if not enabled_uids:
            return GroupDecision(ALL_DISABLED, diff=diff, reason="差值够小，但组里已经全是禁用", **base)
        return GroupDecision(BAN, diff=diff, to_ban=enabled_uids,
                             reason=("充值金额全部一致" if diff == 0 else f"最高减最低 {fmt_dec(diff)} < {fmt_dec(diff_limit)}"), **base)
    if diff == diff_limit:
        return GroupDecision(DIFF_AT_LIMIT, diff=diff, reason=f"正好差 {fmt_dec(diff_limit)}，不禁，只记录", **base)
    return GroupDecision(TOO_FAR, diff=diff, reason=f"差 {fmt_dec(diff)} ≥ {fmt_dec(diff_limit)}，不禁", **base)


def split_zero_deposit(to_ban: Sequence[str], accounts: Sequence[Account]) -> Tuple[List[str], List[str]]:
    """执行禁用前：把要禁的 UID 里「充值金额 = 0」的剔除（0 充值不禁）。
    判定阶段(evaluate_group)已经把 0 充值账号当不存在剔掉了，这里只是执行前的保险。
    -> (真正要禁的 UID, 因 0 充值跳过的 UID)。找不到该 UID 或充值读不出的，不算 0，原样保留。"""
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


# ---- 提现列表 ----
@dataclass
class Order:
    uid: str = ""
    order_no: str = ""
    status: str = ""            # 状态（待审核）
    acct_status: str = ""       # 账号状态（启用/禁用）
    user_type: str = ""
    amount: Optional[Decimal] = None
    ip: Optional[Decimal] = None
    device: Optional[Decimal] = None
    cpf: Optional[Decimal] = None
    agent: str = ""                         # 总代（原文；"0" 才算 0，"-"、空 都不算）
    channel: str = ""                       # 渠道（原文；同上）
    deposit_today: Optional[Decimal] = None   # 今日充值
    deposit_count: Optional[Decimal] = None   # 今日充值次数
    total_deposit: Optional[Decimal] = None   # 总充值
    total_withdraw: Optional[Decimal] = None  # 总提现（= 提款总额）
    remark: str = ""                        # 备注（可选列；没找到这一列 = ""，不影响运行）

    @property
    def key(self) -> str:
        """认单：订单号 + UID + 提现金额（不按行号）。"""
        return f"{self.order_no}|{self.uid}|{self.amount}"


INFLUENCER_WORD = "网红"


def is_influencer(o: Any) -> bool:
    """用户类型 或 备注 含「网红」：一律不动（不禁用、不驳回），留给人工。
    2026-12-12 用户确认：绝对最高优先级，渠道黑名单等所有禁用/驳回规则都让开。"""
    return (INFLUENCER_WORD in (getattr(o, "user_type", "") or "")
            or INFLUENCER_WORD in (getattr(o, "remark", "") or ""))


def influencer_uids(orders: Iterable[Order]) -> set:
    """这些单里是网红的 UID（同一个 UID 只要有一单是网红，这个号就受保护）。"""
    return {o.uid for o in orders if o.uid and is_influencer(o)}


def reject_candidates(orders: Iterable[Order], pending_text: str = "待审核",
                      protect_wanghong_and_350: bool = False) -> List[Order]:
    """本人账号是禁用、状态是待审核的单 -> 驳回。apex-2 原文不排除任何单；
    protect_wanghong_and_350=True 时（要用户点头才开）网红和提现 ≥ 350 的不驳。
    2026-12-12：网红（用户类型或备注含「网红」）默认一律不驳，不管 protect 开关。"""
    orders = list(orders)
    infl = influencer_uids(orders)
    out = []
    for o in orders:
        if pending_text not in (o.status or "") or not is_disabled(o.acct_status):
            continue
        if is_influencer(o) or o.uid in infl:
            continue
        if protect_wanghong_and_350 and ("网红" in (o.user_type or "") or (o.amount is not None and o.amount >= 350)):
            continue
        out.append(o)
    return out


def group_triggers(orders: Iterable[Order], threshold: Decimal = COUNT_THRESHOLD,
                   pending_text: str = "待审核") -> List[Tuple[Order, str, int]]:
    """按表格顺序（新单优先），每单每个 >= 3 的列都是一组：(单, 逻辑列, 数量)。
    2026-12-12：网红的单不当触发单（不去点它的同号数字）。"""
    out: List[Tuple[Order, str, int]] = []
    for o in orders:
        if pending_text not in (o.status or ""):
            continue
        if is_influencer(o):
            continue
        for col, _label in COUNT_COLUMNS:
            v = getattr(o, col)
            if v is not None and v >= threshold:
                out.append((o, col, int(v)))
    return out


def group_key(site: str, col: str, uid: str) -> str:
    return f"{site}|{col}|{uid}"


def should_skip_group(seen: Dict[str, Any], site: str, col: str, uid: str, count: int) -> bool:
    """已检查过、触发 UID 和数量都没变 -> 跳过（不再打开分组）。"""
    return seen.get(group_key(site, col, uid)) == count


def col_label(col: str) -> str:
    return dict(COUNT_COLUMNS).get(col, col)


# ---- ② 新用户充提比直接禁 ----
@dataclass
class DirectBan:
    """要直接禁用的账号（不经过同号组）。"""
    order: Order
    tag: str          # "new_user" / "zero_agent_channel" / "channel_blacklist"
    detail: str       # 汇报用的一句话


def new_user_ban_reason(o: Order, amounts: Sequence[Decimal] = NEW_USER_AMOUNTS,
                        today_count: Decimal = NEW_USER_TODAY_COUNT, ratio: Decimal = NEW_USER_RATIO) -> Optional[str]:
    """同时满足才返回理由，否则 None：
    (a) 用户类型 = 新用户；(b) 今日充值次数正好 = 2；(c) 今日充值额 和 总充值额 都在集合里；
    (d) 总提现 >= 总充值 × 1.5（总充值也在集合里，所以就是「该充值额」）。读不到的数 = 不满足。"""
    if is_influencer(o):
        return None                      # 网红一律不动
    ut = o.user_type or ""
    if NEW_USER_WORD not in ut:
        return None
    if o.deposit_count is None or o.deposit_count != today_count:
        return None
    if o.deposit_today is None or o.total_deposit is None or o.total_withdraw is None:
        return None
    if o.deposit_today not in amounts or o.total_deposit not in amounts:
        return None
    need = o.total_deposit * ratio
    if o.total_withdraw < need:
        return None
    return (f"新用户，今日充值 2 次，今日充值 {fmt_dec(o.deposit_today)}、总充值 {fmt_dec(o.total_deposit)}，"
            f"总提现 {fmt_dec(o.total_withdraw)} ≥ {fmt_dec(o.total_deposit)}×1.5={fmt_dec(need)}")


def new_user_ban_candidates(orders: Iterable[Order], pending_text: str = "待审核", **kw: Any) -> List[DirectBan]:
    """待审核、本人账号还没禁用、满足规则② 的单 -> 直接禁（同一个 UID 只出一次）。"""
    orders = list(orders)
    infl = influencer_uids(orders)          # 网红的号一律不禁（同号别的单也一样）
    out: List[DirectBan] = []
    seen: set = set()
    for o in orders:
        if pending_text not in (o.status or "") or is_disabled(o.acct_status) or o.uid in seen:
            continue
        if is_influencer(o) or o.uid in infl:
            continue
        why = new_user_ban_reason(o, **kw)
        if why:
            seen.add(o.uid)
            out.append(DirectBan(o, "new_user", why))
    return out


def direct_ban_candidates(orders: Sequence[Order], pending_text: str = "待审核",
                          new_user_cfg: Optional[Dict[str, Any]] = None) -> List[DirectBan]:
    """规则②：新用户充提比直接禁。new_user_cfg.enabled=false 就关掉 ②。"""
    cfg = new_user_cfg or {}
    out: List[DirectBan] = []
    if cfg.get("enabled", True):
        kw: Dict[str, Any] = {}
        if cfg.get("amounts"):
            kw["amounts"] = tuple(Decimal(str(x)) for x in cfg["amounts"])
        if cfg.get("today_count") is not None:
            kw["today_count"] = Decimal(str(cfg["today_count"]))
        if cfg.get("ratio") is not None:
            kw["ratio"] = Decimal(str(cfg["ratio"]))
        out.extend(new_user_ban_candidates(orders, pending_text, **kw))
    return out


# ---- 总代 0 / 渠道 0 直接禁（2026-12-08 用户确认，和第②条并列的独立规则）----
_ZERO_RE = re.compile(r"^0+(?:\.0+)?$")


def is_displayed_zero(raw: Any) -> bool:
    """页面显示的是数字 0（0 / 0.00）才算；"-"、空、「暂无数据」、别的数都不算。"""
    s = re.sub(r"\s+", "", str(raw if raw is not None else "")).replace(",", "")
    return bool(_ZERO_RE.match(s))


def zero_agent_channel_ban_reason(o: Order, amounts: Sequence[Decimal] = NEW_USER_AMOUNTS) -> Optional[str]:
    """全部满足才返回理由：总充值额在集合里、总代列显示 0、渠道列显示 0。不看用户类型、充值次数、提款倍数。"""
    if is_influencer(o):
        return None                      # 网红一律不动
    if o.total_deposit is None or o.total_deposit not in amounts:
        return None
    if not is_displayed_zero(o.agent) or not is_displayed_zero(o.channel):
        return None
    return (f"总充值 {fmt_dec(o.total_deposit)} 在指定数里，总代 {str(o.agent).strip()}、渠道 {str(o.channel).strip()}，"
            f"直接禁")


def zero_agent_channel_ban_candidates(orders: Iterable[Order], pending_text: str = "待审核",
                                      rule_cfg: Optional[Dict[str, Any]] = None) -> List[DirectBan]:
    """待审核、本人账号还没禁用、满足「总代 0 / 渠道 0」规则的单 -> 直接禁（同一 UID 只出一次）。
    rule_cfg.enabled=false 关掉这条；rule_cfg.amounts 可单独给集合（默认用规则② 的集合）。"""
    cfg = rule_cfg or {}
    if not cfg.get("enabled", True):
        return []
    amounts = tuple(Decimal(str(x)) for x in cfg["amounts"]) if cfg.get("amounts") else NEW_USER_AMOUNTS
    orders = list(orders)
    infl = influencer_uids(orders)          # 网红的号一律不禁（同号别的单也一样）
    out: List[DirectBan] = []
    seen: set = set()
    for o in orders:
        if pending_text not in (o.status or "") or is_disabled(o.acct_status) or o.uid in seen:
            continue
        if is_influencer(o) or o.uid in infl:
            continue
        why = zero_agent_channel_ban_reason(o, amounts)
        if why:
            seen.add(o.uid)
            out.append(DirectBan(o, "zero_agent_channel", why))
    return out


# ---- 站点 + 渠道号 黑名单：立即禁用 + 驳回 2 倍（2026-12-09 用户确认，和上面两条直接禁并列）----
CHANNEL_BLACKLIST_TAG = "channel_blacklist"
# 2026-12-12 用户扩到 8 站 18 渠道（原来的都保留）。
DEFAULT_KILL_CHANNELS: Dict[str, Tuple[str, ...]] = {
    "og7": ("23858", "15795", "21302", "25058", "21281"),
    "n7": ("11722", "8692"),
    "m7": ("7850", "4075", "11509"),
    "r9": ("14993",),
    "87b": ("176", "9"),
    "u9": ("6256", "688", "2038"),
    "td7": ("2377",),
    "9n": ("26331",),      # 2026-12-10 新增
}


def _norm_channel(raw: Any) -> str:
    """渠道号去首尾空格（含全角空格、不换行空格）后按字符串精确匹配，不转数字。"""
    return str(raw if raw is not None else "").replace("\u00a0", " ").replace("\u3000", " ").strip()


def kill_channel_map(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Tuple[str, ...]]:
    """{站点代码(小写): (渠道号, ...)} = 内置名单 DEFAULT_KILL_CHANNELS ∪ config 里的 channels。
    2026-12-10：一键升级不覆盖用户自己的 config.json，所以内置名单总是算进去（老配置也能拿到 9n 26331）；
    config 里多写的渠道也算。整条规则的开关在 site_channel_ban_candidates：enabled=false 关掉。"""
    merged: Dict[str, List[str]] = {k: list(v) for k, v in DEFAULT_KILL_CHANNELS.items()}
    ch = (cfg or {}).get("channels")
    if isinstance(ch, dict):
        for k, v in ch.items():
            if str(k).startswith("_"):
                continue
            code = str(k).strip().lower()
            cur = merged.setdefault(code, [])
            for x in (v or []):
                c = _norm_channel(x)
                if c and c not in cur:
                    cur.append(c)
    return {k: tuple(v) for k, v in merged.items() if v}


def site_channel_ban_reason(o: Order, site_code: str, cfg: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """站点代码 + 渠道号 命中黑名单 -> 理由；不看金额、用户类型、充提比。"""
    if is_influencer(o):
        return None                      # 网红最高优先级：哪怕命中黑名单也一律不动
    code = str(site_code or "").strip().lower()
    chan = _norm_channel(o.channel)
    if not code or not chan:
        return None
    if chan in kill_channel_map(cfg).get(code, ()):
        return f"渠道黑名单（站点 {code}、渠道 {chan}），立即禁用并驳回 2 倍"
    return None


def site_channel_ban_candidates(orders: Iterable[Order], site_code: str, pending_text: str = "待审核",
                                cfg: Optional[Dict[str, Any]] = None) -> List[DirectBan]:
    """待审核、本人账号还没禁用、站点+渠道命中黑名单的单 -> 直接禁（同一 UID 只出一次）。
    cfg.enabled=false 整条关掉。本人已经禁用的单不在这里（它们走驳回，不重复禁）。"""
    cfg = cfg or {}
    if not cfg.get("enabled", True):
        return []
    orders = list(orders)
    infl = influencer_uids(orders)          # 网红的号一律不禁（同号别的单也一样）
    out: List[DirectBan] = []
    seen: set = set()
    for o in orders:
        if pending_text not in (o.status or "") or is_disabled(o.acct_status) or o.uid in seen:
            continue
        if is_influencer(o) or o.uid in infl:
            continue
        why = site_channel_ban_reason(o, site_code, cfg)
        if why:
            seen.add(o.uid)
            out.append(DirectBan(o, CHANNEL_BLACKLIST_TAG, why))
    return out
