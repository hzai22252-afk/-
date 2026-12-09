# -*- coding: utf-8 -*-
"""脚本一 规则②（新用户充提比直接禁）的测试。"""
import os, sys, unittest
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ban_rules as BR
import apex_ban as B
from ban_rules import Order as O

AMTS = [30, 40, 50, 70, 80, 110, 120, 130, 150, 170, 200, 250, 510]


def o(**kw):
    base = dict(uid="1729000111", order_no="o1", status="待审核", acct_status="启用", user_type="新用户", amount=D(50),
                deposit_today=D(50), deposit_count=D(2), total_deposit=D(50), total_withdraw=D(75))
    base.update(kw)
    return O(**base)


class Rule2(unittest.TestCase):
    def test_all_conditions_ban(self):
        self.assertIsNotNone(BR.new_user_ban_reason(o()))

    def test_every_set_value_works(self):
        for a in AMTS:
            self.assertIsNotNone(BR.new_user_ban_reason(o(deposit_today=D(a), total_deposit=D(a), total_withdraw=D(a) * D("1.5"))), a)

    def test_value_not_in_set_ignored(self):
        # 100 不在集合里：就算提 150 也不处理
        self.assertIsNone(BR.new_user_ban_reason(o(deposit_today=D(100), total_deposit=D(100), total_withdraw=D(150))))
        self.assertIsNone(BR.new_user_ban_reason(o(deposit_today=D(60), total_deposit=D(60), total_withdraw=D(900))))

    def test_both_today_and_total_must_be_in_set(self):
        self.assertIsNone(BR.new_user_ban_reason(o(deposit_today=D(50), total_deposit=D(100), total_withdraw=D(900))))
        self.assertIsNone(BR.new_user_ban_reason(o(deposit_today=D(100), total_deposit=D(50), total_withdraw=D(900))))
        self.assertIsNotNone(BR.new_user_ban_reason(o(deposit_today=D(50), total_deposit=D(110), total_withdraw=D(165))))

    def test_withdraw_boundary_1_5x(self):
        self.assertIsNotNone(BR.new_user_ban_reason(o(total_withdraw=D("75"))))       # 正好 1.5 倍 -> 禁
        self.assertIsNotNone(BR.new_user_ban_reason(o(total_withdraw=D("75.01"))))
        self.assertIsNone(BR.new_user_ban_reason(o(total_withdraw=D("74.99"))))
        self.assertIsNone(BR.new_user_ban_reason(o(total_withdraw=D("0"))))

    def test_deposit_count_exactly_2(self):
        for n in (0, 1, 3, 4):
            self.assertIsNone(BR.new_user_ban_reason(o(deposit_count=D(n))), n)
        self.assertIsNone(BR.new_user_ban_reason(o(deposit_count=None)))

    def test_new_user_only(self):
        self.assertIsNone(BR.new_user_ban_reason(o(user_type="老用户")))
        self.assertIsNone(BR.new_user_ban_reason(o(user_type="网红")))
        self.assertIsNone(BR.new_user_ban_reason(o(user_type="")))

    def test_unreadable_numbers_not_banned(self):
        for k in ("deposit_today", "total_deposit", "total_withdraw"):
            self.assertIsNone(BR.new_user_ban_reason(o(**{k: None})), k)

    def test_candidates_only_pending_and_enabled_and_unique(self):
        rows = [o(uid="1", order_no="a"), o(uid="2", order_no="b", acct_status="禁用"), o(uid="3", order_no="c", status="已通过"),
                o(uid="1", order_no="d"), o(uid="4", order_no="e", deposit_count=D(1))]
        got = BR.new_user_ban_candidates(rows)
        self.assertEqual([c.order.uid for c in got], ["1"])
        self.assertEqual(got[0].tag, "new_user")
        self.assertIn("1.5", got[0].detail)

    def test_can_be_switched_off(self):
        self.assertEqual(BR.direct_ban_candidates([o()], "待审核", {"enabled": False}), [])
        self.assertEqual(len(BR.direct_ban_candidates([o()], "待审核", {"enabled": True})), 1)

    def test_config_values_used(self):
        cfg = {"amounts": [100], "today_count": 2, "ratio": 2}
        r = o(deposit_today=D(100), total_deposit=D(100), total_withdraw=D(199))
        self.assertEqual(BR.direct_ban_candidates([r], "待审核", cfg), [])
        r = o(deposit_today=D(100), total_deposit=D(100), total_withdraw=D(200))
        self.assertEqual(len(BR.direct_ban_candidates([r], "待审核", cfg)), 1)


