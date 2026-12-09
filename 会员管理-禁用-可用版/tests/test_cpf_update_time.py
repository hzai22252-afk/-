# -*- coding: utf-8 -*-
"""2026-12-09c：脚本③ 删掉「同CPF」标签（原来同CPF 按「更新数据时间」筛当天，现已不扫 CPF）。
  * TABS 和 config.json 的 tabs 里都没有 cpf；剩下三个标签都是注册时间模式；
  * do_site 只切 同注册IP / 同设备 / 同手机号，不切同CPF、不走 update_time 分支；
  * 禁用规则不变（差值≤50 含50 禁，>50 不禁，≥500 只报，金额空只记录）。"""
import os, sys, tempfile, unittest
from decimal import Decimal as D
from unittest import mock
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR


def A(*pairs):
    return [BR.Account(uid=str(1729000000000 + i), deposit_raw=d, status_raw=s) for i, (d, s) in enumerate(pairs)]


class TabsTests(unittest.TestCase):
    def test_no_cpf_tab(self):
        self.assertEqual([t for t, _ in BR.TABS], ["reg_ip", "device", "phone"])
        self.assertNotIn("cpf", [t for t, _ in BR.TABS])
        self.assertNotIn("同CPF", [l for _, l in BR.TABS])

    def test_config_tabs_no_cpf_and_all_register_time(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        self.assertEqual(list(cfg["tabs"]), ["reg_ip", "device", "phone"])
        for t, _ in BR.TABS:
            self.assertEqual(B.tab_filter_mode(cfg, t), "register_time", t)
        self.assertEqual((cfg["date_source"], cfg["platform_utc_offset_hours"]), ("utc_offset", -3))

    def test_do_site_does_not_visit_cpf(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        cfg["related_read_calibrated"] = True
        bot = B.BanBot(cfg, ctx=None, live_ban=False)
        calls = []

        class L:
            def count(self): return 0

        class P:
            url = "https://x.example.invalid/?#/layout/memberManage/ipDevice"
            def locator(self, *a, **k): return L()
        bot.open_site = lambda s: P()
        bot.assert_no_dialog = lambda p: None
        bot.check_fatal = lambda p: None
        bot.select_tab = lambda p, label: calls.append(("tab", label))
        bot.query = lambda p, site, today, res=None, label="": calls.append(("query_register", label))
        bot.query_no_register_filter = lambda p: calls.append(("query_plain",))
        bot._pager_total = lambda p: None
        bot.read_groups = lambda p, tab, site: ([], {})
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(B.time, "sleep", lambda *_a: None):
            bot.log_dir = tmp
            bot.do_site("x")
        self.assertEqual([c[1] for c in calls if c[0] == "tab"], ["同注册IP", "同设备", "同手机号"])
        self.assertEqual([c[1] for c in calls if c[0] == "query_register"], ["同注册IP", "同设备", "同手机号"])
        self.assertNotIn(("query_plain",), calls)


class RuleTests(unittest.TestCase):
    """禁用规则不变（差值≤50 含50 禁，>50 不禁，≥500 只报，金额空只记录）。"""
    def ev(self, accs):
        return BR.evaluate_group(accs, expected_count=len(accs))

    def test_diff_le_50_ban(self):
        d = self.ev(A(("100", "启用"), ("150", "启用"), ("120", "启用")))
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(len(d.to_ban), 3)

    def test_diff_gt_50_not_ban(self):
        d = self.ev(A(("10", "启用"), ("10", "启用"), ("61", "启用")))
        self.assertNotEqual(d.action, BR.BAN)
        self.assertEqual(d.to_ban, [])

    def test_ge_500_only_reported(self):
        d = self.ev(A(("500", "启用"), ("510", "启用"), ("520", "启用")))
        self.assertEqual(d.to_ban, [])
        self.assertEqual(len(d.protected), 3)

    def test_empty_deposit_only_record(self):
        d = self.ev(A(("100", "启用"), ("暂无数据", "启用"), ("100", "启用")))
        self.assertEqual(d.action, BR.EMPTY)


if __name__ == "__main__":
    unittest.main()
