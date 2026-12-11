# -*- coding: utf-8 -*-
"""20261212b：原规则 6（总充值 <= 80 且 提现后余额 > 40 -> 锁定）移到规则 3（出款 > 200 -> 留给你）前面。
例：6pp UID 4497109 充 60、已提 0、出款 500、余额 391 -> 锁定（原来因为出款 > 200 留给你）。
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


NO10 = {"ten_x_lock_rule": {"enabled": False}}     # 20261212b 起 10 倍锁定排在最前，这里关掉它，专门测规则 6 / 规则 2


class Rule6BeforeRule3(unittest.TestCase):
    def test_6pp_4497109(self):
        # 20261212b：这单（出款 500 + 余额 391 = 891 >= 充值 60 x 10）现在先被 10 倍锁定；关掉 10 倍就是规则 6
        self.assertEqual((decide(R(500, 60, 0, 391, uid="4497109")).action,
                          decide(R(500, 60, 0, 391, uid="4497109")).rule), (LOCK, "10倍"))
        d = decide(R(500, 60, 0, 391, uid="4497109"), NO10)
        self.assertEqual((d.action, d.rule), (LOCK, "6"))

    def test_payout_just_over_200(self):
        self.assertEqual((decide(R("200.01", 60, 0, 50)).action, decide(R("200.01", 60, 0, 50)).rule), (LOCK, "6"))

    def test_payout_under_200_same_as_before(self):
        self.assertEqual(decide(R(20, 80, 0, 40.01)).rule, "6")

    def test_balance_exactly_40_not_rule6(self):
        d = decide(R(500, 60, 0, 40))
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_recharge_over_80_not_rule6(self):
        d = decide(R(500, 80.01, 0, 391), NO10)
        self.assertNotEqual(d.rule, "6")
        self.assertEqual(d.action, LEAVE)

    def test_pc_device_also_locks(self):
        self.assertEqual(decide(R(500, 60, 0, 391, device="PC-Windows")).action, LOCK)

    def test_blank_agent_still_rule2(self):
        d = decide(R(500, 60, 0, 391, agent=""), NO10)
        self.assertEqual((d.action, d.rule), (LOCK, "2"))
        self.assertEqual(decide(R(500, 90, 0, 391, agent="")).action, SKIP_BLANK_AGENT)

    def test_locked_still_confiscate(self):
        self.assertEqual(decide(R(500, 60, 0, 391, acct="锁定")).action, CONFISCATE)

    def test_abnormal_status_left(self):
        self.assertEqual(decide(R(500, 60, 0, 391, acct="封号")).action, LEAVE)

    def test_big_payout_not_rule6_still_left(self):
        # 充 150 > 80、已提 0、出款 500、余额 10：不进规则 6，也不进固定100（充值不是 100）-> 留给你
        d = decide(R(500, 150, 0, 10))
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))


if __name__ == "__main__":
    unittest.main()
