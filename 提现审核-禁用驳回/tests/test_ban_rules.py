# -*- coding: utf-8 -*-
import os, sys, unittest
from decimal import Decimal as D
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ban_rules as BR
from ban_rules import Account as A, Order as O


def accs(*pairs):
    return [A(uid=str(1000000 + i), deposit_raw=d, status_raw=s) for i, (d, s) in enumerate(pairs)]


class GroupRule(unittest.TestCase):
    def test_all_equal_bans_enabled_only(self):
        g = BR.evaluate_group(accs(("20", "启用"), ("20.00", "启用"), ("20", "禁用")), expected_count=3)
        self.assertEqual(g.action, BR.BAN)
        self.assertEqual(g.to_ban, ["1000000", "1000001"])
        self.assertEqual(g.already_disabled, 1)
        self.assertEqual(g.diff, D(0))

    def test_diff_under_50_bans(self):
        g = BR.evaluate_group(accs(("10", "启用"), ("59.99", "启用"), ("20", "启用")), expected_count=3)
        self.assertEqual(g.action, BR.BAN)
        self.assertEqual(len(g.to_ban), 3)

    def test_diff_30_now_bans(self):
        g = BR.evaluate_group(accs(("10", "启用"), ("40", "启用"), ("20", "启用")), expected_count=3)
        self.assertEqual(g.action, BR.BAN)

    def test_exactly_50_not_banned(self):
        g = BR.evaluate_group(accs(("10", "启用"), ("60", "启用"), ("20", "启用")), expected_count=3)
        self.assertEqual(g.action, BR.DIFF_AT_LIMIT)
        self.assertEqual(g.to_ban, [])
        self.assertIn("正好差 50", g.reason)

    def test_over_50_nothing(self):
        g = BR.evaluate_group(accs(("10", "启用"), ("60.01", "启用"), ("20", "启用")), expected_count=3)
        self.assertEqual(g.action, BR.TOO_FAR)

    def test_default_limit_is_50(self):
        self.assertEqual(BR.DIFF_LIMIT, D(50))

    def test_disabled_accounts_count_in_diff(self):
        # 启用的两个一样，但已禁用的那个差 50 -> 全组差 50，不禁
        g = BR.evaluate_group(accs(("20", "启用"), ("20", "启用"), ("70", "禁用")), expected_count=3)
        self.assertEqual(g.action, BR.DIFF_AT_LIMIT)
        self.assertEqual(g.diff, D(50))

    def test_empty_or_no_data_only_record(self):
        for bad in ("", "暂无数据", "-"):
            g = BR.evaluate_group(accs(("20", "启用"), (bad, "启用"), ("20", "启用")), expected_count=3)
            self.assertEqual(g.action, BR.EMPTY, bad)
            self.assertEqual(g.to_ban, [])

    def test_all_disabled_nothing_to_ban(self):
        g = BR.evaluate_group(accs(("20", "禁用"), ("20", "禁用"), ("20", "禁用")), expected_count=3)
        self.assertEqual(g.action, BR.ALL_DISABLED)

    def test_count_mismatch_unreadable(self):
        g = BR.evaluate_group(accs(("20", "启用"), ("20", "启用"), ("20", "启用")), expected_count=4)
        self.assertEqual(g.action, BR.UNREADABLE)
        g = BR.evaluate_group(accs(("20", "启用"), ("20", "启用"), ("20", "启用")), expected_count=4, count_must_match=False)
        self.assertEqual(g.action, BR.BAN)

    def test_pagination_incomplete_unreadable(self):
        g = BR.evaluate_group(accs(("20", "启用"), ("20", "启用"), ("20", "启用")), expected_count=3, list_total=12)
        self.assertEqual(g.action, BR.UNREADABLE)

    def test_missing_status_or_uid_unreadable(self):
        self.assertEqual(BR.evaluate_group(accs(("20", ""), ("20", "启用"), ("20", "启用")), 3).action, BR.UNREADABLE)
        a = accs(("20", "启用"), ("20", "启用"), ("20", "启用"))
        a[1].uid = ""
        self.assertEqual(BR.evaluate_group(a, 3).action, BR.UNREADABLE)

    def test_too_few(self):
        self.assertEqual(BR.evaluate_group(accs(("20", "启用"))).action, BR.UNREADABLE)

    def test_thousands_separator(self):
        g = BR.evaluate_group(accs(("1,000.00", "启用"), ("1000", "启用"), ("1,020", "启用")), 3)
        self.assertEqual(g.action, BR.BAN)


