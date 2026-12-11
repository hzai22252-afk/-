# -*- coding: utf-8 -*-
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rules  # noqa: E402
from rules import Row, decide, CONFISCATE, LOCK, PASS, LEAVE, SKIP_BLANK_AGENT, NOT_PENDING  # noqa: E402


def R(pay, rec, wd, bal, *, agent="T9-111-OOO-BBB-TITI", acct="启用", device="Android-PWA", same=1,
      status="待提现", remark="", uid="1"):
    return Row(wid="w" + uid, uid=uid, agent=agent, account_status=acct, payout=rules.to_dec(pay),
               recharge=rules.to_dec(rec), withdrawn=rules.to_dec(wd), balance=rules.to_dec(bal), device=device,
               same_device=rules.to_dec(same), status=status, remark=remark)


class RealRows(unittest.TestCase):
    def test_5541969_pass(self):
        self.assertEqual(decide(R(20, 10, 0, 0.38)).action, PASS)

    def test_5302556_pass(self):
        d = decide(R(50, 100, 40, 4.48))
        self.assertEqual((d.action, d.rule), (PASS, "7"))

    def test_5564394_leave(self):
        self.assertEqual(decide(R(50, 10, 0, 0.11, remark="用户首次出款")).action, LEAVE)

    def test_8996251_lock(self):
        d = decide(R(29, 50, 123, 55.97))
        # 20261212a 前是规则 6；现在分笔提款总计 207.97 >= 50x4=200，先按「分笔4倍」锁定（结果一样是锁定）
        self.assertEqual((d.action, d.rule), (LOCK, "分笔4倍"))
        # 关掉新规则后，仍按原来的规则 6 锁定
        d = decide(R(29, 50, 123, 55.97), {"recouped_lock_max_recharge": 0})
        self.assertEqual((d.action, d.rule), (LOCK, "6"))

    def test_9147835_leave(self):
        d = decide(R(60, 10, 0, 0.13))
        self.assertEqual((d.action, d.rule), (LEAVE, "8"))

    def test_5552601_pass(self):
        d = decide(R(143, 120, 21, 0.14, remark=""))
        self.assertEqual((d.action, d.rule), (PASS, "10"))

    def test_3138668_locked_confiscate(self):
        self.assertEqual(decide(R(80, 40, 20, 0.35, acct="锁定", agent="")).action, CONFISCATE)


