# -*- coding: utf-8 -*-
import json, os, re, sys, tempfile, unittest
from datetime import datetime
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR




class Sites(unittest.TestCase):
    def test_parse(self):
        text = "\ufeff# 注释\n9n-000000\n\n  f12-000000  # 尾注释\nhttps://zx7-000000.example.invalid/?#/layout/payment/paymentWithdraw\n" \
               "t7c-000000.example.invalid (http://t7c-000000.example.invalid/)\n#r9-000000\n9n-000000\nbad site!\nx.tadagana-1\n"
        sites, bad = B.parse_sites_text(text, "example.invalid")
        self.assertEqual(sites, ["9n-000000", "f12-000000", "zx7-000000", "t7c-000000"])
        self.assertEqual(len(bad), 2)

    def test_forbidden_host(self):
        with self.assertRaises(ValueError):
            B.parse_site_line("saas-mx1")

    def test_default_sites_file(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        sites, bad = B.load_sites(cfg)
        # 仓库里不放真实站点名：只检查 sites.txt 能读出站点、没有坏行、没有重复、站点代码格式对
        self.assertTrue(sites)
        self.assertEqual(len(set(sites)), len(sites))
        self.assertEqual(bad, [])


class ConfigSafety(unittest.TestCase):
    def test_shipped_config_is_live(self):
        """实禁可用版出厂开关"""
        cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
        self.assertTrue(cfg["live_reject"])
        self.assertTrue(cfg["live_ban"])
        self.assertTrue(cfg["ban_calibrated"])
        self.assertTrue(cfg["live_once_with_config"])
        self.assertTrue(cfg["related_read_calibrated"])      # 2026-12-08 已在 7x 真页面对过（只读）
        self.assertFalse(cfg["related_ban_needs_confirm"])    # 关联列表里批量禁用点了即生效，校准绝不能点
        self.assertEqual(cfg["texts"]["ban_confirm_button"], "确认禁用")
        self.assertEqual(cfg["texts"]["multiplier_accept"], ["2.00"])
        self.assertNotIn("btn_batch_approve", cfg["selectors"])

    def test_protection_rules_unchanged(self):
        cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
        self.assertEqual(cfg["diff_limit"], 50)              # 差值 >= 50 不禁（正好 50 不禁）
        self.assertEqual(cfg["count_threshold"], 3)
        self.assertTrue(cfg["related_count_must_match"])

    def test_live_ban_needs_calibrated(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        cfg["live_ban"] = True
        cfg["ban_calibrated"] = False
        bot = B.BanBot(cfg, ctx=None, live_reject=False, live_ban=True)
        self.assertFalse(bot.live_ban)          # ban_calibrated=false -> 还是关
        cfg["ban_calibrated"] = True
        self.assertTrue(B.BanBot(cfg, ctx=None, live_reject=False, live_ban=True).live_ban)

    def test_readonly_never_rejects_or_bans(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        bot = B.BanBot(cfg, ctx=None, live_reject=False, live_ban=False)
        with self.assertRaises(B.FatalStop):
            bot.reject_one(None, "9n-000000", BR.Order(uid="1"), B.SiteBan("9n-000000"))
        with self.assertRaises(B.FatalStop):
            bot.ban_accounts(None, "9n-000000", ["1"], B.GroupRecord("9n-000000", "1", "ip", 3), B.SiteBan("9n-000000"))

    def test_calibrate_never_clicks_related_ban_button(self):
        """关联列表弹窗的批量禁用点了就直接禁（无确认框）：校准只能勾选，绝不能点。"""
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        bot = B.BanBot(cfg, ctx=None, live_reject=False, live_ban=False, calibrate_ban=True)
        clicked = []
        bot._tick_accounts = lambda view, uids: None
        bot._open_ban_confirm = lambda view: clicked.append("open") or (None, "x")
        bot.click_button = lambda *a, **k: clicked.append("click")
        bot.uncheck_all = lambda *a, **k: None
        bot._write_log = lambda *a, **k: "x.json"

        class Loc:
            def get_by_role(self, *a, **k): return self
            def count(self): return 1
            @property
            def first(self): return self
            def is_enabled(self): return True

        class Page:
            def locator(self, *_): return Loc()

        class View:
            page = Page()
            root_sel = "r"
        rec = B.GroupRecord("7x-000000", "1", "ip", 3)
        bot.ban_calibrate(View(), "7x-000000", ["1"], rec, B.SiteBan("7x-000000"))
        self.assertEqual(clicked, [])

    def test_click_button_forbidden_words(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        bot = B.BanBot(cfg, ctx=None, live_reject=True, live_ban=True)
        for t in ("批量通过", "批量没收", "封号", "解封", "重置", "启用", "批量启用"):
            with self.assertRaises(B.FatalStop, msg=t):
                bot.click_button(None, t)
        with self.assertRaises(B.FatalStop):
            bot.click_button(None, "批量禁用")            # 不在禁用流程里


class Parsing(unittest.TestCase):
    def setUp(self):
        self.cfg = B.load_config(os.path.join(HERE, "config.json"))

    def test_orders_by_header(self):
        headers = ["", "平台订单号", "UID", "用户类型", "账号状态", "提现金额", "同IP数", "同设备数", "同CPF数", "状态", "操作"]
        rows = [["", "out1", "1729 0001 1234", "新用户", "禁用", "30.00", "5", "1", "-", "待审核", ""],
                ["展开"]]
        os_ = B.parse_orders(headers, rows, self.cfg["columns"])
        self.assertEqual(len(os_), 1)
        o = os_[0]
        self.assertEqual((o.uid, o.order_no, o.amount, o.ip, o.cpf), ("172900011234", "out1", D("30.00"), D(5), None))
        self.assertEqual(o.key, "out1|172900011234|30.00")

    def test_orders_missing_col(self):
        with self.assertRaises(B.HeaderError):
            B.parse_orders(["UID", "状态"], [], self.cfg["columns"])

    def test_related(self):
        headers = ["", "会员ID", "充值金额", "账号状态"]
        rows = [["", "1729000111", "20.00", "启用"], ["", "1729000222", "暂无数据", "禁用"]]
        a = B.parse_related(headers, rows, self.cfg["related_columns"])
        self.assertEqual([(x.uid, x.deposit, x.disabled) for x in a], [("1729000111", D("20.00"), False), ("1729000222", None, True)])

    def test_related_prefers_first_alias(self):
        headers = ["UID", "充值金额", "账号状态", "状态"]
        a = B.parse_related(headers, [["1729000111", "20", "禁用", "在线"]], self.cfg["related_columns"])
        self.assertTrue(a[0].disabled)


class Report(unittest.TestCase):
    def test_live_report_totals_and_tail(self):
        t0, t1 = datetime(2026, 12, 5, 0, 5), datetime(2026, 12, 5, 0, 9)
        g = B.GroupRecord("9n-000000", "1729000111", "ip", 3,
                          BR.evaluate_group([BR.Account("1", "20", "启用"), BR.Account("2", "20", "启用"), BR.Account("3", "20", "禁用")], 3),
                          banned=2)
        g30 = B.GroupRecord("9n-000000", "1729000999", "cpf", 3,
                            BR.evaluate_group([BR.Account("1", "10", "启用"), BR.Account("2", "60", "启用"), BR.Account("3", "20", "启用")], 3))
        r1 = B.SiteBan("9n-000000", rejected=[("1729000555", "out9")], groups=[g, g30])
        r2 = B.SiteBan("f12-000000", rejected=[("1729000666", "out8"), ("1729000777", "out7")])
        r3 = B.SiteBan("zx7-000000", skipped="需要登录")
        rep = B.format_report(7, t0, t1, [r1, r2, r3], True, True, True)
        self.assertTrue(rep.startswith("第7圈：00:05–00:09（亚美尼亚时间）"))
        self.assertIn("- 9n：禁了 2 个号，驳回 1 单", rep)
        self.assertIn("- f12：禁了 0 个号，驳回 2 单", rep)
        self.assertIn("合计：禁了 2 个号，驳回 3 单。", rep)
        self.assertIn("全组充值 20、20、20，差值 0，新禁 2 个（1 个原来就禁用）", rep)
        self.assertIn("UID 1729000555 单号 out9", rep)
        self.assertIn("正好差 50", rep)
        self.assertNotIn("正好差 30", rep)
        self.assertIn("zx7：这圈跳过（需要登录）", rep)
        self.assertTrue(rep.rstrip().endswith("第8圈已经开始了。"))
        self.assertNotIn("只看模式", rep)

    def test_readonly_report(self):
        t = datetime(2026, 12, 5, 1, 0)
        g = B.GroupRecord("9n-000000", "1729000111", "device", 4,
                          BR.evaluate_group([BR.Account(str(i), "20", "启用") for i in range(4)], 4), probe=True)
        r = B.SiteBan("9n-000000", planned_rejects=[("1729000555", "out9")], groups=[g], unopened=3)
        rep = B.format_report(1, t, t, [r], False, False, False)
        self.assertIn("只看模式", rep)
        self.assertIn("合计：禁了 0 个号，驳回 0 单。", rep)
        self.assertIn("该禁 4 个号", rep)
        self.assertIn("该驳回 1 单", rep)
        self.assertIn("该禁 4 个，没点", rep)
        self.assertIn("3 组这圈没打开", rep)
        self.assertNotIn("已经开始了", rep)

    def test_report_file_bom_then_append(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "APEX同号禁用报告.txt")
            B.append_report_txt(p, "第1圈：中文")
            B.append_report_txt(p, "第2圈：中文")
            raw = open(p, "rb").read()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(raw.count(b"\xef\xbb\xbf"), 1)
            self.assertIn("第2圈".encode("utf-8"), raw)

    def test_default_report_name(self):
        self.assertTrue(B.default_report_txt_path().endswith("APEX同号禁用报告.txt"))


class Batch(unittest.TestCase):
    def test_bats_gbk_crlf(self):
        """中文文件名的 .bat：内容 GBK(cp936)、无 BOM、换行 CRLF；不带 chcp 65001（中文 Windows 默认 936 代码页，避免乱码）。"""
        bats = [n for n in os.listdir(HERE) if n.endswith(".bat")]
        self.assertEqual(sorted(bats), sorted(EXPECTED_BATS))
        for n in bats:
            raw = open(os.path.join(HERE, n), "rb").read()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), n)
            raw.decode("cp936")
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), n)
            self.assertTrue(raw.endswith(b"\r\n"), n)
            self.assertNotIn(b"chcp 65001", raw, n)

    def test_bats_reference_new_chinese_names_only(self):
        old = ["install.bat", "start.bat", "start-ban-loop.bat", "stop-ban.bat", "start-readonly.bat", "run-tests.bat",
               "turn-on-reject.bat", "turn-on-ban.bat", "turn-off-live.bat", "turn-on-related-read.bat",
               "calibrate-ban-dialog.bat"]
        for n in os.listdir(HERE):
            if n.endswith(".bat"):
                txt = open(os.path.join(HERE, n), encoding="cp936").read()
                for o in old:
                    self.assertNotIn(o, txt, f"{n} 还引用旧名 {o}")
                for m in re.findall(r'call "%~dp0([^"]+)"', txt):
                    self.assertIn(m, EXPECTED_BATS, f"{n} 调用了不存在的 {m}")


