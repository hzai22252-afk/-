# -*- coding: utf-8 -*-
"""20261212a：总充值 30~200 的两条新锁定规则。
  2.5     已回本（总提现 >= 总充值）且 本次出款 或 提现后余额 >= 总充值 x 2.5 -> 锁定
  分笔4倍  分笔提款（总提现 > 0）且 总提现 + 本次出款 + 提现后余额 >= 总充值 x 4 -> 锁定
全部用假数据，不连任何网站。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rules  # noqa: E402
from rules import Row, decide, CONFISCATE, LOCK, PASS, LEAVE, SKIP_BLANK_AGENT  # noqa: E402


def R(pay, rec, wd, bal, *, agent="DADA_045", acct="启用", device="Android-PWA", same=1,
      status="待提现", remark="", uid="1"):
    return Row(wid="w" + uid, uid=uid, agent=agent, account_status=acct, payout=rules.to_dec(pay),
               recharge=rules.to_dec(rec), withdrawn=rules.to_dec(wd), balance=rules.to_dec(bal), device=device,
               same_device=rules.to_dec(same), status=status, remark=remark)


class Defaults(unittest.TestCase):
    def test_default_config_values(self):
        self.assertEqual(rules.DEFAULT_RULES["recouped_lock_min_recharge"], 30)
        self.assertEqual(rules.DEFAULT_RULES["recouped_lock_max_recharge"], 200)
        self.assertEqual(rules.DEFAULT_RULES["recouped_lock_multiple"], 2.5)
        self.assertEqual(rules.DEFAULT_RULES["split_withdraw_lock_multiple"], 4)


class RecoupedLock(unittest.TestCase):
    def test_screenshot_10397283(self):
        d = decide(R(210, 70, 225, 0.24))
        self.assertEqual((d.action, d.rule), (LOCK, "2.5"))
        self.assertIn("210", d.reason)

    def test_screenshot_10397280(self):
        d = decide(R(350, 70, 211, 0.1))
        self.assertEqual((d.action, d.rule), (LOCK, "2.5"))

    def test_before_rule3_payout_over_200(self):
        # 出款 350 > 200，原来留给你；现在先锁
        self.assertEqual(decide(R(350, 70, 211, 0.1)).action, LOCK)

    def test_boundary_30_inclusive(self):
        d = decide(R(75, 30, 30, 0))
        self.assertEqual((d.action, d.rule), (LOCK, "2.5"))

    def test_boundary_200_inclusive(self):
        d = decide(R(500, 200, 200, 0))
        self.assertEqual((d.action, d.rule), (LOCK, "2.5"))

    def test_29_99_not_triggered(self):
        d = decide(R(100, 29.99, 30, 0))
        self.assertNotEqual(d.rule, "2.5")
        self.assertNotEqual(d.action, LOCK)

    def test_200_01_not_triggered(self):
        d = decide(R(600, 200.01, 300, 0))
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))    # 出款 > 200 留给你，原规则
        d = decide(R(100, 500, 600, 0))
        self.assertNotIn(d.rule, ("2.5", "分笔4倍"))
        d = decide(R(100, 1000, 3000, 0))
        self.assertNotIn(d.rule, ("2.5", "分笔4倍"))

    def test_small_new_user_keeps_4x_rule(self):
        # 充 10 已提 10 出 25：总计 35 < 40，原规则 8 通过
        d = decide(R(25, 10, 10, 0))
        self.assertEqual((d.action, d.rule), (PASS, "8"))
        # 充 20 已提 20 出 60 余额 1：总计 81 > 80，新规则不碰，原规则 8 留给你
        d = decide(R(60, 20, 20, 1))
        self.assertEqual((d.action, d.rule), (LEAVE, "8"))

    def test_balance_triggers(self):
        d = decide(R(10, 70, 80, 175))
        self.assertEqual((d.action, d.rule), (LOCK, "2.5"))
        self.assertIn("余额", d.reason)

    def test_balance_just_below(self):
        d = decide(R(10, 70, 80, 174.99))
        self.assertNotEqual(d.rule, "2.5")

    def test_payout_just_below(self):
        # 出款 174.99 < 175，余额 0；总计 255 < 280，分笔4倍也不中
        d = decide(R(174.99, 70, 80, 0))
        self.assertNotIn(d.rule, ("2.5", "分笔4倍"))

    def test_not_recouped_not_triggered(self):
        # 已提 69.99 < 70 未回本，出款 300 >= 2.5 倍；总计 369.99 < 280? no 369>=280 but... 未回本
        # 总计 300 + 69.99 = 369.99 >= 280，会命中分笔4倍。这里关掉分笔4倍，单看 2.5
        d = decide(R(300, 70, 69.99, 0), {"split_withdraw_lock_multiple": 0})
        self.assertNotEqual(d.rule, "2.5")
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_blank_agent_hit_locks(self):
        d = decide(R(210, 70, 225, 0.24, agent=""))
        self.assertEqual((d.action, d.rule), (LOCK, "2.5"))
        self.assertIn("空总代", d.reason)
        d = decide(R(350, 70, 211, 0.1, agent="  "))
        self.assertEqual(d.action, LOCK)

    def test_blank_agent_not_hit_unchanged(self):
        self.assertEqual(decide(R(20, 70, 10, 0, agent="")).action, SKIP_BLANK_AGENT)
        self.assertEqual(decide(R(20, 100, 0, 0, agent="")).action, SKIP_BLANK_AGENT)

    def test_blank_agent_abnormal_status_unchanged(self):
        self.assertEqual(decide(R(210, 70, 225, 0.24, agent="", acct="封号")).action, SKIP_BLANK_AGENT)

    def test_locked_still_confiscate_first(self):
        self.assertEqual(decide(R(210, 70, 225, 0.24, acct="锁定")).action, CONFISCATE)
        self.assertEqual(decide(R(210, 70, 225, 0.24, acct="锁定", agent="")).action, CONFISCATE)

    def test_other_status_left(self):
        self.assertEqual(decide(R(210, 70, 225, 0.24, acct="封号")).action, LEAVE)

    def test_disabled_by_max_zero(self):
        d = decide(R(210, 70, 225, 0.24), {"recouped_lock_max_recharge": 0})
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_disabled_by_multiple_zero(self):
        d = decide(R(350, 70, 211, 0.1), {"recouped_lock_multiple": 0, "split_withdraw_lock_multiple": 0})
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_multiple_from_config(self):
        d = decide(R(140, 70, 80, 0), {"recouped_lock_multiple": 2})
        self.assertEqual((d.action, d.rule), (LOCK, "2.5"))

    def test_missing_numbers_not_crash(self):
        self.assertEqual(decide(R("", 70, 225, 0.24)).action, LEAVE)
        self.assertEqual(decide(R(210, 70, "", 0.24)).action, LEAVE)


class SplitWithdrawLock(unittest.TestCase):
    def test_example_60_155_99(self):
        d = decide(R(99, 60, 155, 0.17))
        self.assertEqual((d.action, d.rule), (LOCK, "分笔4倍"))
        self.assertIn("分笔提款", d.reason)
        self.assertIn("254.17", d.reason)
        self.assertIn("240", d.reason)

    def test_exactly_4x(self):
        d = decide(R(80, 60, 160, 0))
        self.assertEqual((d.action, d.rule), (LOCK, "分笔4倍"))

    def test_below_4x_not_triggered(self):
        d = decide(R(80, 60, 159.99, 0))
        self.assertNotEqual(d.rule, "分笔4倍")

    def test_single_first_withdraw_not_triggered(self):
        # 总提现 0：单笔首次提款，绝不触发；出款 150，总计 150 = 50x3，原规则
        d = decide(R(150, 50, 0, 0))
        self.assertNotEqual(d.rule, "分笔4倍")
        d = decide(R(190, 50, 0, 60))
        self.assertNotEqual(d.rule, "分笔4倍")

    def test_boundary_30_and_200(self):
        self.assertEqual(decide(R(30, 30, 60, 30)).rule, "分笔4倍")        # 120 = 30x4，出款 30 < 75
        self.assertEqual(decide(R(300, 200, 100, 400)).rule, "分笔4倍")    # 800 = 200x4，出款 300 < 500，余额 400 < 500

    def test_29_99_not_triggered(self):
        d = decide(R(50, 29.99, 60, 10))
        self.assertNotEqual(d.rule, "分笔4倍")

    def test_200_01_not_triggered(self):
        d = decide(R(100, 200.01, 900, 0))
        self.assertNotEqual(d.rule, "分笔4倍")

    def test_before_rule3(self):
        d = decide(R(250, 100, 50, 100))    # 出款 250 > 200，未回本（已提 50 < 100），总计 400 >= 400
        self.assertEqual((d.action, d.rule), (LOCK, "分笔4倍"))

    def test_blank_agent_hit_locks(self):
        d = decide(R(99, 60, 155, 0.17, agent=""))
        self.assertEqual((d.action, d.rule), (LOCK, "分笔4倍"))

    def test_disabled_by_zero(self):
        d = decide(R(99, 60, 155, 0.17), {"split_withdraw_lock_multiple": 0})
        self.assertNotEqual(d.rule, "分笔4倍")
        self.assertNotEqual(d.action, LOCK)

    def test_disabled_by_max_zero(self):
        d = decide(R(99, 60, 155, 0.17), {"recouped_lock_max_recharge": 0})
        self.assertNotEqual(d.rule, "分笔4倍")

    def test_normal_orders_unchanged(self):
        # 充 50 已提 80 出 20：总计约 100 = 2 倍
        self.assertNotEqual(decide(R(20, 50, 80, 0)).action, LOCK)
        # 充 110 已提 151 出 100：总计约 251 < 440
        self.assertNotEqual(decide(R(100, 110, 151, 0)).action, LOCK)


if __name__ == "__main__":
    unittest.main()
