# -*- coding: utf-8 -*-
"""20261212b：
  10倍锁定  总充值 > 0 且 本次出款 + 提现后余额 + 总提现 >= 总充值 x 10（含刚好 10 倍）-> 锁定（紧跟规则 1）
  净亏放行  200 < 本次出款 <= 20000，总充值 > 0，且 本次出款 + 提现后余额 + 总提现 <= 总充值 x 1.3（含刚好）-> 通过
全部用假数据，不连任何网站。"""
import json
import os
import sys
import unittest
from decimal import Decimal

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import rules  # noqa: E402
from rules import Row, decide, CONFISCATE, LOCK, PASS, LEAVE, SKIP_BLANK_AGENT  # noqa: E402

TEN = "10倍"
NET = "净亏放行"


def R(pay, rec, wd, bal, *, agent="DADA_045", acct="启用", device="Android-PWA", same=1,
      status="待提现", remark="", uid="1"):
    d = rules.to_dec
    return Row(wid="w" + uid, uid=uid, agent=agent, account_status=acct, payout=d(pay), recharge=d(rec),
               withdrawn=d(wd), balance=d(bal), device=device, same_device=d(same), status=status, remark=remark)


class Config(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(rules.DEFAULT_RULES["ten_x_lock_rule"], {"enabled": True, "multiple": 10})
        self.assertEqual(rules.DEFAULT_RULES["net_loss_pass_rule"],
                         {"enabled": True, "min_payout": 200, "max_payout": 20000, "max_multiple": 1.3})

    def test_example_json(self):
        with open(os.path.join(HERE, "config.example.json"), encoding="utf-8") as f:
            raw = f.read()
        j = json.loads(raw)
        self.assertEqual(j["rules"]["ten_x_lock_rule"], {"enabled": True, "multiple": 10})
        self.assertEqual(j["rules"]["net_loss_pass_rule"],
                         {"enabled": True, "min_payout": 200, "max_payout": 20000, "max_multiple": 1.3})
        for bad in ("password", "cookie", "token", "http"):
            self.assertNotIn(bad, raw.lower())

    def test_version(self):
        with open(os.path.join(HERE, "version.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "20261212c")


class TenX(unittest.TestCase):
    def test_exactly_10x_locks(self):
        d = decide(R(3000, 500, 0, 2000))          # S=5000 = 500 x 10
        self.assertEqual((d.action, d.rule), (LOCK, TEN))

    def test_9_99x_not_ten_x(self):
        d = decide(R(3000, 500, 0, "1999.5"))      # S=4999.5 = 9.999x
        self.assertNotEqual(d.rule, TEN)
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_just_over_10x(self):
        self.assertEqual(decide(R(3000, 500, 0, "2000.01")).rule, TEN)

    def test_recharge_zero_not_triggered(self):
        d = decide(R(500, 0, 0, 0))
        self.assertNotEqual(d.rule, TEN)
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))
        self.assertIsNone(rules.ten_x_lock(R(500, 0, 0, 0), rules.merge_rules(None)))

    def test_over_20000_still_locks(self):
        d = decide(R(30000, 5000, 0, 20000))       # S=50000 = 10x
        self.assertEqual((d.action, d.rule), (LOCK, TEN))

    def test_over_200_withdraw_zero_locks(self):
        d = decide(R(250, 25, 0, 0))               # 总提现 0，250 = 10 x 25
        self.assertEqual((d.action, d.rule), (LOCK, TEN))

    def test_missing_fields_not_triggered(self):
        for kw in ({"wd": None}, {"bal": None}, {"rec": None}, {"pay": None}):
            args = dict(pay=3000, rec=500, wd=0, bal=2000)
            args.update(kw)
            row = R(args["pay"], args["rec"], args["wd"], args["bal"])
            self.assertIsNone(rules.ten_x_lock(row, rules.merge_rules(None)))
            d = decide(row)
            self.assertEqual((d.action, d.rule), (LEAVE, "读数"))

    def test_after_rule1_confiscate(self):
        self.assertEqual(decide(R(3000, 500, 0, 2000, acct="锁定")).action, CONFISCATE)

    def test_abnormal_status_not_locked(self):
        d = decide(R(3000, 500, 0, 2000, acct="封号"))
        self.assertEqual(d.action, LEAVE)

    def test_blank_agent_enabled_locks(self):
        d = decide(R(3000, 500, 0, 2000, agent=""))
        self.assertEqual((d.action, d.rule), (LOCK, TEN))
        self.assertEqual(decide(R(30, 500, 0, 20, agent="")).action, SKIP_BLANK_AGENT)

    def test_before_pc_and_before_small_rules(self):
        self.assertEqual(decide(R(3000, 500, 0, 2000, device="PC")).rule, TEN)
        self.assertEqual(decide(R(250, 25, 0, 0)).rule, TEN)      # 先于规则 3 / 6 / 小额规则

    def test_missing_key_default_on(self):
        d = decide(R(3000, 500, 0, 2000), {})
        self.assertEqual(d.rule, TEN)
        d = decide(R(3000, 500, 0, 2000), {"ten_x_lock_rule": {"multiple": 20}})   # enabled 缺省 = 开
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))
        d = decide(R(10000, 500, 0, 0), {"ten_x_lock_rule": {"multiple": 21}})
        self.assertEqual(d.rule, "3")

    def test_disabled(self):
        for cfg in ({"enabled": False, "multiple": 10}, {"enabled": True, "multiple": 0},
                    {"enabled": True, "multiple": -1}, {"enabled": False}):
            d = decide(R(3000, 500, 0, 2000), {"ten_x_lock_rule": cfg})
            self.assertNotEqual(d.rule, TEN, cfg)
        self.assertNotEqual(decide(R(3000, 500, 0, 2000), {"ten_x_lock_rule": False}).rule, TEN)

    def test_ten_x_before_net_loss_pass(self):
        # 10 倍的单不会被净亏放行（S 远大于 1.3 倍）
        self.assertEqual(decide(R(3000, 500, 0, 2000)).action, LOCK)


