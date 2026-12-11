# -*- coding: utf-8 -*-
"""
rules.py —— APEX 提现订单 待审核 的判断规则（纯函数，不碰浏览器、不碰网络）。

严格对应：
  - 手册  apex-handbook-liangda-approved-20261127.md（含 12-01 02:11 留单区间改法、
    12-03 03:53 今日充值 70/110 + 今日 2 次 的改法）
  - dispatch-tail-new8.txt、reminder-new8.txt 里的补充说明

判断顺序（先命中的说了算；以 /home/box/agent-data/workflows/apex/SKILL.md 为准，2026-12-04 增加网红）：
  000 【2026-12-12 用户确认，绝对最高优先级】用户类型 或 备注 含「网红」 -> 一律不动（不通过、不驳回、不禁用），留给用户。
      排在 站点+渠道黑名单 前面：哪怕命中黑名单、已禁用、10倍、分笔4倍、>=350 也一样。
  00  【2026-12-09】站点+渠道黑名单（config.json 的 kill_channel_rule，enabled=true 才生效）
      og7 23858/15795/21302/25058/21281、n7 11722/8692、m7 7850/4075/11509、r9 14993、
      87b 176/9、u9 6256/688/2038、td7 2377、9n 26331（2026-12-12 扩到 8 站 18 渠道）：命中就 不看金额/充提比（网红除外，网红一律不动），
      账号没禁用 -> 先「批量禁用」再「批量拒绝」2.00（action=ban_reject）；本人已禁用 -> 只驳回 2.00。
      黑名单站上读不到「渠道」列 -> 拿不准，留。渠道号去首尾空格后按字符串精确匹配；站点代码=站名横杠前一段，不分大小写。
  0   （网红已提到最前面 000）
  0t  【2026-12-12 新增，所有站点】10 倍规则（config.json 的 ten_x_ban_rule，默认开）：
      总充值、总提现、本次提现、提现后余额 四个数都读到 且 总充值 > 0
      且 本次提现 + 提现后余额 + 总提现 >= 总充值 x 10（正好 10 倍也算）-> 不管金额/其他情况，先「批量禁用」再「批量拒绝」2.00
      （action=ban_reject）；本人已禁用 -> 只驳回 2.00。排在 渠道黑名单、网红 后面，分笔4倍、提现>=350、净亏放行 前面。
  0a  【2026-12-12 新增，所有站点】分笔提款 4 倍（config.json 的 split_withdraw_ban_rule，默认开）：
      30 <= 总充值 <= 200 且 总提现 > 0（之前已经提过款，单笔首次提款不触发）
      且 总提现 + 本次提现 + 提现后余额 >= 总充值 x 4  -> 先「批量禁用」再「批量拒绝」2.00（action=ban_reject）；
      本人已禁用 -> 只驳回 2.00。排在网红后面、提现>=350 前面（>=350 命中也照样禁用驳回）。30 以下/200 以上/总提现=0 不触发。
  0b  【只在 r9 站】渠道 14993          -> 目标：禁用该账号 + 批量拒绝 2.00（不看金额，>=350 也一样）
      2026-12-04 新规则。第 1 阶段（现在）：规则函数写好了，但实盘一律关着
      （ban_reject_enabled=False）-> 留，原因「r9 渠道 14993 待禁用（脚本还没校准）」。
      r9 上读不到渠道列 -> 拿不准，留。没收/封号永远不点；禁用确认框只允许这条规则用（第 2 阶段才做）。
  0n  【2026-12-12 新增，所有站点】净亏放行（config.json 的 net_loss_approve_rule，默认开）：
      总充值、总提现、本次提现、提现后余额 四个数都读到 且 200 < 本次提现 <= 20000
      且 总充值 > 0 且 本次提现 + 提现后余额 + 总提现 <= 总充值 x 1.3（max_multiple，含刚好 1.3 倍）-> 直接批量通过（不受 >=350 留单、余额>60 留单限制）。
      排在 渠道黑名单/网红/10倍/分笔4倍/r9 14993 后面，提现>=350 前面。保守护栏（命中任何一个就不放行，照原规则往下走）：
      账号已禁用（接着走「禁用 -> 驳回」）、扣住组、同IP/同设备/同CPF 读不到或不干净（要 同IP<=3 且 同设备<=2 且 同CPF<=2）、
      今日充值读不到、今日充值 70/110 且次数 2 或次数读不到。
  1   提现金额 >= 350                    -> 留（排在禁用前面）
  2   今日充值 正好 70 或 110 且 今日充值次数 正好 2 -> 留（排在禁用前面；
      总充 70/110 单独不再留；次数读不到：仅当今日充值正好 70/110 才留并说明，其他照常审）
  3   账号状态 禁用                      -> 驳回(2.00)
  3b  提现后余额 > 60（正好 60 不算）      -> 留
  4   扣住组                             -> 留
  5   硬驳回：同IP >= 9，同设备 > 4，同CPF > 3 -> 驳回
  6   留单区间：同IP 4-8，同CPF 正好 3，同设备 3-4
        先按下面 7、8、9 的新/老用户规则判断：
        规则判驳回 -> 驳回；规则能通过 -> 留（绝不通过）
  7-9 新/老用户规则（见 _base_verdict）
  拿不准（缺数据、用户类型看不出来等）-> 留

数字全部用 Decimal，避免 0.1+0.2 这类浮点误差（比如「正好等于一半算驳回」）。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

# ---- 判断结果 ----
PASS = "通过"
REJECT = "驳回"
LEAVE = "留"

# ---- 阈值（手册里的数字，都集中在这里）----
AMOUNT_LEAVE = Decimal(350)        # 提现 >= 350 留给用户
BALANCE_LEAVE = Decimal(60)        # 提现后余额 > 60 留给用户
HIGH_BET_RATIO = Decimal("2.5")    # 今日下注 >= 2.5 x 今日充值 算高下注
HALF = Decimal("0.5")              # 新用户低下注的「一半」规则
TODAY_DEPOSIT_LEAVE = (Decimal(70), Decimal(110))
TODAY_DEPOSIT_LEAVE_COUNT = Decimal(2)
HOLD_GROUP_MIN_SIZE = 4            # 扣住组：4 笔或以上
HOLD_GROUP_BET_RATIO = Decimal("0.99")  # 最小下注 >= 最大下注的 99%

# 关联数
IP_HARD, DEVICE_HARD, CPF_HARD = Decimal(9), Decimal(4), Decimal(3)  # ip>=9, dev>4, cpf>3
IP_BAND = (Decimal(4), Decimal(8))
DEVICE_BAND = (Decimal(3), Decimal(4))
CPF_BAND_EXACT = Decimal(3)

# r9 渠道 14993 -> 禁用 + 拒绝 2.00（2026-12-04 用户新规则；第 1 阶段只留不动）
R9_BAN_CHANNEL = "14993"
ACTION_BAN_REJECT = "ban_reject"
_CHANNEL_RE = re.compile(r"(?<!\d)" + R9_BAN_CHANNEL + r"(?!\d)")

# 站点+渠道 黑名单（2026-12-09 用户新规则，和用户电脑上 提现审核-禁用 脚本的 kill_channel_rule 一致）
KILL_CODE_BAN_REJECT = "KILL_CHANNEL_BAN_REJECT"          # 账号没禁用：先禁用，再驳回 2.00
KILL_CODE_REJECT_DISABLED = "KILL_CHANNEL_REJECT_DISABLED"  # 本人已禁用：只驳回 2.00
KILL_CODE_UNREADABLE = "KILL_CHANNEL_UNREADABLE"          # 黑名单站读不到渠道列：留

# 2026-12-12 分笔提款 4 倍规则（所有站点）：总充值 30–200、总提现>0、总提现+本次提现+提现后余额 >= 总充值x4
SPLIT_CODE_BAN_REJECT = "SPLIT4X_BAN_REJECT"                # 账号没禁用：先禁用，再驳回 2.00
SPLIT_CODE_REJECT_DISABLED = "SPLIT4X_REJECT_DISABLED"      # 本人已禁用：只驳回 2.00
SPLIT_DEFAULTS: Dict[str, Any] = {"enabled": True, "min_recharge": 30, "max_recharge": 200, "multiple": 4}
# 2026-12-12 10 倍规则（所有站点）：本次提现+提现后余额+总提现 >= 总充值x10 -> 禁用 + 驳回 2.00
TENX_CODE_BAN_REJECT = "TENX_BAN_REJECT"                    # 账号没禁用：先禁用，再驳回 2.00
TENX_CODE_REJECT_DISABLED = "TENX_REJECT_DISABLED"          # 本人已禁用：只驳回 2.00
TENX_DEFAULTS: Dict[str, Any] = {"enabled": True, "multiple": 10}
# 2026-12-12 净亏放行（所有站点）：200 < 本次提现 <= 20000 且 总充值>0 且 本次提现+提现后余额+总提现 <= 总充值x1.3 -> 直接通过
NET_CODE_APPROVE = "NET_LOSS_APPROVE"
NET_DEFAULTS: Dict[str, Any] = {"enabled": True, "min_amount": 200, "max_amount": 20000, "max_multiple": "1.3"}
BAN_REJECT_CODES = (KILL_CODE_BAN_REJECT, TENX_CODE_BAN_REJECT, SPLIT_CODE_BAN_REJECT)   # 这三类都走「先批量禁用、再批量拒绝 2.00」

# 2026-12-10 内置名单（写在代码里）：一键升级不覆盖用户自己的 config.json，所以名单写进代码，
# 和 config.json 的 kill_channel_rule.channels 取并集，老配置的电脑升级后也能拿到 9n 26331。
# 只在规则开着（kill_channel_rule.enabled 是 true）时生效；enabled 是 false -> 整条规则关。
# 2026-12-12 用户扩到 8 站 18 渠道（原来的都保留）。
BUILTIN_KILL_CHANNELS: Dict[str, Tuple[str, ...]] = {
    "og7": ("23858", "15795", "21302", "25058", "21281"),
    "n7": ("11722", "8692"),
    "m7": ("7850", "4075", "11509"),
    "r9": ("14993",),
    "87b": ("176", "9"),
    "u9": ("6256", "688", "2038"),
    "td7": ("2377",),
    "9n": ("26331",),
}


@dataclass(frozen=True)
class Row:
    """表格里的一行（只放判断要用的列）。数字拿不到（显示 - 或空）就是 None。"""
    uid: str = ""
    order_no: str = ""
    acct_status: str = ""            # 账号状态，含「禁用」就是禁用
    user_type: str = ""              # 用户类型：含「新」= 新用户，含「老」= 老用户
    amount: Optional[Decimal] = None          # 提现金额（不是 总提现）
    balance_after: Optional[Decimal] = None   # 提现后余额
    deposit_today: Optional[Decimal] = None   # 今日充值（金额）
    deposit_count: Optional[Decimal] = None   # 今日充值次数
    bet_today: Optional[Decimal] = None       # 今日下注（金额）
    total_deposit: Optional[Decimal] = None   # 总充值（累计）
    total_withdraw: Optional[Decimal] = None  # 总提现（累计）
    ip: Optional[Decimal] = None              # 同IP数
    device: Optional[Decimal] = None          # 同设备数
    cpf: Optional[Decimal] = None             # 同CPF数
    status: str = ""                 # 状态（待审核）
    channel: Optional[str] = None    # 渠道（没找到渠道这一列 = None；列在但格子空 = ""）
    remark: str = ""                 # 备注（可选列；没找到这一列 = ""，不影响运行）

    @property
    def key(self) -> str:
        """行的身份：订单号(有的话)+UID+提现金额。重新渲染后用它重新找行，绝不按位置找。"""
        return f"{self.order_no}|{self.uid}|{self.amount}"


@dataclass(frozen=True)
class Decision:
    verdict: str          # PASS / REJECT / LEAVE
    code: str             # 机器可读的原因代码（测试和统计用）
    reason: str           # 给人看的中文原因
    action: str = ""      # 额外动作：""=无；"ban_reject"=先禁用账号再批量拒绝（渠道黑名单 / 10倍 / 分笔4倍 会产生）

    @property
    def multiplier(self) -> Optional[Decimal]:
        """驳回一律 追加打码量倍数 2.00；其他没有倍数。"""
        return Decimal("2.00") if self.verdict == REJECT else None


def _leave(code: str, reason: str) -> Decision:
    return Decision(LEAVE, code, reason)


def _reject(code: str, reason: str) -> Decision:
    return Decision(REJECT, code, reason)


def _pass(code: str, reason: str) -> Decision:
    return Decision(PASS, code, reason)


def is_disabled(row: Row) -> bool:
    return "禁用" in (row.acct_status or "")


def is_influencer(row: Row) -> bool:
    """用户类型 或 备注 含「网红」：一律留给用户，不动（不通过、不驳回、不禁用）。
    2026-12-12 用户确认：绝对最高优先级，排在 站点+渠道黑名单 前面。"""
    return "网红" in (row.user_type or "") or "网红" in (getattr(row, "remark", "") or "")


def r9_site_setting(cfg: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """config.json 里 r9_channel_rule 的设置 -> (mode, value)，mode 是 full / code / none。
    {"mode": "full", "site": "<完整站名>"}：只认这一个完整站名，或只写了站点代码 r9。
    {"mode": "code", "code": "r9"}：站点代码是 r9 的站都算（配置里只有一个 r9 开头的站时和上面一样）。
    没有这个键 / 写得不对：按 code=r9 处理（配置里的站只有一个 r9 开头的站，所以和原来写死完整站名的结果一样）。"""
    r = (cfg or {}).get("r9_channel_rule") if isinstance(cfg, dict) else None
    if not isinstance(r, dict):
        return ("code", "r9")
    mode = str(r.get("mode") or "").strip().lower()
    if mode == "full":
        v = str(r.get("site") or "").strip().lower()
        return ("full", v) if v else ("code", "r9")
    if mode == "code":
        v = str(r.get("code") or "").strip().lower()
        return ("code", v) if v else ("code", "r9")
    return ("code", "r9")


def is_r9_site(site: str, r9_cfg: Optional[Dict[str, Any]] = None) -> bool:
    s = (site or "").strip().lower()
    mode, v = r9_site_setting(r9_cfg)
    if mode == "full":
        return s in (v, v.split("-")[0])
    if mode == "code":
        return s.split("-")[0] == v
    return False


def is_r9_ban_channel(row: Row) -> bool:
    """渠道格子里有独立的数字 14993（不是 149931 / 214993 这种更长数字的一部分）。"""
    return row.channel is not None and _CHANNEL_RE.search(row.channel) is not None


def site_code(site: str) -> str:
    """站点代码 = 站名横杠前面那段，小写（og7-000000 -> og7；直接给 og7 也行）。"""
    return (site or "").strip().lower().split("-")[0]


def norm_channel(raw: Any) -> str:
    """渠道号：去掉首尾空白（含不换行空格、全角空格），按字符串精确比较，不转数字。"""
    return str(raw if raw is not None else "").replace("\u00a0", " ").replace("\u3000", " ").strip()


def kill_channel_map(cfg: Optional[Dict[str, Any]]) -> Dict[str, Tuple[str, ...]]:
    """kill_channel_rule -> {站点代码: (渠道号, ...)}。没这个键 / enabled 不是 true -> 空（规则关着）。
    规则开着时 = 内置名单 BUILTIN_KILL_CHANNELS ∪ config 里的 channels（并集，config 里多写的也算）。"""
    if not isinstance(cfg, dict) or cfg.get("enabled") is not True:
        return {}
    merged: Dict[str, List[str]] = {site_code(k): list(v) for k, v in BUILTIN_KILL_CHANNELS.items()}
    ch = cfg.get("channels") or {}
    for k, v in ch.items():
        if str(k).startswith("_"):
            continue
        vals = [c for c in (norm_channel(x) for x in (v if isinstance(v, (list, tuple)) else [v])) if c]
        cur = merged.setdefault(site_code(str(k)), [])
        for c in vals:
            if c not in cur:
                cur.append(c)
    return {k: tuple(v) for k, v in merged.items() if v}


def kill_channels_for_site(site: str, cfg: Optional[Dict[str, Any]]) -> Tuple[str, ...]:
    return kill_channel_map(cfg).get(site_code(site), ())


def is_kill_channel(row: Row, site: str, cfg: Optional[Dict[str, Any]]) -> bool:
    """这一行的 站点+渠道号 命中黑名单（规则开着才可能 True）。"""
    chans = kill_channels_for_site(site, cfg)
    return bool(chans) and row.channel is not None and norm_channel(row.channel) in chans


def split_rule_setting(cfg: Optional[Dict[str, Any]]) -> Optional[Tuple[Decimal, Decimal, Decimal]]:
    """split_withdraw_ban_rule -> (min_recharge, max_recharge, multiple)；关闭 -> None。
    没有这个键（None / 不是 dict）= 用默认值（开，30–200，4 倍）；enabled 是 false、max_recharge<=0、multiple<=0、
    数字写得不对 -> 关。"""
    merged = dict(SPLIT_DEFAULTS)
    if isinstance(cfg, dict):
        merged.update({k: v for k, v in cfg.items() if not str(k).startswith("_")})
    if merged.get("enabled") is not True:
        return None
    try:
        lo = Decimal(str(merged.get("min_recharge")))
        hi = Decimal(str(merged.get("max_recharge")))
        mul = Decimal(str(merged.get("multiple")))
    except Exception:
        return None
    if hi <= 0 or mul <= 0:
        return None
    return lo, hi, mul


def is_split_ban_row(row: Row, cfg: Optional[Dict[str, Any]] = None) -> bool:
    """分笔提款 4 倍规则是否命中这一行（不管账号是不是已禁用；网红不算）。缺任何一个数 -> 不命中。"""
    st = split_rule_setting(cfg)
    if st is None or is_influencer(row):
        return False
    lo, hi, mul = st
    td, tw, amt, bal = row.total_deposit, row.total_withdraw, row.amount, row.balance_after
    if td is None or tw is None or amt is None or bal is None:
        return False
    if not (lo <= td <= hi) or not tw > 0:
        return False
    return tw + amt + bal >= td * mul


def tenx_rule_setting(cfg: Optional[Dict[str, Any]]) -> Optional[Decimal]:
    """ten_x_ban_rule -> 倍数 multiple；关闭 -> None。
    没有这个键（None / 不是 dict）= 默认（开，10 倍）；enabled 不是 true、multiple<=0、数字写得不对 -> 关。"""
    merged = dict(TENX_DEFAULTS)
    if isinstance(cfg, dict):
        merged.update({k: v for k, v in cfg.items() if not str(k).startswith("_")})
    if merged.get("enabled") is not True:
        return None
    try:
        mul = Decimal(str(merged.get("multiple")))
    except Exception:
        return None
    if not mul.is_finite() or mul <= 0:
        return None
    return mul


def is_tenx_ban_row(row: Row, cfg: Optional[Dict[str, Any]] = None) -> bool:
    """10 倍规则是否命中这一行（不管账号是不是已禁用、不管金额；网红不算）。
    缺任何一个数（总充值/总提现/本次提现/提现后余额）-> 不命中；总充值 <= 0 -> 不命中。"""
    mul = tenx_rule_setting(cfg)
    if mul is None or is_influencer(row):
        return False
    td, tw, amt, bal = row.total_deposit, row.total_withdraw, row.amount, row.balance_after
    if td is None or tw is None or amt is None or bal is None:
        return False
    if not td > 0:
        return False
    return amt + bal + tw >= td * mul


def net_loss_setting(cfg: Optional[Dict[str, Any]]) -> Optional[Tuple[Decimal, Decimal, Decimal]]:
    """net_loss_approve_rule -> (min_amount, max_amount, max_multiple)；关闭 -> None。
    没有这个键 = 默认（开，200 < 提现 <= 20000，1.3 倍）；enabled 不是 true、max_amount<=0、max_multiple<=0、数字写得不对 -> 关。"""
    merged = dict(NET_DEFAULTS)
    if isinstance(cfg, dict):
        merged.update({k: v for k, v in cfg.items() if not str(k).startswith("_")})
    if merged.get("enabled") is not True:
        return None
    try:
        lo = Decimal(str(merged.get("min_amount")))
        hi = Decimal(str(merged.get("max_amount")))
        mm = Decimal(str(merged.get("max_multiple")))
    except Exception:
        return None
    if not lo.is_finite() or not hi.is_finite() or not mm.is_finite() or hi <= 0 or hi <= lo or mm <= 0:
        return None
    return lo, hi, mm


def is_net_loss_row(row: Row, cfg: Optional[Dict[str, Any]] = None) -> bool:
    """净亏放行的「金额条件」是否满足（不含护栏）：四个数都读到、min < 本次提现 <= max、
    总充值 > 0 且 本次提现 + 提现后余额 + 总提现 <= 总充值 x max_multiple（默认 1.3，含刚好）。网红不算。"""
    st = net_loss_setting(cfg)
    if st is None or is_influencer(row):
        return False
    lo, hi, mm = st
    td, tw, amt, bal = row.total_deposit, row.total_withdraw, row.amount, row.balance_after
    if td is None or tw is None or amt is None or bal is None:
        return False
    if not td > 0 or not (lo < amt <= hi):
        return False
    return amt + bal + tw <= td * mm


def is_ban_target(row: Row, site: str, kill_cfg: Optional[Dict[str, Any]], split_cfg: Optional[Dict[str, Any]] = None,
                  tenx_cfg: Optional[Dict[str, Any]] = None) -> bool:
    """这一行要走「先批量禁用、再批量拒绝」吗（渠道黑名单 / 10倍 / 分笔4倍 命中）。批量禁用的唯一放行条件之一。"""
    if is_influencer(row):
        return False                     # 网红一律不动（2026-12-12 最高优先级）
    return is_kill_channel(row, site, kill_cfg) or is_tenx_ban_row(row, tenx_cfg) or is_split_ban_row(row, split_cfg)


def ban_kind(row: Row, site: str, kill_cfg: Optional[Dict[str, Any]], split_cfg: Optional[Dict[str, Any]] = None,
             tenx_cfg: Optional[Dict[str, Any]] = None) -> str:
    """"kill"=渠道黑名单（优先）；"tenx"=10倍；"split"=分笔4倍；""=都不是。日志/汇报用来区分三类。网红一律 ""。"""
    if is_influencer(row):
        return ""
    if is_kill_channel(row, site, kill_cfg):
        return "kill"
    if is_tenx_ban_row(row, tenx_cfg):
        return "tenx"
    if is_split_ban_row(row, split_cfg):
        return "split"
    return ""


def is_new_user(row: Row) -> Optional[bool]:
    """True=新用户，False=老用户，None=看不出来（拿不准，留）。"""
    t = row.user_type or ""
    new, old = "新" in t, "老" in t
    if new and not old:
        return True
    if old and not new:
        return False
    return None


def over_350(row: Row) -> bool:
    return row.amount is not None and row.amount >= AMOUNT_LEAVE


# ---------------------------------------------------------------------------
# 扣住组
# ---------------------------------------------------------------------------
def find_hold_group(rows: Sequence[Row], ignore_zero_deposit: bool = False) -> Set[int]:
    """
    手册「扣住组」：只在同一个站里算（所以只传这一个站的全部待审单，新老用户、各种状态都算）。
    4 笔或以上 今日充值 完全一样、今日下注 相差在 1% 以内（最小下注 >= 最大下注 x 99%）
    -> 这些单都是扣住组，全部留。
    返回扣住组里行的下标集合。

    实现：同一个今日充值金额的单，按下注从小到大排，滑窗找「最大下注 x 0.99 <= 最小下注」
    且人数 >= 4 的窗口，窗口里的单全部标记（多个窗口取并集）。

    ignore_zero_deposit：手册没写「今日充值=0 的单」怎么算。默认 False（按字面全算，多留不会错）；
    设成 True 就把 今日充值=0 的单排除在扣住组之外（旧脚本是这么做的）。
    """
    by_dep: Dict[Decimal, List[int]] = {}
    for i, r in enumerate(rows):
        if r.deposit_today is None or r.bet_today is None:
            continue
        if ignore_zero_deposit and r.deposit_today == 0:
            continue
        by_dep.setdefault(r.deposit_today, []).append(i)

    held: Set[int] = set()
    for idxs in by_dep.values():
        if len(idxs) < HOLD_GROUP_MIN_SIZE:
            continue
        idxs = sorted(idxs, key=lambda i: rows[i].bet_today)
        n = len(idxs)
        for a in range(n):
            # 从 a 开始，尽量往右扩：窗口里最大下注 * 0.99 <= 最小下注(a)
            lo = rows[idxs[a]].bet_today
            b = a
            while b + 1 < n and lo >= HOLD_GROUP_BET_RATIO * rows[idxs[b + 1]].bet_today:
                b += 1
            if b - a + 1 >= HOLD_GROUP_MIN_SIZE:
                held.update(idxs[a:b + 1])
    return held


# ---------------------------------------------------------------------------
# 新 / 老用户规则（第 7、8、9 条）——不管关联数，只回答「按这些规则该通过还是该驳回」
# ---------------------------------------------------------------------------
def _base_verdict(row: Row) -> Decision:
    """返回 PASS / REJECT / LEAVE(拿不准)。关联数的限制由调用方处理。"""
    new = is_new_user(row)
    if new is None:
        return _leave("UNKNOWN_USER_TYPE", f"用户类型看不出新老（{row.user_type!r}），拿不准，留")
    need = [row.bet_today, row.deposit_today]
    if any(v is None for v in need):
        return _leave("MISSING_BET", "今日下注/今日充值读不到，拿不准，留")
    high_bet = row.bet_today >= HIGH_BET_RATIO * row.deposit_today

    if new:
        if high_bet:
            return _pass("NEW_HIGH_BET", "新用户，今日下注 >= 2.5 x 今日充值")
        # 低下注：余额 + 本次提现 vs 总充 的一半（用累计总充值；余额缺失不能走「不到一半就通过」）
        if row.balance_after is None or row.amount is None or row.total_deposit is None:
            return _leave("NEW_MISSING_BALANCE", "新用户低下注，余额/提现/总充值读不到，拿不准，留")
        if row.balance_after + row.amount >= HALF * row.total_deposit:
            return _reject("NEW_LOW_BET_HALF", "新用户低下注，余额+提现 >= 总充一半（正好等于也驳回）")
        return _pass("NEW_LOW_BET_UNDER_HALF", "新用户低下注，余额+提现 < 总充一半")

    # ---- 老用户 ----
    if row.total_deposit is None or row.total_withdraw is None or row.amount is None:
        return _leave("OLD_MISSING_TOTALS", "老用户，总充值/总提现/提现读不到，拿不准，留")
    tc, tw, amt = row.total_deposit, row.total_withdraw, row.amount
    # 第 7 条：提现 > 总充 且 总提 = 0，优先于「总充 > 总提 就通过」
    if amt > tc and tw == 0:
        if high_bet:
            return _pass("OLD_AMT_GT_TC_TW0_HIGH_BET", "老用户，提现>总充且总提=0，今日下注 >= 2.5x 今日充值")
        return _reject("OLD_AMT_GT_TC_TW0_LOW_BET", "老用户，提现>总充且总提=0，低下注")
    if tc > tw:
        return _pass("OLD_TC_GT_TW", "老用户，总充 > 总提")
    # 总提 >= 总充（含正好相等）
    if high_bet:
        return _pass("OLD_TW_GE_TC_HIGH_BET", "老用户，总提 >= 总充，今日下注 >= 2.5x 今日充值")
    return _reject("OLD_TW_GE_TC_LOW_BET", "老用户，总提 >= 总充，低下注")


# ---------------------------------------------------------------------------
# 一行的最终判断
# ---------------------------------------------------------------------------
def judge_row(row: Row, held: bool = False, site: str = "", ban_reject_enabled: bool = False,
              kill_cfg: Optional[Dict[str, Any]] = None,
              r9_cfg: Optional[Dict[str, Any]] = None,
              split_cfg: Optional[Dict[str, Any]] = None,
              tenx_cfg: Optional[Dict[str, Any]] = None,
              net_cfg: Optional[Dict[str, Any]] = None) -> Decision:
    """
    row  : 这一行
    held : 这一行是否在「扣住组」里（由 find_hold_group 算出，要看整站的单）
    site : 站名（只用来认 r9 站 的渠道 14993 规则；不传 = 不是 r9）
    ban_reject_enabled : 渠道 14993 规则是否真的出「禁用+拒绝」。第 1 阶段实盘永远传 False。
    kill_cfg : config.json 的 kill_channel_rule（站点+渠道黑名单）；None / enabled 不是 true = 关。
    split_cfg : config.json 的 split_withdraw_ban_rule（分笔提款 4 倍）；None = 用默认（开，30–200，4 倍）。
    tenx_cfg : config.json 的 ten_x_ban_rule（10 倍禁用驳回）；None = 用默认（开，10 倍）。
    net_cfg : config.json 的 net_loss_approve_rule（200–20000 净亏直接通过）；None = 用默认（开，200 < 提现 <= 20000）。
    """
    # 000. 网红（2026-12-12 用户确认）：用户类型 或 备注 含「网红」-> 一律不动（不通过、不驳回、不禁用），绝对最高优先级，
    #      排在 站点+渠道黑名单 前面：哪怕命中黑名单、已禁用、10倍、分笔4倍、>=350，也留给用户。
    if is_influencer(row):
        return _leave("LEAVE_INFLUENCER", "网红，留给你")

    # 00. 站点+渠道黑名单：排在网红后面（不看金额、用户类型、充提比、关联数）
    chans = kill_channels_for_site(site, kill_cfg)
    if chans:
        code = site_code(site)
        if row.channel is None:
            return _leave(KILL_CODE_UNREADABLE, f"{code} 有渠道黑名单，但没读到「渠道」列，认不出黑名单，拿不准，留")
        ch = norm_channel(row.channel)
        if ch in chans:
            if is_disabled(row):
                return _reject(KILL_CODE_REJECT_DISABLED, f"渠道黑名单（{code} 渠道 {ch}），本人已禁用，只按 2.00 驳回")
            return Decision(REJECT, KILL_CODE_BAN_REJECT,
                            f"渠道黑名单（{code} 渠道 {ch}）：先禁用账号，再按 2.00 批量拒绝（不看金额/用户类型）",
                            ACTION_BAN_REJECT)


    # 0t. 10 倍规则（所有站点；2026-12-12）：排在 渠道黑名单、网红 后面，分笔4倍、提现>=350、净亏放行 前面
    if is_tenx_ban_row(row, tenx_cfg):
        mul = tenx_rule_setting(tenx_cfg)
        tot = row.amount + row.balance_after + row.total_withdraw
        why = (f"10倍规则（总充值 {row.total_deposit}，本次提现 {row.amount}+提现后余额 {row.balance_after}"
               f"+总提现 {row.total_withdraw} = {tot} >= {row.total_deposit}x{mul}）")
        if is_disabled(row):
            return _reject(TENX_CODE_REJECT_DISABLED, why + "，本人已禁用，只按 2.00 驳回")
        return Decision(REJECT, TENX_CODE_BAN_REJECT, why + "：先禁用账号，再按 2.00 批量拒绝", ACTION_BAN_REJECT)

    # 0a. 分笔提款 4 倍（所有站点；2026-12-12）：排在网红后面、提现>=350 前面
    if is_split_ban_row(row, split_cfg):
        lo, hi, mul = split_rule_setting(split_cfg)
        tot = row.total_withdraw + row.amount + row.balance_after
        why = (f"分笔提款4倍（总充值 {row.total_deposit} 在 {lo}–{hi}，总提现 {row.total_withdraw}>0，"
               f"总提现+本次提现+提现后余额 = {tot} >= {row.total_deposit}x{mul}）")
        if is_disabled(row):
            return _reject(SPLIT_CODE_REJECT_DISABLED, why + "，本人已禁用，只按 2.00 驳回")
        return Decision(REJECT, SPLIT_CODE_BAN_REJECT, why + "：先禁用账号，再按 2.00 批量拒绝", ACTION_BAN_REJECT)

    # 0b. 只在 r9：渠道 14993 -> 禁用 + 批量拒绝 2.00（不看金额；排在网红后面、其余规则前面）
    if is_r9_site(site, r9_cfg):
        if row.channel is None:
            return _leave("R9_CHANNEL_UNREADABLE", "r9 没读到「渠道」列，认不出 14993，拿不准，留")
        if is_r9_ban_channel(row):
            if ban_reject_enabled:
                return Decision(REJECT, "R9_CH_14993_BAN_REJECT",
                                "r9 渠道 14993：先禁用账号，再按 2.00 批量拒绝（不看金额）", ACTION_BAN_REJECT)
            return _leave("R9_CH_14993_PENDING_BAN", "r9 渠道 14993 待禁用（脚本还没校准）")

    # 0n. 净亏放行（所有站点；2026-12-12）：200 < 本次提现 <= 20000 且 总充值>0 且 本次提现+提现后余额+总提现 <= 总充值x1.3 -> 直接通过。
    #     排在 黑名单/网红/10倍/分笔4倍/r9 14993 后面，提现>=350 前面。护栏（任何一个不满足就不放行，照原规则往下走）：
    #     账号没禁用、不在扣住组、同IP<=3 且 同设备<=2 且 同CPF<=2（都读到）、今日充值读到、不是 今日70/110且2次（次数读不到也不放）。
    if (is_net_loss_row(row, net_cfg) and not is_disabled(row) and not held
            and row.ip is not None and row.device is not None and row.cpf is not None
            and row.ip <= 3 and row.device <= 2 and row.cpf <= 2
            and row.deposit_today is not None
            and not (row.deposit_today in TODAY_DEPOSIT_LEAVE
                     and (row.deposit_count is None or row.deposit_count == TODAY_DEPOSIT_LEAVE_COUNT))):
        lo, hi, mm = net_loss_setting(net_cfg)
        tot = row.amount + row.balance_after + row.total_withdraw
        return _pass(NET_CODE_APPROVE,
                     f"净亏放行（本次提现 {row.amount} 在 {lo}–{hi}，本次提现+提现后余额+总提现 = {tot} <= 总充值 {row.total_deposit}x{mm}）")

    # 1. 提现 >= 350（排在禁用前面：手册「只有 提现>=350 和 今日70/110且2次 的不动」）
    if row.amount is None:
        return _leave("MISSING_AMOUNT", "提现金额读不到，拿不准，留")
    if row.amount >= AMOUNT_LEAVE:
        return _leave("LEAVE_AMOUNT_350", f"提现 {row.amount} >= 350，留给用户")

    # 2. 今日充值 正好 70/110 且 今日充值次数 正好 2（排在禁用前面）
    #    次数读不到：只有今日充值正好是 70/110 时才留并在报告里说明；其他金额照常审（用户 12-03 确认）。
    #    今日充值本身读不到：拿不准，留。
    if row.deposit_today is None:
        return _leave("MISSING_TODAY_DEPOSIT", "今日充值读不到，拿不准，留")
    if row.deposit_today in TODAY_DEPOSIT_LEAVE and row.deposit_count is None:
        return _leave("MISSING_TODAY_COUNT_70_110", "今日充值 70/110 但今日充值次数读不到，先留，报告里说明")
    if row.deposit_today in TODAY_DEPOSIT_LEAVE and row.deposit_count == TODAY_DEPOSIT_LEAVE_COUNT:
        return _leave("LEAVE_TODAY_70_110_X2", f"今日充值 {row.deposit_today} 且今日充值次数 2，留给用户")

    # 3. 禁用：驳回 2.00
    if is_disabled(row):
        return _reject("DISABLED", "账号禁用，按 2.00 驳回")

    # 3b. 提现后余额 > 60（禁用已在上面先驳回）
    if row.balance_after is None:
        return _leave("MISSING_BALANCE", "提现后余额读不到，拿不准，留")
    if row.balance_after > BALANCE_LEAVE:
        return _leave("LEAVE_BALANCE_60", f"提现后余额 {row.balance_after} > 60，留给用户")

    # 4. 扣住组
    if held:
        return _leave("HOLD_GROUP", "扣住组（同站 >=4 笔今日充值相同、下注相差 1% 内），留")

    # 5. 硬驳回 / 留单区间要看关联数
    if row.ip is None or row.device is None or row.cpf is None:
        return _leave("MISSING_ASSOC", "同IP/同设备/同CPF 读不到（显示 -），拿不准，留")
    if row.ip >= IP_HARD or row.device > DEVICE_HARD or row.cpf > CPF_HARD:
        return _reject("HARD_ASSOC", f"关联数超线 同IP{row.ip} 同设备{row.device} 同CPF{row.cpf}，硬驳回")

    in_band = (
        IP_BAND[0] <= row.ip <= IP_BAND[1]
        or row.cpf == CPF_BAND_EXACT
        or DEVICE_BAND[0] <= row.device <= DEVICE_BAND[1]
    )

    base = _base_verdict(row)
    if base.verdict == LEAVE:
        return base
    if in_band:
        # 6. 留单区间：规则判驳回 -> 驳回；规则能通过 -> 留
        if base.verdict == REJECT:
            return _reject(base.code, f"留单区间(同IP{row.ip} 同设备{row.device} 同CPF{row.cpf})，规则判驳回：{base.reason}")
        return _leave("LEAVE_BAND_WOULD_PASS",
                      f"留单区间(同IP{row.ip} 同设备{row.device} 同CPF{row.cpf})，规则能通过，留给用户：{base.reason}")

    # 能走通过的单必须：同IP<=3，同设备<=2，同CPF<=2（到这里一定满足：其余都已被硬驳回/留单区间接住）
    if base.verdict == PASS and not (row.ip <= 3 and row.device <= 2 and row.cpf <= 2):
        return _leave("ASSOC_NOT_CLEAN", "关联数不满足 同IP<=3/同设备<=2/同CPF<=2，拿不准，留")
    return base


def judge_site(rows: Sequence[Row], ignore_zero_deposit_in_hold_group: bool = False,
               site: str = "", ban_reject_enabled: bool = False,
               kill_cfg: Optional[Dict[str, Any]] = None,
               r9_cfg: Optional[Dict[str, Any]] = None,
               split_cfg: Optional[Dict[str, Any]] = None,
               tenx_cfg: Optional[Dict[str, Any]] = None,
               net_cfg: Optional[Dict[str, Any]] = None) -> List[Decision]:
    """判断一个站读到的全部行（先算扣住组，再逐行判断）。返回和 rows 同样顺序的 Decision 列表。"""
    held = find_hold_group(rows, ignore_zero_deposit=ignore_zero_deposit_in_hold_group)
    return [judge_row(r, held=(i in held), site=site, ban_reject_enabled=ban_reject_enabled, kill_cfg=kill_cfg,
                                r9_cfg=r9_cfg, split_cfg=split_cfg,
                      tenx_cfg=tenx_cfg, net_cfg=net_cfg)
            for i, r in enumerate(rows)]


def tally(rows: Sequence[Row], decisions: Sequence[Decision]) -> Dict[str, int]:
    """统计：通过 / 驳回 / 留 / 其中 >=350 的留单。"""
    out = {PASS: 0, REJECT: 0, LEAVE: 0, "over350": 0}
    for r, d in zip(rows, decisions):
        out[d.verdict] += 1
        if d.verdict == LEAVE and over_350(r):
            out["over350"] += 1
    return out
