# -*- coding: utf-8 -*-
"""20261212b：固定100 锁定规则。
  总充值 正好 = 100、总提现 正好 = 0（没提过款）、本次出款 >= 总充值 x 2.5（>= 250，含 250）-> 锁定
全部用假数据，不连任何网站。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rules  # noqa: E402
from rules import Row, decide, CONFISCATE, LOCK, PASS, LEAVE, SKIP_BLANK_AGENT  # noqa: E402

NEW = "固定100"


def R(pay, rec, wd, bal, *, agent="DADA_045", acct="启用", device="Android-PWA", same=1,
      status="待提现", remark="", uid="1"):
    return Row(wid="w" + uid, uid=uid, agent=agent, account_status=acct, payout=rules.to_dec(pay),
               recharge=rules.to_dec(rec), withdrawn=rules.to_dec(wd), balance=rules.to_dec(bal), device=device,
               same_device=rules.to_dec(same), status=status, remark=remark)


class Defaults(unittest.TestCase):
    def test_default_config_values(self):
        self.assertEqual(rules.DEFAULT_RULES["exact_recharge_zero_wd_lock_amount"], 100)
        self.assertEqual(rules.DEFAULT_RULES["exact_recharge_zero_wd_lock_multiple"], 2.5)

    def test_version(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "version.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "20261212c")


class ExactRechargeLock(unittest.TestCase):
    def test_100_0_250_locks(self):
        d = decide(R(250, 100, 0, 0))
        self.assertEqual((d.action, d.rule), (LOCK, NEW))
        self.assertIn("250", d.reason)

    def test_100_0_300_locks(self):
        d = decide(R(300, 100, 0, 0))
        self.assertEqual((d.action, d.rule), (LOCK, NEW))

    def test_before_rule3(self):
        # 出款 300 > 200，原来留给你；现在先锁
        self.assertEqual(decide(R(300, 100, 0, 5)).action, LOCK)

    def test_recharge_written_with_decimals(self):
        d = decide(R("250.00", "100.00", "0.00", "0"))
        self.assertEqual((d.action, d.rule), (LOCK, NEW))

    def test_249_99_not_triggered(self):
        d = decide(R("249.99", 100, 0, 0))
        self.assertNotEqual(d.rule, NEW)
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))    # 出款 > 200 留给你，原规则

    def test_under_200_payout_not_triggered(self):
        d = decide(R(150, 100, 0, 0))
        self.assertNotEqual(d.rule, NEW)
        self.assertNotEqual(d.action, LOCK)

    def test_99_not_triggered(self):
        d = decide(R(300, 99, 0, 0))
        self.assertNotEqual(d.rule, NEW)
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_101_not_triggered(self):
        d = decide(R(300, 101, 0, 0))
        self.assertNotEqual(d.rule, NEW)
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_100_01_not_triggered(self):
        self.assertNotEqual(decide(R(300, "100.01", 0, 0)).rule, NEW)

    def test_other_amounts_not_triggered(self):
        for rec in (50, 200):
            with self.subTest(rec=rec):
                self.assertNotEqual(decide(R(300, rec, 0, 0)).rule, NEW)

    def test_withdrawn_positive_not_triggered(self):
        # 充 100 已提 10 出 300：总计 310 < 400，不按本条；出款 > 200 原规则留给你
        d = decide(R(300, 100, 10, 0))
        self.assertNotEqual(d.rule, NEW)
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))
        d = decide(R(300, 100, "0.01", 0))
        self.assertNotEqual(d.rule, NEW)

    def test_blank_agent_locks(self):
        d = decide(R(250, 100, 0, 0, agent=""))
        self.assertEqual((d.action, d.rule), (LOCK, NEW))
        self.assertIn("空总代", d.reason)
        d = decide(R(300, 100, 0, 0, agent="  "))
        self.assertEqual((d.action, d.rule), (LOCK, NEW))

    def test_blank_agent_not_hit_unchanged(self):
        self.assertEqual(decide(R("249.99", 100, 0, 0, agent="")).action, SKIP_BLANK_AGENT)
        self.assertEqual(decide(R(300, 101, 0, 0, agent="")).action, SKIP_BLANK_AGENT)
        self.assertEqual(decide(R(20, 100, 0, 0, agent="")).action, SKIP_BLANK_AGENT)

    def test_blank_agent_abnormal_status_unchanged(self):
        self.assertEqual(decide(R(300, 100, 0, 0, agent="", acct="封号")).action, SKIP_BLANK_AGENT)

    def test_locked_still_confiscate_first(self):
        self.assertEqual(decide(R(250, 100, 0, 0, acct="锁定")).action, CONFISCATE)
        self.assertEqual(decide(R(300, 100, 0, 0, acct="锁定", agent="")).action, CONFISCATE)

    def test_other_status_left(self):
        self.assertEqual(decide(R(300, 100, 0, 0, acct="封号")).action, LEAVE)

    def test_not_pending_untouched(self):
        self.assertNotEqual(decide(R(300, 100, 0, 0, status="提现成功")).action, LOCK)

    def test_disabled_by_amount_zero(self):
        d = decide(R(300, 100, 0, 0), {"exact_recharge_zero_wd_lock_amount": 0})
        self.assertNotEqual(d.rule, NEW)
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))
        d = decide(R(250, 100, 0, 0, agent=""), {"exact_recharge_zero_wd_lock_amount": 0})
        self.assertEqual(d.action, SKIP_BLANK_AGENT)

    def test_disabled_by_multiple_zero(self):
        d = decide(R(300, 100, 0, 0), {"exact_recharge_zero_wd_lock_multiple": 0})
        self.assertNotEqual(d.rule, NEW)
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_disabled_does_not_affect_20261212a_rules(self):
        off = {"exact_recharge_zero_wd_lock_amount": 0}
        self.assertEqual(decide(R(210, 70, 225, 0.24), off).rule, "2.5")
        self.assertEqual(decide(R(99, 60, 155, 0.17), off).rule, "分笔4倍")

    def test_old_rules_off_new_rule_still_works(self):
        # 固定100 有自己的开关，关掉 30~200 两条不影响它
        d = decide(R(250, 100, 0, 0), {"recouped_lock_max_recharge": 0})
        self.assertEqual((d.action, d.rule), (LOCK, NEW))

    def test_amount_from_config(self):
        d = decide(R(150, 50, 0, 0), {"exact_recharge_zero_wd_lock_amount": 50})
        self.assertEqual((d.action, d.rule), (LOCK, NEW))
        self.assertNotEqual(decide(R(250, 100, 0, 0), {"exact_recharge_zero_wd_lock_amount": 50}).rule, NEW)

    def test_missing_numbers(self):
        self.assertEqual(decide(R("", 100, 0, 0)).action, LEAVE)
        self.assertEqual(decide(R(300, 100, "", 0)).action, LEAVE)
        # 余额读不出：沿用原有安全做法，数字读不全 -> 留给你（不锁）
        d = decide(R(300, 100, 0, ""))
        self.assertEqual((d.action, d.rule), (LEAVE, "读数"))

    def test_old_normal_orders_unchanged(self):
        self.assertNotEqual(decide(R(20, 50, 80, 0)).action, LOCK)
        self.assertNotEqual(decide(R(100, 110, 151, 0)).action, LOCK)
        self.assertEqual(decide(R(25, 10, 10, 0)).action, PASS)


if __name__ == "__main__":
    unittest.main()
