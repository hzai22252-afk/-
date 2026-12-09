# -*- coding: utf-8 -*-
import os, sys, unittest
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ban_rules as BR
from ban_rules import Account as A


def accs(*pairs):
    return [A(uid=str(1729000000 + i), deposit_raw=d, status_raw=s) for i, (d, s) in enumerate(pairs)]


class Trigger(unittest.TestCase):
    def rows(self, *counts):
        return [BR.GroupRow("reg_ip", f"k{i}", None if c is None else D(c)) for i, c in enumerate(counts)]

    def test_ge_3_inclusive(self):
        got = BR.group_triggers(self.rows(1, 2, 3, 4, None, 10))
        self.assertEqual([r.key for r in got], ["k2", "k3", "k5"])

    def test_exactly_3_checked_2_not(self):
        self.assertEqual(len(BR.group_triggers(self.rows(3))), 1)
        self.assertEqual(len(BR.group_triggers(self.rows(2))), 0)

    def test_empty_key_skipped(self):
        self.assertEqual(BR.group_triggers([BR.GroupRow("cpf", "", D(5))]), [])

    def test_seen_skip(self):
        r = BR.GroupRow("cpf", "123", D(4))
        self.assertTrue(BR.should_skip_group({BR.seen_key("7x-1", r): 4}, "7x-1", r))
        self.assertFalse(BR.should_skip_group({BR.seen_key("7x-1", r): 3}, "7x-1", r))
        self.assertFalse(BR.should_skip_group({}, "7x-1", r))


class Diff(unittest.TestCase):
    def test_all_equal_bans_enabled_only(self):
        d = BR.evaluate_group(accs(("30", "启用"), ("30", "启用"), ("30", "禁用")))
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(d.to_ban, ["1729000000", "1729000001"])
        self.assertEqual(d.already_disabled, 1)

    def test_diff_under_50_bans(self):
        d = BR.evaluate_group(accs(("100", "启用"), ("120", "启用"), ("149.99", "启用")))
        self.assertEqual((d.action, len(d.to_ban)), (BR.BAN, 3))

    def test_exactly_50_bans(self):
        d = BR.evaluate_group(accs(("100", "启用"), ("150", "启用"), ("120", "启用")))
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(d.diff, D(50))

    def test_over_50_not_banned(self):
        d = BR.evaluate_group(accs(("100", "启用"), ("150.01", "启用"), ("120", "启用")))
        self.assertEqual(d.action, BR.RANGE)
        self.assertEqual(d.to_ban, [])

    def test_range_vs_too_far(self):
        # 2026-12-09e：0 充值账号完全当不存在，所以这里用 0.01/0.005（>0）代替原来的 0，差值边界不变
        self.assertEqual(BR.evaluate_group(accs(("0.01", "启用"), ("120", "启用"), ("60", "启用"))).action, BR.RANGE)
        self.assertEqual(BR.evaluate_group(accs(("0.005", "启用"), ("120.01", "启用"), ("60", "启用"))).action, BR.TOO_FAR)
        # 原来的 0：剔除后只剩 2 个充过值的 -> 不足 3 个，不禁
        self.assertEqual(BR.evaluate_group(accs(("0", "启用"), ("120", "启用"), ("60", "启用"))).action, BR.ZERO_TOO_FEW)

    def test_diff_uses_whole_group_including_disabled(self):
        # 启用的都是 100，但已禁用的那个是 200 -> 全组差 100 > 50 -> 不禁
        d = BR.evaluate_group(accs(("100", "启用"), ("100", "启用"), ("200", "禁用")))
        self.assertEqual((d.action, d.diff), (BR.RANGE, D(100)))
        # 已禁用的在 50 以内 -> 禁启用的
        d = BR.evaluate_group(accs(("100", "启用"), ("100", "启用"), ("140", "禁用")))
        self.assertEqual((d.action, len(d.to_ban), d.diff), (BR.BAN, 2, D(40)))

    def test_empty_or_no_data_only_record(self):
        for bad in ("", "暂无数据", "-"):
            d = BR.evaluate_group(accs(("30", "启用"), (bad, "启用"), ("30", "启用")))
            self.assertEqual(d.action, BR.EMPTY, bad)
            self.assertEqual(d.to_ban, [])

    def test_all_disabled(self):
        d = BR.evaluate_group(accs(("30", "禁用"), ("30", "禁用")))
        self.assertEqual(d.action, BR.ALL_DISABLED)

    def test_unreadable(self):
        self.assertEqual(BR.evaluate_group(accs(("30", "启用"))).action, BR.UNREADABLE)
        self.assertEqual(BR.evaluate_group(accs(("30", "启用"), ("30", "启用")), expected_count=3).action, BR.UNREADABLE)
        self.assertEqual(BR.evaluate_group(accs(("30", "启用"), ("30", "启用")), list_total=5).action, BR.UNREADABLE)
        self.assertEqual(BR.evaluate_group(accs(("30", ""), ("30", "启用"))).action, BR.UNREADABLE)

    def test_thousands_separator(self):
        d = BR.evaluate_group(accs(("1,000.00", "启用"), ("1,020.00", "启用")))
        self.assertEqual(d.diff, D(20))


