# -*- coding: utf-8 -*-
"""20261212c：规则 4（PC 端）改动。
PC 且 总充值 <= 80（含 80，或充值读不到）-> 留给你；PC 且 总充值 > 80 -> 不拦，继续按正常规则判断。
全部假数据，不连网站。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import rules  # noqa: E402
from rules import Row, decide, CONFISCATE, LOCK, PASS, LEAVE, SKIP_BLANK_AGENT  # noqa: E402


def R(pay, rec, wd, bal, *, agent="T9-111-OOO-BBB-TITI", acct="启用", device="PC-Windows", same=1, remark=""):
    return Row(wid="w1", uid="1", agent=agent, account_status=acct, payout=rules.to_dec(pay),
               recharge=rules.to_dec(rec), withdrawn=rules.to_dec(wd), balance=rules.to_dec(bal), device=device,
               same_device=rules.to_dec(same), status="待提现", remark=remark)


class PcRule4(unittest.TestCase):
    def test_pc_recharge_80_hold(self):
        d = decide(R(20, 80, 0, 0))
        self.assertEqual((d.action, d.rule), (LEAVE, "4"))

    def test_pc_recharge_below_80_hold(self):
        self.assertEqual(decide(R(20, 60, 0, 0)).action, LEAVE)
        self.assertEqual(decide(R(5, 15, 0, 0)).action, LEAVE)

    def test_pc_recharge_unreadable_hold(self):
        self.assertEqual(decide(R(20, "", 0, 0)).action, LEAVE)

    def test_pc_80_01_old_user_pass(self):
        d = decide(R(20, 80.01, 0, 0))
        self.assertEqual(d.action, PASS)

    def test_pc_507_old_user_pass(self):
        # v2 UID 2016643：PC，充值 507，总提 397，出款 20，余额 0.25
        d = decide(R(20, 507, 397, 0.25, device="PC"))
        self.assertEqual(d.action, PASS)

    def test_pc_507_ten_x_lock(self):
        # 出款 20 + 余额 5100 + 总提 0 = 5120 >= 507 x 10
        d = decide(R(20, 507, 0, 5100))
        self.assertEqual((d.action, d.rule), (LOCK, "10倍"))

    def test_pc_over_80_same_device_still_locks(self):
        d = decide(R(20, 507, 397, 0.25, same=3))
        self.assertEqual((d.action, d.rule), (LOCK, "5"))

    def test_pc_over_80_payout_over_200_still_left(self):
        d = decide(R(250, 507, 600, 300))
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_pc_over_80_old_user_over_2x_left(self):
        d = decide(R(100, 100, 150, 0))
        self.assertEqual((d.action, d.rule), (LEAVE, "10"))

    def test_pc_low_recharge_high_balance_rule6_still_locks(self):
        # 规则 6 排在规则 4 前面，PC 低充值高余额仍按规则 6 锁定
        self.assertEqual(decide(R(500, 60, 0, 391)).action, LOCK)

    def test_pc_blacklist_still_confiscate(self):
        self.assertEqual(decide(R(20, 50, 0, 0, acct="启用 黑名单 个人")).action, CONFISCATE)

    def test_mobile_low_recharge_unchanged(self):
        self.assertEqual(decide(R(20, 50, 0, 0, device="Android-PWA")).action, PASS)


class PcExactLock(unittest.TestCase):
    def test_pc_10_20_30_50_lock(self):
        for amt in (10, 20, 30, 50):
            d = decide(R(5, amt, 0, 0))
            self.assertEqual((d.action, d.rule), (LOCK, "4"), amt)
            self.assertEqual(decide(R(5, f"{amt}.00", 0, 0, device="PC")).action, LOCK, amt)

    def test_pc_exact_payout_over_200_still_lock(self):
        self.assertEqual(decide(R(500, 30, 0, 0)).action, LOCK)

    def test_pc_40_60_80_hold(self):
        for amt in (40, 60, 70, 80, 0):
            d = decide(R(5, amt, 0, 0))
            self.assertEqual((d.action, d.rule), (LEAVE, "4"), amt)

    def test_mobile_exact_amounts_not_locked_by_pc_rule(self):
        for amt in (10, 20, 30, 50):
            self.assertNotEqual(decide(R(5, amt, 0, 0, device="Android-PWA")).rule, "4", amt)

    def test_pc_exact_blank_agent_unchanged(self):
        self.assertEqual(decide(R(5, 10, 0, 0, agent="")).action, SKIP_BLANK_AGENT)

    def test_pc_exact_banned_untouched(self):
        self.assertEqual(decide(R(5, 10, 0, 0, acct="封号")).action, LEAVE)

    def test_pc_exact_blacklist_confiscate_first(self):
        self.assertEqual(decide(R(5, 10, 0, 0, acct="启用 黑名单")).action, CONFISCATE)


if __name__ == "__main__":
    unittest.main()
