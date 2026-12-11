# -*- coding: utf-8 -*-
"""
rules.py —— s7p 提现订单（待提现）审核规则。纯函数，不碰浏览器，方便单元测试。

S = 出款金额 + 总提现 + 提现后余额（下面叫「加起来」）。从上往下，碰上第一条就按那条办：
  1  账号状态 = 锁定                         -> 没收（不看金额，空总代也没收）
  2  总代 为空（没锁定）：总充值 <= 80 且 提现后余额 > 40 -> 锁定；其他 -> 不碰（只计数）
  3  出款金额 > 200                           -> 留给你
  4  设备 是 PC：总充值 <= 80 锁定；> 80 留给你
  5  同设备数 >= 3                            -> 锁定
  6  总充值 <= 80 且 提现后余额 > 40          -> 锁定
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

ACTION_KINDS = (CONFISCATE, LOCK, PASS)     # 会真的点批量按钮的三种，顺序就是提交顺序

DEFAULT_RULES: Dict[str, Any] = {
    "max_payout": 200,                 # 3：出款金额 > 这个数 留给你
    "pc_device_keywords": ["PC"],      # 4：设备 一栏按 - 空格 / 拆开后，有一段等于这些词（不分大小写）就算 PC
    "mobile_device_keywords": ["Android", "iOS"],  # 设备 既不是 PC 也不是这些（认不出）-> 留给你
    "pc_lock_max_recharge": 80,        # 4：PC 端 总充值 <= 这个数 锁定，> 留给你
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
    "pending_status_text": "待提现",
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


def decide(row: Row, cfg_rules: Optional[Dict[str, Any]] = None) -> Decision:
    R = merge_rules(cfg_rules)
    D = lambda k: Decimal(str(R[k]))     # noqa: E731

    if (row.status or "").strip() != R["pending_status_text"]:
        return Decision(NOT_PENDING, "0", f"状态是「{row.status}」，不是待提现，不碰")

    acct = (row.account_status or "").strip()
    # 1 锁定 -> 没收
    if acct == R["locked_status_text"]:
        return Decision(CONFISCATE, "1", "账号已锁定 -> 没收")
    # 2 空总代：总充值 <= 80 且 余额 > 40 -> 锁定（2026-12-10 用户加）；其他 -> 不碰
    if not (row.agent or "").strip():
        if (acct in R["normal_status_texts"] and row.recharge is not None and row.balance is not None
                and row.recharge <= D("low_recharge_max") and row.balance > D("low_recharge_balance_over")):
            return Decision(LOCK, "2", f"空总代，充值 {fmt(row.recharge)} <= {R['low_recharge_max']} 且余额 {fmt(row.balance)} > {R['low_recharge_balance_over']} -> 锁定")
        return Decision(SKIP_BLANK_AGENT, "2", "空总代，不碰")
    if acct not in R["normal_status_texts"]:
        return Decision(LEAVE, "账号状态", f"账号状态是「{acct or '空'}」，没有规则管")

    need = {"出款金额": row.payout, "总充值": row.recharge, "总提现": row.withdrawn, "提现后余额": row.balance}
    missing = [k for k, v in need.items() if v is None]
    if missing:
        return Decision(LEAVE, "读数", "读不出数字：" + "、".join(missing))
    pay, rec, wd, bal = row.payout, row.recharge, row.withdrawn, row.balance
    s = pay + wd + bal
    s_txt = f"加起来 {fmt(s)}"

    # 3 出款 > 200
    if pay > D("max_payout"):
        return Decision(LEAVE, "3", f"出款 {fmt(pay)} 超过 {R['max_payout']}")
    # 4 PC
    if is_pc(row.device, R["pc_device_keywords"]):
        if rec <= D("pc_lock_max_recharge"):
            return Decision(LOCK, "4", f"PC 端，充值 {fmt(rec)} <= {R['pc_lock_max_recharge']} -> 锁定")
        return Decision(LEAVE, "4", f"PC 端，充值 {fmt(rec)} 超过 {R['pc_lock_max_recharge']}")
    if not is_pc(row.device, R.get("mobile_device_keywords", [])):
        return Decision(LEAVE, "设备", f"设备「{row.device or '空'}」认不出是手机还是 PC")
    # 5 同设备数
    if row.same_device is None:
        return Decision(LEAVE, "读数", "读不出数字：同设备数")
    if row.same_device >= D("same_device_lock_min"):
        return Decision(LOCK, "5", f"同设备数 {fmt(row.same_device)} >= {R['same_device_lock_min']} -> 锁定")
    # 6 低充值高余额
    if rec <= D("low_recharge_max") and bal > D("low_recharge_balance_over"):
        return Decision(LOCK, "6", f"充值 {fmt(rec)} <= {R['low_recharge_max']} 且余额 {fmt(bal)} > {R['low_recharge_balance_over']} -> 锁定")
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