EXPECTED_BATS = ["安装.bat", "开始运行.bat", "循环运行.bat", "停止.bat", "只看模式.bat", "自测.bat", "开启驳回.bat",
                 "开启禁用.bat", "关闭驳回和禁用.bat", "开启关联列表读取.bat", "校准禁用确认框.bat", "一键升级.bat"]


if __name__ == "__main__":
    unittest.main()


class LiveOnce(unittest.TestCase):
    """实禁版：--once 按开关实驳回/实禁；--readonly 和 --calibrate-ban 永远只看。"""
    class A:
        def __init__(self, once=False, calibrate_ban=False, readonly=False, loop=False):
            self.once, self.calibrate_ban, self.readonly, self.loop = once, calibrate_ban, readonly, loop

    def cfg(self):
        return B.load_config(os.path.join(HERE, "config.json"))

    def test_live_version_once_is_live(self):
        self.assertEqual(B.decide_live(self.cfg(), self.A(once=True)), (True, True, True))

    def test_readonly_copy_once_never_live(self):
        cfg = self.cfg()
        cfg["live_once_with_config"] = False
        self.assertEqual(B.decide_live(cfg, self.A(once=True))[1:], (False, False))
        cfg.pop("live_once_with_config")
        self.assertEqual(B.decide_live(cfg, self.A(once=True))[1:], (False, False))

    def test_force_readonly_flag(self):
        self.assertEqual(B.decide_live(self.cfg(), self.A(once=True, readonly=True))[1:], (False, False))
        self.assertEqual(B.decide_live(self.cfg(), self.A(readonly=True))[1:], (False, False))

    def test_calibrate_never_live(self):
        self.assertEqual(B.decide_live(self.cfg(), self.A(calibrate_ban=True))[1:], (False, False))
        self.assertEqual(B.decide_live(self.cfg(), self.A(once=True, calibrate_ban=True))[1:], (False, False))

    def test_loop_follows_switches(self):
        self.assertEqual(B.decide_live(self.cfg(), self.A(loop=True))[1:], (True, True))
        cfg = self.cfg()
        cfg["live_ban"] = False
        self.assertEqual(B.decide_live(cfg, self.A(loop=True))[1:], (True, False))
        cfg = self.cfg()
        cfg["live_reject"] = False
        self.assertEqual(B.decide_live(cfg, self.A(once=True))[1:], (False, True))


