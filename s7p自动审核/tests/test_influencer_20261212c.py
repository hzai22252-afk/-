# -*- coding: utf-8 -*-
"""20261212c：备注 / 账号状态 / 标签 / 用户类型 任一含「网红」-> 最高优先级，一律不动、留给你。
全部假数据，不连网站。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import rules  # noqa: E402
import s7p_review as m  # noqa: E402
from rules import Row, decide, LEAVE, PASS, NOT_PENDING  # noqa: E402


def R(pay, rec, wd, bal, *, agent="T9-111", acct="启用", device="Android-PWA", same=1, remark="", tags="",
      status="待提现"):
    r = Row(wid="w1", uid="1", agent=agent, account_status=acct, payout=rules.to_dec(pay),
            recharge=rules.to_dec(rec), withdrawn=rules.to_dec(wd), balance=rules.to_dec(bal), device=device,
            same_device=rules.to_dec(same), status=status, remark=remark)
    r.tags = tags
    return r


CASES = {
    "locked": R(25, 2090, 2133, 0.18, acct="锁定"),
    "locked_compound": R(25, 2090, 2133, 0.18, acct="锁定 黑名单 个人"),
    "blacklist": R(50, 100, 0, 0, acct="启用 黑名单 个人"),
    "blank_agent": R(20, 100, 0, 0, agent=""),
    "pc_10": R(5, 10, 0, 0, device="PC"),
    "ten_x": R(20, 507, 0, 5100),
    "split4": R(20, 30, 123, 55),
    "normal_pass": R(20, 10, 0, 0.38),
}


class Influencer(unittest.TestCase):
    def test_baseline_cases_not_leave_or_as_expected(self):
        self.assertEqual(decide(CASES["normal_pass"]).action, PASS)

    def test_remark_influencer_always_leave(self):
        for name, base in CASES.items():
            r = R(base.payout, base.recharge, base.withdrawn, base.balance, agent=base.agent,
                  acct=base.account_status, device=base.device, remark="网红账号")
            d = decide(r)
            self.assertEqual((d.action, d.rule), (LEAVE, "0"), name)

    def test_account_status_influencer_always_leave(self):
        for acct in ("网红", "启用 网红", "锁定 网红", "网红 黑名单"):
            for name, base in CASES.items():
                r = R(base.payout, base.recharge, base.withdrawn, base.balance, agent=base.agent,
                      acct=acct, device=base.device)
                self.assertEqual(decide(r).action, LEAVE, (acct, name))

    def test_tags_influencer_leave(self):
        r = R(20, 10, 0, 0.38, tags="网红")
        self.assertEqual((decide(r).action, decide(r).rule), (LEAVE, "0"))

    def test_not_pending_first(self):
        d = decide(R(20, 10, 0, 0.38, remark="网红", status="已通过"))
        self.assertEqual(d.action, NOT_PENDING)

    def test_no_influencer_unchanged(self):
        self.assertEqual(decide(CASES["locked"]).action, rules.CONFISCATE)


HEADERS = ["UID", "总代", "账号状态", "出款金额", "总充值", "总提现", "提现后余额", "设备", "同设备数", "状态", "备注"]


class TagColumns(unittest.TestCase):
    def _raw(self, cells):
        return [{"wid": "w1", "cb_uid": "1", "cells": cells}]

    def test_without_tag_columns_ok(self):
        rows = m.parse_rows(HEADERS, self._raw(["1", "AG", "启用", "20", "10", "0", "0.38", "Android", "1", "待提现", ""]), "")
        self.assertEqual(rows[0].tags, "")
        self.assertEqual(decide(rows[0]).action, PASS)

    def test_with_tag_column(self):
        h = HEADERS + ["标签"]
        rows = m.parse_rows(h, self._raw(["1", "AG", "启用", "20", "10", "0", "0.38", "Android", "1", "待提现", "", "网红"]), "")
        self.assertEqual(rows[0].tags, "网红")
        self.assertEqual(decide(rows[0]).action, LEAVE)

    def test_with_user_type_column(self):
        h = HEADERS + ["用户类型"]
        rows = m.parse_rows(h, self._raw(["1", "AG", "锁定", "20", "10", "0", "0.38", "Android", "1", "待提现", "", "网红用户"]), "")
        self.assertEqual(decide(rows[0]).action, LEAVE)


if __name__ == "__main__":
    unittest.main()
