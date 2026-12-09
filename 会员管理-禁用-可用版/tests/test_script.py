# -*- coding: utf-8 -*-
import json, os, sys, tempfile, unittest
from datetime import datetime
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR


def cfg_path():
    return os.path.join(HERE, "config.json")


class Sites(unittest.TestCase):
    def test_all_40_sites(self):
        cfg = B.load_config(cfg_path())
        sites, bad = B.load_sites(cfg)
        # 仓库里不放真实站点名：只检查 sites.txt 能读出站点、没有坏行、没有重复、网址拼法对
        self.assertTrue(sites)
        self.assertEqual(len(set(sites)), len(sites))
        self.assertEqual(bad, [])
        self.assertEqual(B.site_url(cfg, sites[0]), f"https://{sites[0]}.{cfg['base_domain']}/?#/layout/memberManage/ipDevice")

    def test_parse(self):
        text = "# c\n7x-000000\nhttps://7x-000000.example.invalid/?#/layout/memberManage/ipDevice\nx.tadagana-1\nbad site!\n"
        sites, bad = B.parse_sites_text(text, "example.invalid")
        self.assertEqual(sites, ["7x-000000"])
        self.assertEqual(len(bad), 2)


class ConfigSafety(unittest.TestCase):
    def setUp(self):
        self.cfg = json.load(open(cfg_path(), encoding="utf-8"))

    def test_shipped_readonly(self):
        # 实禁版出厂：开关打开。related_read_calibrated 是只读读取校准。
        for k in ("live_ban", "ban_calibrated", "live_once_with_config"):
            self.assertTrue(self.cfg[k], k)
        self.assertTrue(self.cfg["related_read_calibrated"])
        self.assertNotIn("live_reject", self.cfg)

    def test_rule_numbers(self):
        c = self.cfg
        self.assertEqual((c["count_threshold"], c["diff_limit"], c["protect_min"], c["protect_inclusive"], c["protect_mode"]),
                         (3, 50, 500, True, "account"))
        self.assertEqual((c["range_report_max"], c["platform_utc_offset_hours"]), (120, -3))
        self.assertEqual(c["timezone"], "Asia/Yerevan")

    def test_three_tabs_configured_no_cpf(self):
        self.assertEqual([t for t, _ in BR.TABS], ["reg_ip", "device", "phone"])
        self.assertEqual([l for _, l in BR.TABS], ["同注册IP", "同设备", "同手机号"])
        self.assertNotIn("cpf", self.cfg["tabs"])
        for t, _ in BR.TABS:
            self.assertTrue(self.cfg["tabs"][t]["key"] and self.cfg["tabs"][t]["count"], t)

    def test_live_ban_needs_calibrated(self):
        cfg = B.load_config(cfg_path())
        cfg["live_ban"] = True
        cfg["ban_calibrated"] = False
        self.assertFalse(B.BanBot(cfg, ctx=None, live_ban=True).live_ban)
        cfg["ban_calibrated"] = True
        self.assertTrue(B.BanBot(cfg, ctx=None, live_ban=True).live_ban)

    def test_readonly_never_bans(self):
        cfg = B.load_config(cfg_path())
        bot = B.BanBot(cfg, ctx=None, live_ban=False)
        with self.assertRaises(B.FatalStop):
            bot.ban_accounts(None, "7x-000000", ["1"], B.GroupRecord("7x-000000", "cpf", "1", 3), B.SiteBan("7x-000000"))

    def test_click_button_forbidden_words(self):
        cfg = B.load_config(cfg_path())
        bot = B.BanBot(cfg, ctx=None, live_ban=True)
        for t in ("批量通过", "批量没收", "封号", "解封", "重置", "启用", "批量启用"):
            with self.assertRaises(B.FatalStop, msg=t):
                bot.click_button(None, t)
        with self.assertRaises(B.FatalStop):           # 禁用按钮只许在禁用流程里点
            bot.click_button(None, "批量禁用")