class NetLossPass(unittest.TestCase):
    def test_200_01_passes(self):
        d = decide(R("200.01", 1000, 0, 0))
        self.assertEqual((d.action, d.rule), (PASS, NET))

    def test_exactly_200_not_this_rule(self):
        self.assertIsNone(rules.net_loss_pass(R(200, 1000, 0, 0), rules.merge_rules(None)))
        self.assertNotEqual(decide(R(200, 150, 0, 0)).rule, NET)

    def test_20000_passes(self):
        d = decide(R(20000, 20000, 0, 0))
        self.assertEqual((d.action, d.rule), (PASS, NET))

    def test_20000_01_holds(self):
        d = decide(R("20000.01", 30000, 0, 0))
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_exactly_1_3x_passes(self):
        d = decide(R(500, 1000, 400, 400))         # S=1300
        self.assertEqual((d.action, d.rule), (PASS, NET))

    def test_over_1_3x_holds(self):
        d = decide(R(500, 1000, 400, "400.01"))    # S=1300.01
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_net_loss_001_passes(self):
        d = decide(R(500, "1000.01", 250, 250))
        self.assertEqual((d.action, d.rule), (PASS, NET))

    def test_break_even_passes_now(self):
        d = decide(R(500, 1000, 250, 250))         # S=1000 = 1.0x
        self.assertEqual((d.action, d.rule), (PASS, NET))

    def test_decimal_exact(self):
        # 0.1+0.2 这类浮点坑：S 正好 1.3x 时必须判过
        d = decide(R("200.1", "154.1", "0.2", "0"))   # 1.3 x 154.1 = 200.33 >= 200.3
        self.assertEqual(d.action, PASS)
        d = decide(R("260", "200", "0", "0"))           # 1.3 x 200 = 260 刚好
        self.assertEqual((d.action, d.rule), (PASS, NET))
        d = decide(R("260.01", "200", "0", "0"))
        self.assertEqual((d.action, d.rule), (LEAVE, "3"))

    def test_recharge_zero_not_pass(self):
        self.assertIsNone(rules.net_loss_pass(R(500, 0, 0, 0), rules.merge_rules(None)))
        self.assertEqual(decide(R(500, 0, 0, 0)).action, LEAVE)

    def test_missing_fields_hold(self):
        for kw in ({"wd": None}, {"bal": None}, {"rec": None}, {"pay": None}):
            args = dict(pay=500, rec=1000, wd=0, bal=0)
            args.update(kw)
            row = R(args["pay"], args["rec"], args["wd"], args["bal"])
            self.assertIsNone(rules.net_loss_pass(row, rules.merge_rules(None)))
            self.assertEqual(decide(row).action, LEAVE)

    def test_locked_account_still_confiscate(self):
        self.assertEqual(decide(R(500, 1000, 0, 0, acct="锁定")).action, CONFISCATE)

    def test_same_device_lock_beats_pass(self):
        d = decide(R(500, 1000, 0, 0, same=3))
        self.assertEqual((d.action, d.rule), (LOCK, "5"))
        self.assertEqual(decide(R(500, 1000, 0, 0, same=2)).action, PASS)
        d = decide(R(500, 1000, 0, 0, same=None))
        self.assertEqual(d.action, LEAVE)

    def test_pc_over_80_passes(self):
        self.assertEqual(decide(R(500, 1000, 0, 0, device="PC")).action, PASS)

    def test_other_locks_beat_pass(self):
        # 规则 6 / 2.5 / 分笔4倍 / 固定100 / 10 倍：这些单的数字天然超过 1.3 倍，都先锁、不会被放行
        for row in (R(500, 60, 0, 391), R(300, 100, 0, 0), R(210, 70, 225, 0), R(250, 40, 100, 100),
                    R(3000, 500, 0, 2000)):
            self.assertEqual(decide(row).action, LOCK)

    def test_blank_agent_not_passed(self):
        self.assertEqual(decide(R(500, 1000, 0, 0, agent="")).action, SKIP_BLANK_AGENT)

    def test_disabled_and_config(self):
        row = R(500, 1000, 0, 0)
        for cfg in ({"enabled": False}, {"max_multiple": 0}, {"max_multiple": -1}):
            d = decide(row, {"net_loss_pass_rule": cfg})
            self.assertEqual((d.action, d.rule), (LEAVE, "3"), cfg)
        self.assertEqual((decide(row, {"net_loss_pass_rule": False}).action), LEAVE)
        # 缺省键用默认
        self.assertEqual(decide(row, {}).action, PASS)
        self.assertEqual(decide(row, {"net_loss_pass_rule": {"enabled": True}}).action, PASS)
        # 改倍数 / 金额范围
        r2 = R(500, 1000, 400, 400)      # 1.3x
        self.assertEqual(decide(r2, {"net_loss_pass_rule": {"max_multiple": 1.2}}).action, LEAVE)
        self.assertEqual(decide(r2, {"net_loss_pass_rule": {"max_multiple": 1.5}}).action, PASS)
        self.assertEqual(decide(row, {"net_loss_pass_rule": {"max_payout": 400}}).action, LEAVE)

    def test_under_200_unchanged(self):
        d = decide(R(100, 1000, 0, 0))
        self.assertEqual(d.rule, "7")


if __name__ == "__main__":
    unittest.main()