class Protect(unittest.TestCase):
    def test_account_ge_500_protected_others_banned(self):
        d = BR.evaluate_group(accs(("500", "启用"), ("520", "启用"), ("480", "启用")))
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(d.to_ban, ["1729000002"])
        self.assertEqual(sorted(u for u, _ in d.protected), ["1729000000", "1729000001"])

    def test_exactly_500_protected(self):
        d = BR.evaluate_group(accs(("500", "启用"), ("500", "启用"), ("480", "启用")))
        self.assertEqual(d.to_ban, ["1729000002"])
        self.assertEqual([a for _, a in d.protected], [D(500), D(500)])

    def test_499_99_not_protected(self):
        d = BR.evaluate_group(accs(("499.99", "启用"), ("499.99", "启用")))
        self.assertEqual((d.action, len(d.to_ban), d.protected), (BR.BAN, 2, []))

    def test_all_protected(self):
        d = BR.evaluate_group(accs(("510", "启用"), ("510", "启用"), ("520", "启用")))
        self.assertEqual(d.action, BR.PROTECTED)
        self.assertEqual(d.to_ban, [])
        self.assertEqual(len(d.protected), 3)

    def test_disabled_500_not_listed_as_protected(self):
        d = BR.evaluate_group(accs(("500", "禁用"), ("480", "启用"), ("490", "启用")))
        self.assertEqual(d.to_ban, ["1729000001", "1729000002"])
        self.assertEqual(d.protected, [])

    def test_protect_does_not_apply_when_diff_over_50(self):
        d = BR.evaluate_group(accs(("500", "启用"), ("100", "启用"), ("100", "启用")))
        self.assertEqual((d.action, d.to_ban, d.protected), (BR.TOO_FAR, [], []))

    def test_group_mode(self):
        d = BR.evaluate_group(accs(("500", "启用"), ("480", "启用"), ("490", "启用")), protect_mode="group")
        self.assertEqual(d.action, BR.PROTECTED)
        self.assertEqual(d.to_ban, [])
        d = BR.evaluate_group(accs(("400", "启用"), ("450", "启用"), ("430", "启用")), protect_mode="group")
        self.assertEqual((d.action, len(d.to_ban)), (BR.BAN, 3))

    def test_exclusive_threshold(self):
        d = BR.evaluate_group(accs(("500", "启用"), ("500", "启用")), protect_inclusive=False)
        self.assertEqual((d.action, len(d.to_ban)), (BR.BAN, 2))

    def test_custom_limits(self):
        d = BR.evaluate_group(accs(("100", "启用"), ("160", "启用")), diff_limit=D(60))
        self.assertEqual(d.action, BR.BAN)


class PlatformDate(unittest.TestCase):
    def test_utc_plus_0(self):
        # 亚美尼亚 12-09 02:00（UTC+4）= 平台 12-08 22:00 -> 平台还是 8 号
        yerevan = timezone(timedelta(hours=4))
        now = datetime(2026, 12, 9, 2, 0, tzinfo=yerevan)
        self.assertEqual(BR.platform_today(now), "2026-12-08")
        self.assertEqual(BR.platform_today(datetime(2026, 12, 8, 23, 59, tzinfo=timezone.utc)), "2026-12-08")
        self.assertEqual(BR.platform_today(datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)), "2026-12-09")

    def test_needs_tz(self):
        with self.assertRaises(ValueError):
            BR.platform_today(datetime(2026, 12, 8, 10, 0))


if __name__ == "__main__":
    unittest.main()