class Parsing(unittest.TestCase):
    def setUp(self):
        self.cfg = B.load_config(cfg_path())

    def test_group_rows_by_header(self):
        h = ["", "注册IP", "用户数", "最近注册时间", "操作"]
        rows = [["", "187.49. 154.155", "5", "2026-12-08 01:00", "查看用户"], ["", "10.0.0.1", "2", "x", "查看用户"], ["展开"]]
        got = B.parse_group_rows(h, rows, B.tab_columns_cfg(self.cfg, "reg_ip"), "reg_ip")
        self.assertEqual([(g.key, g.count) for g in got], [("187.49.154.155", D(5)), ("10.0.0.1", D(2))])
        self.assertEqual([g.dom_index for g in got], [0, 1])

    def test_group_rows_each_tab(self):
        for tab, _ in BR.TABS:
            t = self.cfg["tabs"][tab]
            h = ["", t["key"][0], t["count"][0], "操作"]
            got = B.parse_group_rows(h, [["", "abc", "3", ""]], B.tab_columns_cfg(self.cfg, tab), tab)
            self.assertEqual((got[0].key, got[0].count), ("abc", D(3)), tab)

    def test_group_rows_missing_column(self):
        with self.assertRaises(B.HeaderError):
            B.parse_group_rows(["", "别的列", "操作"], [], B.tab_columns_cfg(self.cfg, "phone"), "phone")

    def test_related(self):
        headers = ["", "会员ID", "充值金额", "账号状态"]
        rows = [["", "1729000111", "20.00", "启用"], ["", "1729000222", "暂无数据", "禁用"]]
        a = B.parse_related(headers, rows, self.cfg["related_columns"])
        self.assertEqual([(x.uid, x.deposit, x.disabled) for x in a], [("1729000111", D("20.00"), False), ("1729000222", None, True)])

    def test_platform_date_method(self):
        bot = B.BanBot(self.cfg, ctx=None, live_ban=False)
        self.assertRegex(bot.platform_date(), r"^\d{4}-\d{2}-\d{2}$")


def make_group(site, tab, key, count, accs, **kw):
    g = B.GroupRecord(site, tab, key, count)
    g.uids = [a.uid for a in accs]
    g.decision = BR.evaluate_group(accs, expected_count=count, **kw)
    return g