class Orders(unittest.TestCase):
    def test_reject_candidates_only_own_disabled_pending(self):
        os_ = [O(uid="1", status="待审核", acct_status="禁用"),
               O(uid="2", status="待审核", acct_status="启用"),
               O(uid="3", status="已拒绝", acct_status="禁用"),
               O(uid="4", status="待审核", acct_status="禁用", user_type="网红", amount=D(500))]
        # 2026-12-12 网红最高优先级：网红（用户类型或备注含「网红」）默认一律不驳
        self.assertEqual([o.uid for o in BR.reject_candidates(os_)], ["1"])
        self.assertEqual([o.uid for o in BR.reject_candidates(os_, protect_wanghong_and_350=True)], ["1"])

    def test_triggers_each_column_ge_3(self):
        os_ = [O(uid="1", status="待审核", ip=D(3), device=D(2), cpf=D(5)),
               O(uid="2", status="待审核", ip=D(2), device=D(2), cpf=D(2)),
               O(uid="3", status="待审核", ip=None, device=D(4), cpf=None)]
        t = [(o.uid, c, n) for o, c, n in BR.group_triggers(os_)]
        self.assertEqual(t, [("1", "ip", 3), ("1", "cpf", 5), ("3", "device", 4)])

    def test_skip_seen_group(self):
        seen = {BR.group_key("9n-000000", "ip", "1"): 4}
        self.assertTrue(BR.should_skip_group(seen, "9n-000000", "ip", "1", 4))
        self.assertFalse(BR.should_skip_group(seen, "9n-000000", "ip", "1", 5))
        self.assertFalse(BR.should_skip_group(seen, "9n-000000", "cpf", "1", 4))


if __name__ == "__main__":
    unittest.main()


class ZeroDepositRule(unittest.TestCase):
    """2026-12-09f：充值 = 0 的账号当不存在（不计人数、不算差值、不禁）。"""

    def ev(self, *pairs, **kw):
        return BR.evaluate_group(accs(*pairs), expected_count=len(pairs), **kw)

    def test_10_10_0_0_no_ban(self):
        g = self.ev(("10", "启用"), ("10", "启用"), ("0", "启用"), ("0", "启用"))
        self.assertEqual(g.action, BR.ZERO_TOO_FEW)
        self.assertEqual(g.to_ban, [])
        self.assertEqual(g.nonzero_count, 2)
        self.assertEqual(g.zero_excluded, ["1000002", "1000003"])

    def test_10_0_0_0_no_ban(self):
        g = self.ev(("10", "启用"), ("0", "启用"), ("0.00", "启用"), ("0", "启用"))
        self.assertEqual(g.action, BR.ZERO_TOO_FEW)
        self.assertEqual(g.to_ban, [])
        self.assertEqual(g.nonzero_count, 1)

    def test_10_10_10_0_bans_only_three(self):
        g = self.ev(("10", "启用"), ("10", "启用"), ("10", "启用"), ("0", "启用"))
        self.assertEqual(g.action, BR.BAN)
        self.assertEqual(g.to_ban, ["1000000", "1000001", "1000002"])
        self.assertEqual(g.zero_excluded, ["1000003"])
        self.assertEqual(g.nonzero_count, 3)
        self.assertEqual(g.diff, D(0))

    def test_30_0_20_20_diff_among_nonzero(self):
        g = self.ev(("30", "启用"), ("0", "启用"), ("20", "启用"), ("20", "启用"))
        self.assertEqual(g.action, BR.BAN)
        self.assertEqual(g.diff, D(10))
        self.assertEqual(g.to_ban, ["1000000", "1000002", "1000003"])

    def test_zero_not_used_in_diff(self):
        # 含 0 时差值 70 本来会不禁；剔除 0 后 30/40/70 差 40 < 50 -> 禁
        g = self.ev(("70", "启用"), ("0", "启用"), ("30", "启用"), ("40", "启用"))
        self.assertEqual(g.action, BR.BAN)
        self.assertEqual(g.diff, D(40))
        self.assertNotIn("1000001", g.to_ban)

    def test_boundary_50_among_nonzero(self):
        g = self.ev(("10", "启用"), ("0", "启用"), ("60", "启用"), ("20", "启用"))
        self.assertEqual(g.action, BR.DIFF_AT_LIMIT)
        self.assertEqual(g.diff, D(50))
        self.assertEqual(g.to_ban, [])

    def test_disabled_zero_never_banned_and_already_disabled_counts_nonzero_only(self):
        g = self.ev(("10", "启用"), ("10", "禁用"), ("10", "启用"), ("0", "启用"))
        self.assertEqual(g.action, BR.BAN)
        self.assertEqual(g.to_ban, ["1000000", "1000002"])
        self.assertEqual(g.already_disabled, 1)

    def test_no_zero_unchanged(self):
        g = self.ev(("10", "启用"), ("10", "启用"), ("10", "启用"))
        self.assertEqual(g.zero_excluded, [])
        self.assertEqual(g.nonzero_count, -1)
        self.assertEqual(g.action, BR.BAN)

    def test_empty_still_only_record(self):
        g = self.ev(("10", "启用"), ("0", "启用"), ("暂无数据", "启用"), ("10", "启用"))
        self.assertEqual(g.action, BR.EMPTY)

    def test_split_zero_deposit_pre_ban_reread(self):
        a = accs(("10", "启用"), ("0", "启用"), ("10", "启用"), ("10", "启用"))
        keep, zero = BR.split_zero_deposit(["1000000", "1000001", "1000002", "1000003"], a)
        self.assertEqual(keep, ["1000000", "1000002", "1000003"])
        self.assertEqual(zero, ["1000001"])
        # 找不到 / 读不出的不算 0
        keep, zero = BR.split_zero_deposit(["9"], a)
        self.assertEqual((keep, zero), (["9"], []))
