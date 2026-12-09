# -*- coding: utf-8 -*-
"""do_site 的流程（浏览器动作全部换成假的）：三个标签（同注册IP / 同设备 / 同手机号，2026-12-09c 起不再有同CPF）挨个看、≥3 才开、只看模式不点禁用、校准前最多开 1 个。"""
import os, sys, unittest
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR


class FakeLoc:
    def count(self): return 0


class FakePage:
    url = "https://7x-000000.example.invalid/?#/layout/memberManage/ipDevice"
    def locator(self, *_a, **_k): return FakeLoc()


class Flow(unittest.TestCase):
    def make(self, related_ok):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        cfg["related_read_calibrated"] = related_ok
        bot = B.BanBot(cfg, ctx=None, live_ban=False)
        bot.log_dir = os.path.join(os.path.dirname(HERE), "nonexistent-logs-for-test")
        bot.calls = []
        bot.tab_rows = {t: [BR.GroupRow(t, f"{t}-a", D(2)), BR.GroupRow(t, f"{t}-b", D(3)), BR.GroupRow(t, f"{t}-c", D(7))]
                        for t, _ in BR.TABS}
        bot.open_site = lambda site: FakePage()
        bot.assert_no_dialog = lambda page: None
        bot.check_fatal = lambda page: None
        bot.select_tab = lambda page, label: bot.calls.append(("tab", label)) or setattr(bot, "cur_tab", label)
        bot.query = lambda page, site, today, res=None, label="": bot.calls.append(("query", today))
        bot.query_no_register_filter = lambda page: bot.calls.append(("query_plain",))
        for t, rows in bot.tab_rows.items():          # 同CPF 按「更新数据时间」=当天 筛：测试里都给当天
            for r in rows:
                r.update_time_raw = bot.platform_date() + " 10:00:00"
        bot._pager_total = lambda page: None

        def read_groups(page, tab, site):
            return bot.tab_rows[tab], {}
        bot.read_groups = read_groups

        def handle_group(page, site, tab, row, res, probe):
            bot.calls.append(("group", tab, row.key, probe))
            res.groups.append(B.GroupRecord(site, tab, row.key, int(row.count), probe=probe))
            return None
        bot.handle_group = handle_group
        return bot

    def test_all_tabs_and_threshold(self):
        bot = self.make(True)
        res = bot.do_site("7x-000000")
        tabs = [c[1] for c in bot.calls if c[0] == "tab"]
        self.assertEqual(tabs, ["同注册IP", "同设备", "同手机号"])
        groups = [c[2] for c in bot.calls if c[0] == "group"]
        self.assertEqual(groups, ["reg_ip-b", "reg_ip-c", "device-b", "device-c", "phone-b", "phone-c"])   # 数量 2 的不开，3 和 7 开
        self.assertTrue(all(c[1] == res.platform_date for c in bot.calls if c[0] == "query"))
        self.assertEqual(res.banned, 0)

    def test_uncalibrated_opens_only_one_group_per_run(self):
        bot = self.make(False)
        res = bot.do_site("7x-000000")
        groups = [c for c in bot.calls if c[0] == "group"]
        self.assertEqual(len(groups), 1)
        self.assertTrue(groups[0][3])           # probe=True
        self.assertGreaterEqual(res.unopened, 5)

    def test_seen_group_skipped(self):
        bot = self.make(True)
        bot.mem_seen[BR.seen_key("7x-000000", bot.tab_rows["phone"][1])] = 3
        res = bot.do_site("7x-000000")
        self.assertNotIn(("group", "phone", "phone-b", False), bot.calls)
        self.assertEqual(res.seen_skipped, 1)

    def test_tab_failure_does_not_stop_other_tabs(self):
        bot = self.make(True)
        orig = bot.read_groups

        def rg(page, tab, site):
            if tab == "device":
                raise B.HeaderError("找不到列 key")
            return orig(page, tab, site)
        bot.read_groups = rg
        res = bot.do_site("7x-000000")
        self.assertTrue(any("同设备" in n for n in res.notes))
        self.assertIn(("group", "phone", "phone-b", False), bot.calls)


if __name__ == "__main__":
    unittest.main()


class FakeView:
    kind = "dialog"
    page = None
    root_sel = "x"


class LiveReach(unittest.TestCase):
    """实禁开关打开后，该禁的组会走到 ban_accounts（用假的 ban_accounts 记录，不点任何东西）。"""

    def run_case(self, accounts, live=True, calibrated=True, once=True):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        cfg["ban_calibrated"] = calibrated
        _, live_ban = B.decide_live(dict(cfg, live_ban=live), type("A", (), {"once": once, "calibrate_ban": False})())
        bot = B.BanBot(cfg, ctx=None, live_ban=live_ban)
        bot.log_dir = os.path.join(os.path.dirname(HERE), "nonexistent-logs-for-test")
        calls = []
        bot.open_group = lambda page, site, tab, row, res: FakeView()
        bot.close_related = lambda view, site: None
        bot.read_related = lambda view: (accounts, len(accounts), "", None)
        bot.ban_accounts = lambda view, site, uids, rec, res: calls.append(list(uids))
        res = B.SiteBan("7x-000000")
        bot.handle_group(None, "7x-000000", "reg_ip", BR.GroupRow("reg_ip", "1.2.3.4", D(len(accounts))), res, False)
        return calls, res.groups[0]

    @staticmethod
    def acc(uid, dep, status="启用"):
        return BR.Account(uid=uid, deposit_raw=dep, status_raw=status)

    def test_reaches_ban_with_protected_excluded(self):
        calls, rec = self.run_case([self.acc("1001", "470"), self.acc("1002", "480"), self.acc("1003", "500")])
        self.assertEqual(calls, [["1001", "1002"]])          # 500 被保护，不进禁用名单
        self.assertEqual(rec.decision.action, BR.BAN)

    def test_protection_rules_hold(self):
        self.assertEqual(self.run_case([self.acc("1", "10"), self.acc("2", "10"), self.acc("3", "61")])[0], [])   # 差值>50
        self.assertEqual(self.run_case([self.acc("1", "10"), self.acc("2", ""), self.acc("3", "10")])[0], [])     # 金额空
        self.assertEqual(self.run_case([self.acc("1", "10", "禁用"), self.acc("2", "10", "禁用"), self.acc("3", "10", "禁用")])[0], [])  # 全已禁
        self.assertEqual(self.run_case([self.acc("1", "500"), self.acc("2", "500"), self.acc("3", "500")])[0], [])  # 全被保护

    def test_readonly_paths_do_not_reach_ban(self):
        accs = [self.acc("1", "10"), self.acc("2", "10"), self.acc("3", "10")]
        self.assertEqual(self.run_case(accs, live=False)[0], [])
        self.assertEqual(self.run_case(accs, calibrated=False)[0], [])