class Wiring(unittest.TestCase):
    def setUp(self):
        self.cfg = B.load_config(os.path.join(HERE, "config.json"))

    def test_config_has_rule2_and_no_9n_special(self):
        nu = self.cfg["new_user_rule"]
        self.assertEqual(nu["amounts"], AMTS)
        self.assertEqual((nu["today_count"], nu["ratio"], nu["enabled"]), (2, 1.5, True))
        self.assertNotIn("site_special", self.cfg)

    def test_parse_orders_new_columns(self):
        h = ["", "UID", "平台订单号", "状态", "账号状态", "用户类型", "提现金额", "今日充值", "今日充值次数", "总充值", "总提现",
             "同IP数", "同设备数", "同CPF数", "操作"]
        row = ["", "1729 0001 1234", "p1", "待审核", "启用", "新用户", "80.00", "50.00", "2", "50.00", "75.00", "1", "1", "1", ""]
        r = B.parse_orders(h, [row], self.cfg["columns"])[0]
        self.assertEqual((r.deposit_today, r.deposit_count, r.total_deposit, r.total_withdraw),
                         (D(50), D(2), D(50), D(75)))
        self.assertIsNotNone(BR.new_user_ban_reason(r))       # 提现金额 80 ≠ 总提现 75：用的是总提现

    def test_missing_columns(self):
        h = ["UID", "用户类型", "今日充值", "总充值"]
        self.assertEqual(B.missing_columns(h, self.cfg["columns"], B.RULE2_COLUMNS), ["deposit_count", "total_withdraw"])

    def test_direct_candidates_missing_column_notes(self):
        bot = B.BanBot(self.cfg, ctx=None, live_reject=False, live_ban=False)
        bot.last_headers = ["UID", "用户类型", "今日充值", "总充值"]
        res = B.SiteBan("x7-1")
        self.assertEqual(bot.direct_candidates([o()], res), [])
        self.assertTrue(any("规则②" in n and "没跑" in n for n in res.notes))

    def test_direct_candidates_ok(self):
        bot = B.BanBot(self.cfg, ctx=None, live_reject=False, live_ban=False)
        bot.last_headers = ["UID", "用户类型", "今日充值", "今日充值次数", "总充值", "总提现", "总代", "渠道"]
        res = B.SiteBan("9n-000000")
        got = bot.direct_candidates([o(uid="1"), o(uid="2", user_type="老用户")], res)
        self.assertEqual([(g.order.uid, g.tag) for g in got], [("1", "new_user")])
        self.assertEqual(res.notes, [])

    def test_readonly_never_direct_bans(self):
        bot = B.BanBot(self.cfg, ctx=None, live_reject=False, live_ban=False)
        with self.assertRaises(B.FatalStop):
            bot.direct_ban_main(None, "9n-000000", [BR.DirectBan(o(), "new_user", "x")], B.SiteBan("9n-000000"))

    def test_live_ban_needs_calibrated(self):
        cfg = dict(self.cfg, live_ban=True, ban_calibrated=False)
        self.assertFalse(B.BanBot(cfg, ctx=None, live_reject=False, live_ban=True).live_ban)

    def test_report_lists_direct(self):
        from datetime import datetime
        r = B.SiteBan("9n-000000")
        r.direct_planned = [BR.DirectBan(o(uid="55"), "new_user", "新用户…理由")]
        txt = B.format_report(1, datetime(2026, 12, 8, 10, 0), datetime(2026, 12, 8, 10, 5), [r], False, False, False)
        self.assertIn("直接禁用", txt)
        self.assertIn("UID 55", txt)
        self.assertIn("该禁，没点", txt)
        self.assertIn("该禁 1 个号", txt)
        r.direct_planned = []
        r.direct_banned = [BR.DirectBan(o(uid="55"), "new_user", "理由")]
        txt = B.format_report(1, datetime(2026, 12, 8, 10, 0), datetime(2026, 12, 8, 10, 5), [r], False, True, False)
        self.assertIn("合计：禁了 1 个号", txt)
        self.assertIn("已禁用", txt)


if __name__ == "__main__":
    unittest.main()


class No9nSpecial(unittest.TestCase):
    def test_9n_channel_style_order_not_directly_banned(self):
        # 9n 老用户：即使以后表格有渠道列，也没有渠道直接禁用
        self.assertFalse(hasattr(BR, "DEFAULT_SITE_SPECIAL"))
        # 9n 不在渠道黑名单里：即使渠道号和别站黑名单一样也不禁
        self.assertEqual(BR.site_channel_ban_candidates([o(uid="1729000998", channel="23858")], "9n", "待审核", {}), [])
        self.assertEqual(BR.direct_ban_candidates([o(uid="1729000999", user_type="老用户")], "待审核", {}), [])