class Report(unittest.TestCase):
    T0, T1 = datetime(2026, 12, 8, 10, 0), datetime(2026, 12, 8, 10, 5)

    def A(self, *pairs):
        return [BR.Account(uid=str(1729000000000 + i), deposit_raw=d, status_raw=s) for i, (d, s) in enumerate(pairs)]

    def test_readonly_report_sections_and_red(self):
        r = B.SiteBan("7x-000000", platform_date="2026-12-08")
        r.groups.append(make_group("7x-000000", "reg_ip", "1.1.1.1", 3, self.A(("100", "启用"), ("120", "启用"), ("100", "启用"))))
        r.groups.append(make_group("7x-000000", "device", "dev1", 3, self.A(("510", "启用"), ("500", "启用"), ("480", "启用"))))
        r.groups.append(make_group("7x-000000", "phone", "123", 3, self.A(("10", "启用"), ("90", "启用"), ("20", "启用"))))
        r.groups.append(make_group("7x-000000", "phone", "55", 3, self.A(("10", "启用"), ("500", "启用"), ("20", "启用"))))
        r.groups.append(make_group("7x-000000", "phone", "456", 3, self.A(("10", "启用"), ("", "启用"), ("20", "启用"))))
        txt = B.format_report(1, self.T0, self.T1, [r], False, False)
        self.assertIn("平台日期（注册时间筛的）：2026-12-08", txt)
        self.assertIn("只看模式", txt)
        self.assertIn("该禁 4 个号", txt)
        self.assertIn("UID 1729000000000", txt)                      # 完整 UID 写进播报
        self.assertIn(B.RED_MARK + "保护没禁", txt)
        self.assertTrue(any(l.startswith(B.RED_MARK + "- 7x 同设备「dev1」") and "510" in l for l in txt.split("\n")))
        self.assertIn(B.RED_MARK + "区间组", txt)
        self.assertTrue(any(l.startswith(B.RED_MARK) and "同手机号「123」" in l and "差值 80" in l for l in txt.split("\n")))
        self.assertIn("有空值/暂无数据，只记录", txt)

    def test_live_report_totals(self):
        r = B.SiteBan("7x-000000")
        g = make_group("7x-000000", "reg_ip", "1.1.1.1", 3, self.A(("100", "启用"), ("100", "启用"), ("100", "禁用")))
        g.banned = 2
        r.groups.append(g)
        txt = B.format_report(2, self.T0, self.T1, [r], True, True)
        self.assertIn("- 7x：禁了 2 个号", txt)
        self.assertIn("合计：禁了 2 个号。", txt)
        self.assertIn("新禁 2 个（1 个原来就禁用）", txt)
        self.assertIn("第3圈已经开始了。", txt)
        self.assertNotIn("只看模式", txt)

    def test_live_report_shows_before_after_counts(self):
        r = B.SiteBan("7x-000000")
        g = make_group("7x-000000", "reg_ip", "1.1.1.1", 3, self.A(("100", "启用"), ("100", "启用"), ("100", "禁用")))
        g.banned, g.en_before, g.dis_before, g.en_after, g.dis_after = 2, 2, 1, 0, 3
        r.groups.append(g)
        txt = B.format_report(2, self.T0, self.T1, [r], True, False)
        self.assertIn("禁前 启用 2/禁用 1，禁后核对 启用 0/禁用 3", txt)

    def test_console_and_html_red(self):
        rep = B.RED_MARK + "- 红的\n- 黑的"
        con = B.report_to_console(rep)
        self.assertIn("\x1b[31m", con.split("\n")[0])
        self.assertNotIn("\x1b[31m", con.split("\n")[1])
        html = B.report_to_html(rep)
        self.assertIn("color:#d00", html)
        self.assertEqual(html.count("color:#d00"), 1)

    def test_report_file_bom_then_append(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.txt")
            B.append_report_txt(p, "第1圈")
            B.append_report_txt(p, "第2圈")
            with open(p, "rb") as f:
                raw = f.read()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(raw.count(b"\xef\xbb\xbf"), 1)
            h = B.append_report_html(p, B.RED_MARK + "红")
            self.assertTrue(h.endswith(".html"))
            with open(h, encoding="utf-8") as f:
                self.assertIn("color:#d00", f.read())

    def test_default_report_name(self):
        self.assertTrue(B.default_report_txt_path().endswith("APEX7x同号禁用报告.txt"))


class Batch(unittest.TestCase):
    def test_bats_have_chinese_names(self):
        names = [n for n in os.listdir(HERE) if n.endswith(".bat")]
        for want in ("安装.bat", "开始运行.bat", "循环运行.bat", "停止.bat", "只看模式.bat", "自测.bat",
                     "开启禁用.bat", "关闭禁用.bat", "开启关联列表读取.bat", "校准禁用弹窗.bat"):
            self.assertIn(want, names)
        # 编码/换行/危险字节的检查在 tests/test_bat_gbk.py

    def test_no_bat_turns_reject_on(self):
        for n in os.listdir(HERE):
            if n.endswith(".bat"):
                with open(os.path.join(HERE, n), "rb") as f:
                    self.assertNotIn(b"live_reject", f.read(), n)


if __name__ == "__main__":
    unittest.main()


class LiveOnce(unittest.TestCase):
    class A:
        def __init__(self, once=False, calibrate_ban=False, readonly=False):
            self.once, self.calibrate_ban, self.readonly = once, calibrate_ban, readonly

    def test_live_version_once_is_live(self):
        cfg = B.load_config(cfg_path())
        self.assertEqual(B.decide_live(cfg, self.A(once=True)), (True, True))
        self.assertEqual(B.decide_live(cfg, self.A()), (False, True))

    def test_readonly_copy_once_never_live(self):
        cfg = B.load_config(cfg_path())
        cfg["live_once_with_config"] = False
        self.assertEqual(B.decide_live(cfg, self.A(once=True))[1], False)
        cfg.pop("live_once_with_config")
        self.assertEqual(B.decide_live(cfg, self.A(once=True))[1], False)

    def test_force_readonly_flag(self):
        cfg = B.load_config(cfg_path())
        self.assertFalse(B.decide_live(cfg, self.A(once=True, readonly=True))[1])
        self.assertFalse(B.decide_live(cfg, self.A(readonly=True))[1])

    def test_calibrate_never_live_and_switch_off(self):
        cfg = B.load_config(cfg_path())
        self.assertFalse(B.decide_live(cfg, self.A(once=True, calibrate_ban=True))[1])
        cfg["live_ban"] = False
        self.assertFalse(B.decide_live(cfg, self.A(once=True))[1])