class EachRule(unittest.TestCase):
    def test_r1_locked_any_amount(self):
        self.assertEqual(decide(R(5000, 1, 0, 999, acct="锁定")).action, CONFISCATE)

    def test_r1_locked_pc(self):
        self.assertEqual(decide(R(20, 10, 0, 0, acct="锁定", device="PC-H5")).action, CONFISCATE)

    def test_r1_locked_blank_agent(self):
        self.assertEqual(decide(R(20, 10, 0, 0, acct="锁定", agent="")).action, CONFISCATE)

    def test_r2_blank_agent_never_touch(self):
        # 20261212b：R(500, 100, 0, 100, agent="  ") 空总代充 100 提 0 出 500，命中「固定100」锁定，移到下面单独测
        for row in (R(20, 100, 0, 0, agent=""), R(20, 10, 0, 0, agent="", device="PC"),
                    R(20, 80, 0, 40, agent=""), R(20, 81, 0, 300, agent="")):
            self.assertEqual(decide(row).action, SKIP_BLANK_AGENT)

    def test_r2_blank_agent_100_0_500_locks_20261212b(self):
        d = decide(R(500, 100, 0, 100, agent="  "))
        self.assertEqual((d.action, d.rule), (LOCK, "固定100"))

    def test_r2_blank_agent_low_recharge_high_balance_lock(self):
        for row in (R(160, 50, 150, 187.53, agent=""), R(20, 45, 0, 79.8, agent=""), R(500, 80, 0, 40.01, agent=" ")):
            d = decide(row)
            self.assertEqual(d.action, LOCK)
            self.assertIn(d.rule, ("2", "2.5"))   # 20261212a：R(160, 50, 150, 187.53) 也命中 2.5，结果一样是锁定
        d = decide(R(160, 50, 150, 187.53, agent=""), {"recouped_lock_max_recharge": 0})
        self.assertEqual((d.action, d.rule), (LOCK, "2"))   # 关掉新规则后仍是原来的规则 2

    def test_not_pending_untouched(self):
        self.assertEqual(decide(R(20, 100, 0, 0, status="出款中")).action, NOT_PENDING)
        self.assertEqual(decide(R(20, 100, 0, 0, status="提现成功", acct="锁定")).action, NOT_PENDING)

    def test_r3_payout_boundary_200(self):
        self.assertEqual(decide(R(200, 1000, 0, 0)).action, PASS)          # 正好 200 不算超过
        d = decide(R(200.01, 100, 0, 0))     # S=200.01 > 充值100 x 1.3，不按 20261212b 净亏放行
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_r3_before_pc(self):
        # 20261212c：PC 充值正好 10 直接锁定（规则 4），不再走到第 3 条
        self.assertEqual(decide(R(250, 10, 0, 0, device="PC"), {"ten_x_lock_rule": {"enabled": False}}).rule, "4")
        self.assertEqual(decide(R(250, 15, 0, 0, device="PC"), {"ten_x_lock_rule": {"enabled": False}}).rule, "3")

    def test_r4_pc(self):
        # 20261212c：PC 且 充值 <= 80 改为留给你；PC 且 充值 > 80 不拦，继续按正常规则
        d = decide(R(20, 80, 0, 0, device="PC"))
        self.assertEqual((d.action, d.rule), (LEAVE, "4"))                # 正好 80 留给你
        d = decide(R(20, 80.01, 0, 0, device="PC-H5"))
        self.assertEqual(d.action, PASS)                                  # 80.01 老用户，加起来 20 <= 2 倍
        self.assertEqual(decide(R(20, 10, 0, 0, device="pc")).action, LOCK)   # PC 充值正好 10 -> 锁定

    def test_pwa_is_not_pc(self):
        self.assertNotEqual(decide(R(20, 10, 0, 0, device="Android-PWA")).rule, "4")
        self.assertNotEqual(decide(R(20, 10, 0, 0, device="iOS-PWA")).rule, "4")

    def test_unknown_device_left(self):
        self.assertEqual(decide(R(20, 100, 0, 0, device="Windows")).action, LEAVE)
        self.assertEqual(decide(R(20, 100, 0, 0, device="")).action, LEAVE)

    def test_r5_same_device(self):
        d = decide(R(20, 1000, 0, 0, same=3))
        self.assertEqual((d.action, d.rule), (LOCK, "5"))
        self.assertEqual(decide(R(20, 1000, 0, 0, same=2)).action, PASS)

    def test_r6_boundaries(self):
        self.assertEqual(decide(R(20, 80, 0, 40.01)).action, LOCK)
        self.assertEqual(decide(R(20, 80, 0, 40)).action, PASS)          # 余额正好 40 不锁；加起来 60 < 80
        self.assertNotEqual(decide(R(20, 80.01, 0, 50)).rule, "6")       # 充值 80.01 不进规则 6

    def test_r7_less_than_recharge(self):
        d = decide(R(50, 100, 40, 9.99))
        self.assertEqual((d.action, d.rule), (PASS, "7"))
        self.assertNotEqual(decide(R(50, 100, 40, 10)).rule, "7")        # 正好等于充值 不算「少」

    def test_r8_new_user_4x(self):
        self.assertEqual(decide(R(30, 10, 10, 0)).action, PASS)           # 正好 40 = 4 倍
        self.assertEqual(decide(R(30, 10, 10, 0.01)).action, LEAVE)
        # 20261212a：充 40 在 30~200 内、已提 60 已回本、出款 100 >= 40x2.5=100 -> 锁定（原来是通过 / 规则 8 留给你）
        self.assertEqual((decide(R(100, 40, 60, 0)).action, decide(R(100, 40, 60, 0)).rule), (LOCK, "2.5"))
        self.assertEqual(decide(R(100, 40, 60, 0.01)).rule, "2.5")
        # 关掉新规则后，规则 8 原样不变
        off = {"recouped_lock_max_recharge": 0}
        self.assertEqual(decide(R(100, 40, 60, 0), off).action, PASS)      # 充值正好 40 算新用户，160 = 4 倍
        self.assertEqual(decide(R(100, 40, 60, 0.01), off).rule, "8")
        # 充值 < 30 的新用户不受新规则影响
        self.assertEqual(decide(R(30, 10, 10, 0)).rule, "8")

    def test_r9_first_payout_1_5x(self):
        self.assertEqual(decide(R(100, 100, 50, 0, remark="用户首次出款")).action, PASS)      # 150 = 1.5 倍
        d = decide(R(100, 100, 50, 0.01, remark="用户首次出款"))
        self.assertEqual((d.action, d.rule), (LEAVE, "9"))
        self.assertEqual(decide(R(20, 40.01, 30, 0, remark="用户首次出款")).rule, "9")        # 充值 > 40 才进规则 9

    def test_r10_old_user_2x(self):
        self.assertEqual(decide(R(100, 100, 100, 0)).action, PASS)       # 200 = 2 倍
        d = decide(R(100, 100, 100, 0.01))
        self.assertEqual((d.action, d.rule), (LEAVE, "10"))

    def test_other_account_status_left(self):
        self.assertEqual(decide(R(20, 100, 0, 0, acct="封号")).action, LEAVE)

    def test_missing_numbers_left(self):
        self.assertEqual(decide(R("", 100, 0, 0)).action, LEAVE)
        self.assertEqual(decide(R(20, 100, 0, 0, same="")).action, LEAVE)

    def test_thresholds_from_config(self):
        cfg = {"max_payout": 100, "old_user_multiple": 3}
        self.assertEqual(decide(R(150, 1000, 0, 0), cfg).action, LEAVE)
        self.assertEqual(decide(R(100, 100, 200, 0), cfg).action, PASS)

    def test_same_ip_ignored(self):
        # 同IP数 根本不进规则（Row 里没有这一项）
        self.assertFalse(hasattr(R(1, 1, 0, 0), "same_ip"))


if __name__ == "__main__":
    unittest.main()
