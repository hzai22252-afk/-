# -*- coding: utf-8 -*-
"""
rules.py —— s7p 提现订单（待提现）审核规则。纯函数，不碰浏览器，方便单元测试。

S = 出款金额 + 总提现 + 提现后余额（下面叫「加起来」）。从上往下，碰上第一条就按那条办：
  网红（20261212c，最高优先级）备注 / 账号状态 / 标签 / 用户类型 任一含「网红」-> 一律不动、留给你
     （只在「不是待提现」之后判断，排在规则 1 前面）
  1  账号状态 = 锁定                         -> 没收（不看金额，空总代也没收）
     （20261212c：账号状态里【带】「锁定」也算已锁定，如「锁定 黑名单 个人」「锁定 个人」；
       「未锁定」「已解锁」「非锁定」这类否定词不算。
       没锁定但带「黑名单」的，如「启用 黑名单 个人」「黑名单」，也直接没收。
       只要带「封号」（如「封号」「封号 黑名单」）一律不碰、留给你。都不管金额、空总代也没收）
  10倍（20261212b）启用账号、四个数都读到、总充值 > 0，
     且 S >= 总充值 x 10（含刚好 10 倍）-> 锁定（紧跟规则 1，不管金额多大、总提现是不是 0）
  2  总代 为空（没锁定）：总充值 <= 80 且 提现后余额 > 40 -> 锁定；其他 -> 不碰（只计数）
     （20261212a：空总代如果是启用账号，先看下面的 2.5 / 分笔4倍 / 固定100，命中也锁定）
  2.5（20261212a）30 <= 总充值 <= 200、已回本（总提现 >= 总充值），
     且 本次出款 >= 总充值 x 2.5 或 提现后余额 >= 总充值 x 2.5 -> 锁定（排在规则 3 前面）
  分笔4倍（20261212a）30 <= 总充值 <= 200、分笔提款（总提现 > 0），
     且 S >= 总充值 x 4 -> 锁定（排在规则 3 前面）
  固定100（20261212b）总充值 正好 = 100、总提现 正好 = 0（没提过款），
     且 本次出款 >= 总充值 x 2.5（即 >= 250，含 250）-> 锁定（排在规则 3 前面）
  净亏放行（20261212b）200 < 本次出款 <= 20000，四个数都读到，总充值 > 0，且 S <= 总充值 x 1.3（含刚好 1.3 倍）
     -> 通过（排在所有锁定规则后面、规则 3 前面；没命中的照旧「出款 > 200 留给你」）
  3  出款金额 > 200                           -> 留给你
  4  设备 是 PC（20261212c 改，原来 PC <= 80 锁定、> 80 留给你）：
     总充值 正好 10 / 20 / 30 / 50 -> 锁定（直接锁，排在出款 > 200 留给你前面）；
     其他 总充值 <= 80（含 80，或充值读不到）-> 留给你；
     总充值 > 80 -> 不拦，继续按后面的规则判断
  5  同设备数 >= 3                            -> 锁定
  6  总充值 <= 80 且 提现后余额 > 40          -> 锁定
     （20261212b：规则 6 移到规则 3 前面，出款 > 200 的也锁；空总代另按规则 2 同样处理）
  7  S < 总充值                               -> 通过
  8  总充值 <= 40（新用户）：S <= 4 倍 通过，否则留给你
  9  备注含「首次出款」且 总充值 > 40：S <= 1.5 倍 通过，否则留给你
  10 备注不含「首次出款」且 总充值 > 40：S <= 2 倍 通过，否则留给你
同IP数 不看。所有阈值都在 config.json 的 rules 里，可以改。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

# 动作
CONFISCATE = "没收"
LOCK = "锁定"
PASS = "通过"
LEAVE = "留给你"
SKIP_BLANK_AGENT = "空总代不碰"
NOT_PENDING = "非待提现"

ACTION_KINDS = (LOCK, CONFISCATE, PASS)     # 会真的点批量按钮的三种，顺序就是提交顺序（20261212c：先锁定、再没收、最后通过）

DEFAULT_RULES: Dict[str, Any] = {
    "max_payout": 200,                 # 3：出款金额 > 这个数 留给你
    "pc_device_keywords": ["PC"],      # 4：设备 一栏按 - 空格 / 拆开后，有一段等于这些词（不分大小写）就算 PC
    "mobile_device_keywords": ["Android", "iOS"],  # 设备 既不是 PC 也不是这些（认不出）-> 留给你
    "pc_lock_max_recharge": 80,        # 4：20261212c 起 PC 端 总充值 <= 这个数 留给你（原来是锁定）；> 这个数 不拦
    "pc_exact_recharge_lock_amounts": [10, 20, 30, 50],  # 20261212c：PC 端 总充值 正好是这些数 -> 锁定（空列表关闭）
    "same_device_lock_min": 3,         # 5：同设备数 >= 这个数 锁定
    "low_recharge_max": 80,            # 6：总充值 <= 这个数 ...
    "low_recharge_balance_over": 40,   # 6：... 且 提现后余额 > 这个数 锁定
    "new_user_max_recharge": 40,       # 8：总充值 <= 这个数 算新用户
    "new_user_multiple": 4,            # 8：新用户 S <= 充值 x 4 通过
    "first_payout_keyword": "首次出款",  # 9/10：备注里的关键字
    "first_payout_multiple": 1.5,      # 9：首次出款 S <= 充值 x 1.5 通过
    "old_user_multiple": 2,            # 10：老用户 S <= 充值 x 2 通过
    "locked_status_text": "锁定",       # 1：账号状态 是这个字就没收
    "normal_status_texts": ["启用"],     # 账号状态 既不是锁定、也不在这个名单里（比如 封号）-> 留给你
    "locked_status_negations": ["未锁定", "已解锁", "非锁定"],  # 20261212c：带这些词的「锁定」不算已锁定
    "blacklist_status_text": "黑名单",   # 20261212c：账号状态带「黑名单」且没带「封号」-> 规则 1 直接没收
    "banned_status_text": "封号",        # 20261212c：账号状态带「封号」-> 不碰、留给你（优先于锁定/黑名单）
    "pending_status_text": "待提现",
    "recouped_lock_min_recharge": 30,   # 20261212a 2.5 / 分笔4倍：总充值 >= 这个数
    "recouped_lock_max_recharge": 200,  # 20261212a 2.5 / 分笔4倍：总充值 <= 这个数（<= 0 两条都关闭）
    "recouped_lock_multiple": 2.5,      # 20261212a 2.5：本次出款 或 提现后余额 >= 总充值 x 这个倍数 锁定（<= 0 关闭）
    "split_withdraw_lock_multiple": 4,  # 20261212a 分笔4倍：总提现 > 0 且 S >= 总充值 x 这个倍数 锁定（<= 0 关闭）
    "exact_recharge_zero_wd_lock_amount": 100,    # 20261212b 固定100：总充值 正好 = 这个数（<= 0 关闭）
    "exact_recharge_zero_wd_lock_multiple": 2.5,  # 20261212b 固定100：总提现 = 0 且 本次出款 >= 总充值 x 这个倍数 锁定（<= 0 关闭）
    # 20261212b 10倍锁定：总充值 > 0 且 出款+余额+总提现 >= 总充值 x multiple -> 锁定（enabled=false 或 multiple<=0 关闭）
    "ten_x_lock_rule": {"enabled": True, "multiple": 10},
    # 20261212b 净亏放行：min_payout < 本次出款 <= max_payout 且 总充值 > 0 且 出款+余额+总提现 <= 总充值 x max_multiple(1.3，含刚好) -> 通过
    # （enabled=false 或 max_multiple<=0 关闭）
    "net_loss_pass_rule": {"enabled": True, "min_payout": 200, "max_payout": 20000, "max_multiple": 1.3},
}


@dataclass
class Row:
    wid: str                 # 提现订单 id（勾选框的 value）
    uid: str
    agent: str = ""          # 总代
    account_status: str = ""
    payout: Optional[Decimal] = None        # 出款金额
    recharge: Optional[Decimal] = None      # 总充值
    withdrawn: Optional[Decimal] = None     # 总提现
    balance: Optional[Decimal] = None       # 提现后余额
    device: str = ""
    same_device: Optional[Decimal] = None   # 同设备数
    status: str = ""
    remark: str = ""
    channel: str = ""
    raw: Dict[str, str] = field(default_factory=dict)
    tags: str = ""           # 20261212c：可选列「标签」「用户类型」的文字合在一起（没有这些列就是空）


@dataclass
class Decision:
    action: str
    rule: str
    reason: str


def to_dec(text: Any) -> Optional[Decimal]:
    if text is None:
        return None
    if isinstance(text, Decimal):
        return text
    if isinstance(text, (int, float)):
        return Decimal(str(text))
    s = str(text).strip().replace(",", "").replace("，", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m or s in ("", "-"):
        return None
    try:
        return Decimal(m.group(0))
    except InvalidOperation:
        return None


def merge_rules(cfg_rules: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    r = dict(DEFAULT_RULES)
    for k, v in (cfg_rules or {}).items():
        if not k.startswith("_"):
            r[k] = v
    return r


def is_pc(device: str, keywords: List[str]) -> bool:
    parts = [p for p in re.split(r"[-_/\s()（）]+", (device or "").strip().upper()) if p]
    kws = {str(k).strip().upper() for k in keywords if str(k).strip()}
    return any(p in kws for p in parts)


def fmt(d: Optional[Decimal]) -> str:
    if d is None:
        return "?"
    s = format(d.normalize(), "f")
    return s


def _num(R: Dict[str, Any], k: str) -> Optional[Decimal]:
    try:
        return Decimal(str(R.get(k)))
    except (InvalidOperation, ValueError):
        return None


def _sub_rule(R: Dict[str, Any], key: str) -> Dict[str, Any]:
    """config 里的 dict 型规则：缺省键用默认值补；写成别的类型（比如手滑写成 false）当关闭。"""
    base = dict(DEFAULT_RULES[key])
    v = R.get(key)
    if v is None:
        return base
    if isinstance(v, dict):
        base.update({k: x for k, x in v.items() if not str(k).startswith("_")})
        return base
    base["enabled"] = False
    return base


def _truthy(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() not in ("", "0", "false", "no", "off", "关", "否")
    return bool(v)


def ten_x_lock(row: Row, R: Dict[str, Any]) -> Optional[Decision]:
    """20261212b：总充值 > 0，且 本次出款 + 提现后余额 + 总提现 >= 总充值 x 10（含刚好 10 倍）-> 锁定。
    四个数缺任何一个不触发。不看金额大小、不看总提现是不是 0。没命中返回 None。"""
    rec, wd, pay, bal = row.recharge, row.withdrawn, row.payout, row.balance
    if rec is None or wd is None or pay is None or bal is None:
        return None
    cfg = _sub_rule(R, "ten_x_lock_rule")
    if not _truthy(cfg.get("enabled")):
        return None
    try:
        mult = Decimal(str(cfg.get("multiple")))
    except (InvalidOperation, ValueError):
        return None
    if mult <= 0 or rec <= 0:
        return None
    s = pay + bal + wd
    lim = rec * mult
    if s >= lim:
        return Decision(LOCK, "10倍", f"总充值 {fmt(rec)}，出款 {fmt(pay)} + 余额 {fmt(bal)} + 已提 {fmt(wd)} = {fmt(s)} "
                                      f">= 充值x{fmt(mult)}={fmt(lim)} -> 锁定")
    return None


def net_loss_pass(row: Row, R: Dict[str, Any]) -> Optional[Decision]:
    """20261212b：min_payout(200) < 本次出款 <= max_payout(20000)，总充值 > 0，
    且 出款 + 余额 + 总提现 <= 总充值 x max_multiple（1.3，含刚好 1.3 倍）-> 通过。
    四个数缺任何一个不放行。没命中返回 None。"""
    rec, wd, pay, bal = row.recharge, row.withdrawn, row.payout, row.balance
    if rec is None or wd is None or pay is None or bal is None:
        return None
    cfg = _sub_rule(R, "net_loss_pass_rule")
    if not _truthy(cfg.get("enabled")):
        return None
    try:
        lo = Decimal(str(cfg.get("min_payout")))
        hi = Decimal(str(cfg.get("max_payout")))
        mult = Decimal(str(cfg.get("max_multiple")))
    except (InvalidOperation, ValueError):
        return None
    if mult <= 0 or rec <= 0:
        return None
    if not (lo < pay <= hi):
        return None
    s = pay + bal + wd
    lim = rec * mult
    if s <= lim:
        return Decision(PASS, "净亏放行", f"出款 {fmt(pay)}（{fmt(lo)}~{fmt(hi)}），出款 {fmt(pay)} + 余额 {fmt(bal)} + "
                                          f"已提 {fmt(wd)} = {fmt(s)} <= 总充值 {fmt(rec)} x{fmt(mult)} = {fmt(lim)} -> 通过")
    return None


def exact_recharge_zero_wd_lock(row: Row, R: Dict[str, Any]) -> Optional[Decision]:
    """20261212b：总充值 正好 = 100、总提现 正好 = 0、本次出款 >= 总充值 x 2.5（>= 250，含 250）-> 锁定。
    没命中返回 None。充值 / 已提 / 出款 读不出也不命中（不看余额）。"""
    rec, wd, pay = row.recharge, row.withdrawn, row.payout
    if rec is None or wd is None or pay is None:
        return None
    amt = _num(R, "exact_recharge_zero_wd_lock_amount")
    mult = _num(R, "exact_recharge_zero_wd_lock_multiple")
    if amt is None or mult is None or amt <= 0 or mult <= 0:
        return None
    if rec != amt or wd != 0:
        return None
    lim = amt * mult
    if pay >= lim:
        return Decision(LOCK, "固定100", f"充值 {fmt(rec)} 正好 = {fmt(amt)}，已提 {fmt(wd)} = 0（没提过款），"
                                        f"本次出款 {fmt(pay)} >= 充值x{fmt(mult)}={fmt(lim)} -> 锁定")
    return None


def small_recharge_lock(row: Row, R: Dict[str, Any]) -> Optional[Decision]:
    """20261212a：总充值 30~200 的小额「已回本高倍出款/高余额」和「分笔提款总计 >= 4 倍」-> 锁定。
    20261212b：再加上「固定100」（总充值正好 100、总提现 0、本次出款 >= 2.5 倍）-> 锁定。
    没命中返回 None。数字不全也不命中。"""
    hit = exact_recharge_zero_wd_lock(row, R)
    if hit is not None:
        return hit
    rec, wd, pay, bal = row.recharge, row.withdrawn, row.payout, row.balance
    if rec is None or wd is None or pay is None or bal is None:
        return None
    lo = _num(R, "recouped_lock_min_recharge")
    hi = _num(R, "recouped_lock_max_recharge")
    if lo is None or hi is None or hi <= 0:
        return None
    if not (lo <= rec <= hi):
        return None
    mult = _num(R, "recouped_lock_multiple")
    if mult is not None and mult > 0 and wd >= rec:
        lim = rec * mult
        hits = []
        if pay >= lim:
            hits.append(f"本次出款 {fmt(pay)}")
        if bal >= lim:
            hits.append(f"提现后余额 {fmt(bal)}")
        if hits:
            return Decision(LOCK, "2.5", f"充值 {fmt(rec)}（{fmt(lo)}~{fmt(hi)}），已提 {fmt(wd)} >= 充值已回本，"
                                        f"{'、'.join(hits)} >= 充值x{fmt(mult)}={fmt(lim)} -> 锁定")
    smult = _num(R, "split_withdraw_lock_multiple")
    if smult is not None and smult > 0 and wd > 0:
        s = wd + pay + bal
        slim = rec * smult
        if s >= slim:
            return Decision(LOCK, "分笔4倍", f"充值 {fmt(rec)}（{fmt(lo)}~{fmt(hi)}），分笔提款（已提 {fmt(wd)} > 0），"
                                           f"总计 {fmt(s)}（已提 {fmt(wd)} + 出款 {fmt(pay)} + 余额 {fmt(bal)}）"
                                           f">= 充值x{fmt(smult)}={fmt(slim)} -> 锁定")
    return None


def status_is_locked(acct: str, R: Dict[str, Any]) -> bool:
    """20261212c：账号状态带「锁定」就算已锁定（「锁定」「锁定 黑名单 个人」「锁定 个人」）；
    先去掉「未锁定」「已解锁」「非锁定」这类否定词再判断。"""
    s = (acct or "").strip()
    for neg in R.get("locked_status_negations") or []:
        if neg:
            s = s.replace(str(neg), " ")
    kw = str(R.get("locked_status_text") or "锁定")
    return kw in s


def status_confiscate_reason(acct: str, R: Dict[str, Any]) -> Optional[str]:
    """20261212c：规则 1 扩展。带「封号」-> 不没收（返回 None，后面留给你）；
    带「锁定」（非否定）或带「黑名单」-> 返回没收原因。"""
    s = (acct or "").strip()
    banned = str(R.get("banned_status_text") or "")
    if banned and banned in s:
        return None
    if s == R["locked_status_text"]:
        return "账号已锁定 -> 没收"
    if status_is_locked(s, R):
        return f"账号状态「{s}」带「锁定」-> 没收"
    blk = str(R.get("blacklist_status_text") or "")
    if blk and blk in s:
        return f"账号状态「{s}」带「黑名单」-> 没收"
    return None


def pc_exact_amount(rec: Optional[Decimal], R: Dict[str, Any]) -> bool:
    """20261212c：总充值 正好是 10 / 20 / 30 / 50（可配置）。"""
    if rec is None:
        return False
    for a in R.get("pc_exact_recharge_lock_amounts") or []:
        try:
            if rec == Decimal(str(a)):
                return True
        except InvalidOperation:
            continue
    return False


def pc_exact_recharge_lock(row: Row, R: Dict[str, Any]) -> Optional[Decision]:
    """20261212c：PC 端 且 总充值 正好 10 / 20 / 30 / 50 -> 锁定。"""
    if is_pc(row.device, R["pc_device_keywords"]) and pc_exact_amount(row.recharge, R):
        return Decision(LOCK, "4", f"PC 端，充值正好 {fmt(row.recharge)} -> 锁定")
    return None


def decide(row: Row, cfg_rules: Optional[Dict[str, Any]] = None) -> Decision:
    R = merge_rules(cfg_rules)
    D = lambda k: Decimal(str(R[k]))     # noqa: E731

    if (row.status or "").strip() != R["pending_status_text"]:
        return Decision(NOT_PENDING, "0", f"状态是「{row.status}」，不是待提现，不碰")

    # 网红（20261212c）：最高优先级，一律不动、留给你
    for label, text in (("备注", row.remark), ("账号状态", row.account_status), ("标签/用户类型", getattr(row, "tags", ""))):
        if "网红" in (text or ""):
            return Decision(LEAVE, "0", f"{label}含「网红」-> 一律不动，留给你")

    acct = (row.account_status or "").strip()
    # 1 锁定 -> 没收（20261212c：带「锁定」的复合状态、带「黑名单」且没带「封号」的状态，也直接没收）
    why = status_confiscate_reason(acct, R)
    if why is not None:
        return Decision(CONFISCATE, "1", why)
    # 10倍（20261212b）：紧跟规则 1，启用账号 出款+余额+总提现 >= 总充值 x 10 -> 锁定（不管金额、不管总代空不空）
    if acct in R["normal_status_texts"]:
        hit = ten_x_lock(row, R)
        if hit is not None:
            if not (row.agent or "").strip():
                return Decision(LOCK, hit.rule, "空总代，" + hit.reason)
            return hit
    # 2 空总代：总充值 <= 80 且 余额 > 40 -> 锁定（2026-12-10 用户加）；其他 -> 不碰
    if not (row.agent or "").strip():
        # 20261212a/b：空总代的启用账号，命中 2.5 / 分笔4倍 / 固定100 也锁定
        if acct in R["normal_status_texts"]:
            hit = small_recharge_lock(row, R)
            if hit is not None:
                return Decision(LOCK, hit.rule, "空总代，" + hit.reason)
        if (acct in R["normal_status_texts"] and row.recharge is not None and row.balance is not None
                and row.recharge <= D("low_recharge_max") and row.balance > D("low_recharge_balance_over")):
            return Decision(LOCK, "2", f"空总代，充值 {fmt(row.recharge)} <= {R['low_recharge_max']} 且余额 {fmt(row.balance)} > {R['low_recharge_balance_over']} -> 锁定")
        return Decision(SKIP_BLANK_AGENT, "2", "空总代，不碰")
    if acct not in R["normal_status_texts"]:
        return Decision(LEAVE, "账号状态", f"账号状态是「{acct or '空'}」，没有规则管")

    # 4 PC 正好 10/20/30/50（20261212c）：直接锁定，排在读数检查和出款 > 200 前面
    hit = pc_exact_recharge_lock(row, R)
    if hit is not None:
        return hit

    need = {"出款金额": row.payout, "总充值": row.recharge, "总提现": row.withdrawn, "提现后余额": row.balance}
    missing = [k for k, v in need.items() if v is None]
    if missing:
        return Decision(LEAVE, "读数", "读不出数字：" + "、".join(missing))
    pay, rec, wd, bal = row.payout, row.recharge, row.withdrawn, row.balance
    s = pay + wd + bal
    s_txt = f"加起来 {fmt(s)}"

    # 20261212a 2.5 已回本高倍 / 分笔4倍，20261212b 固定100（都在规则 3 前面）
    hit = small_recharge_lock(row, R)
    if hit is not None:
        return hit

    # 6 低充值高余额（20261212b 起移到规则 3 前面：出款 > 200 的也锁）
    if rec <= D("low_recharge_max") and bal > D("low_recharge_balance_over"):
        return Decision(LOCK, "6", f"充值 {fmt(rec)} <= {R['low_recharge_max']} 且余额 {fmt(bal)} > {R['low_recharge_balance_over']} -> 锁定")
    # 净亏放行（20261212b）：200 < 出款 <= 20000 且 总充值 > 出款+余额+总提现 -> 通过。
    # 排在所有锁定规则后面：先把规则 4（PC 低充值）、5（同设备）会锁的挑出来锁，不放行。
    npass = net_loss_pass(row, R)
    if npass is not None:
        if (is_pc(row.device, R["pc_device_keywords"]) and rec <= D("pc_lock_max_recharge")
                and not pc_exact_amount(rec, R)):
            # 20261212c：PC 低充值 由锁定改为留给你
            return Decision(LEAVE, "4", f"PC 端，充值 {fmt(rec)} <= {R['pc_lock_max_recharge']} -> 留给你")
        if row.same_device is None:
            return Decision(LEAVE, "读数", "读不出数字：同设备数")
        if row.same_device >= D("same_device_lock_min"):
            return Decision(LOCK, "5", f"同设备数 {fmt(row.same_device)} >= {R['same_device_lock_min']} -> 锁定")
        return npass
    # 3 出款 > 200
    if pay > D("max_payout"):
        return Decision(LEAVE, "3", f"出款 {fmt(pay)} 超过 {R['max_payout']}")
    # 4 PC
    pc = is_pc(row.device, R["pc_device_keywords"])
    # 4 PC（20261212c）：PC 且 总充值 <= 80 -> 留给你；PC 且 总充值 > 80 -> 不拦，继续往下按正常规则判断
    if pc and rec <= D("pc_lock_max_recharge"):
        return Decision(LEAVE, "4", f"PC 端，充值 {fmt(rec)} <= {R['pc_lock_max_recharge']} -> 留给你")
    if not pc and not is_pc(row.device, R.get("mobile_device_keywords", [])):
        return Decision(LEAVE, "设备", f"设备「{row.device or '空'}」认不出是手机还是 PC")
    # 5 同设备数
    if row.same_device is None:
        return Decision(LEAVE, "读数", "读不出数字：同设备数")
    if row.same_device >= D("same_device_lock_min"):
        return Decision(LOCK, "5", f"同设备数 {fmt(row.same_device)} >= {R['same_device_lock_min']} -> 锁定")
    # 7 S < 总充值
    if s < rec:
        return Decision(PASS, "7", f"{s_txt} < 充值 {fmt(rec)} -> 通过")
    # 8 新用户
    if rec <= D("new_user_max_recharge"):
        lim = rec * D("new_user_multiple")
        if s <= lim:
            return Decision(PASS, "8", f"新用户 {s_txt} <= 充值x{R['new_user_multiple']}={fmt(lim)} -> 通过")
        return Decision(LEAVE, "8", f"新用户 充值 {fmt(rec)}，{s_txt} 超过 {R['new_user_multiple']} 倍（{fmt(lim)}）")
    # 9 首次出款
    kw = R["first_payout_keyword"]
    if kw and kw in (row.remark or ""):
        lim = rec * D("first_payout_multiple")
        if s <= lim:
            return Decision(PASS, "9", f"首次出款 {s_txt} <= 充值x{R['first_payout_multiple']}={fmt(lim)} -> 通过")
        return Decision(LEAVE, "9", f"首次出款 充值 {fmt(rec)}，{s_txt} 超过 {R['first_payout_multiple']} 倍（{fmt(lim)}）")
    # 10 老用户
    lim = rec * D("old_user_multiple")
    if s <= lim:
        return Decision(PASS, "10", f"老用户 {s_txt} <= 充值x{R['old_user_multiple']}={fmt(lim)} -> 通过")
    return Decision(LEAVE, "10", f"老用户 充值 {fmt(rec)}，{s_txt} 超过 {R['old_user_multiple']} 倍（{fmt(lim)}）")