class ZeroReportAndBanFlow(unittest.TestCase):
    def test_report_shows_zero_too_few_and_zero_excluded_ban(self):
        t0, t1 = datetime(2026, 12, 5, 0, 5), datetime(2026, 12, 5, 0, 9)
        few = B.GroupRecord("9n-000000", "1729000001", "ip", 4,
                            BR.evaluate_group([BR.Account(str(i), d, "启用") for i, d in enumerate(("10", "10", "0", "0"))], 4))
        ok = B.GroupRecord("9n-000000", "1729000002", "cpf", 4,
                           BR.evaluate_group([BR.Account(str(i), d, "启用") for i, d in enumerate(("10", "10", "10", "0"))], 4))
        ok.ban_targets = ["0", "1", "2"]
        ok.zero_skipped = ["3"]
        ok.zero_checked = True
        rep = B.format_report(1, t0, t1, [B.SiteBan("9n-000000", groups=[few, ok])], True, True, False)
        self.assertIn("有 0 充值账号被剔除、且这组没禁", rep)
        self.assertIn("剔除 2 个 0 充值账号后只剩 2 个充过值的", rep)
        self.assertIn("因 0 充值剔除 1 个（UID 3）后剩 3 个充过值的", rep)

    def test_ban_accounts_strips_zero_on_reread_and_ticks_only_nonzero(self):
        bot = B.BanBot.__new__(B.BanBot)
        bot.live_ban = True
        bot.cfg = {"count_threshold": 3, "related_ban_needs_confirm": False}
        bot.sel = {"related_row_checkbox": "x"}
        bot.uncheck_all = lambda *a, **k: None
        before = [BR.Account("1", "10", "启用"), BR.Account("2", "0", "启用"),
                  BR.Account("3", "10", "启用"), BR.Account("4", "10", "启用")]
        ticked = []
        bot.read_related = lambda view: (before, None, None, None)
        bot._tick_accounts = lambda view, uids: ticked.append(list(uids)) or "stop here"
        rec = B.GroupRecord("9n-000000", "1", "ip", 4)
        bot.ban_accounts(type("V", (), {"page": None, "root_sel": ""})(), "9n-000000", ["1", "2", "3", "4"], rec, B.SiteBan("9n-000000"))
        self.assertEqual(ticked, [["1", "3", "4"]])
        self.assertEqual(rec.zero_skipped, ["2"])
        self.assertEqual(rec.ban_targets, ["1", "3", "4"])

    def test_ban_accounts_aborts_when_reread_leaves_fewer_than_3(self):
        bot = B.BanBot.__new__(B.BanBot)
        bot.live_ban = True
        bot.cfg = {"count_threshold": 3}
        bot.sel = {"related_row_checkbox": "x"}
        bot.uncheck_all = lambda *a, **k: None
        before = [BR.Account("1", "10", "启用"), BR.Account("2", "0", "启用"),
                  BR.Account("3", "10", "启用"), BR.Account("4", "0", "启用")]
        ticked = []
        bot.read_related = lambda view: (before, None, None, None)
        bot._tick_accounts = lambda view, uids: ticked.append(list(uids)) or None
        rec = B.GroupRecord("9n-000000", "1", "ip", 4)
        bot.ban_accounts(type("V", (), {"page": None, "root_sel": ""})(), "9n-000000", ["1", "2", "3", "4"], rec, B.SiteBan("9n-000000"))
        self.assertEqual(ticked, [])
        self.assertEqual(rec.ban_targets, [])
        self.assertIn("不足 3 个", rec.note)
