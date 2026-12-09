# -*- coding: utf-8 -*-
"""注册时间筛选：「今天」按本机本地日期；三个标签都要把起止设成当日。浏览器全部换成假的。"""
import os, sys, unittest
from datetime import datetime, timezone
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR


class FakeDT(datetime):
    """本机本地 2026-12-09 01:30（亚美尼亚 UTC+4）= UTC 2026-12-08 21:30。"""
    @classmethod
    def now(cls, tz=None):
        if tz is not None:
            return datetime(2026, 12, 8, 21, 30, tzinfo=timezone.utc).astimezone(tz)
        return datetime(2026, 12, 9, 1, 30)


class TodayTests(unittest.TestCase):
    def setUp(self):
        self.orig = B.datetime
        B.datetime = FakeDT

    def tearDown(self):
        B.datetime = self.orig

    def cfg(self, **kw):
        c = B.load_config(os.path.join(HERE, "config.json"))
        c.update(kw)
        return c

    def test_shipped_config_is_brazil_utc_minus_3(self):
        c = self.cfg()
        self.assertEqual((c["date_source"], c["platform_utc_offset_hours"]), ("utc_offset", -3))
        # 本机本地 12-09 01:30（亚美尼亚），UTC 12-08 21:30，巴西（UTC-3）12-08 18:30 -> 巴西当天是 12-08
        self.assertEqual(B.today_by_cfg(c), "2026-12-08")
        self.assertEqual(B.BanBot(c, ctx=None, live_ban=False).platform_date(), "2026-12-08")

    def test_brazil_day_flips_at_utc_03(self):
        orig = B.datetime
        class DT(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 9, 2, 59, tzinfo=timezone.utc).astimezone(tz) if tz else datetime(2026, 12, 9, 6, 59)
        B.datetime = DT
        try:
            self.assertEqual(B.today_by_cfg(self.cfg()), "2026-12-08")       # 巴西还是 8 号 23:59
        finally:
            B.datetime = orig
        class DT2(DT):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc).astimezone(tz) if tz else datetime(2026, 12, 9, 7, 0)
        B.datetime = DT2
        try:
            self.assertEqual(B.today_by_cfg(self.cfg()), "2026-12-09")       # 巴西 00:00 进入 9 号
        finally:
            B.datetime = orig

    def test_local_source_still_available(self):
        self.assertEqual(B.today_by_cfg(self.cfg(date_source="local")), "2026-12-09")

    def test_local_ignores_utc_offset(self):
        c = self.cfg(date_source="local", platform_utc_offset_hours=-3)
        self.assertEqual(B.today_by_cfg(c), "2026-12-09")

    def test_utc_offset_compat(self):
        self.assertEqual(B.today_by_cfg(self.cfg(date_source="utc_offset", platform_utc_offset_hours=0)), "2026-12-08")
        self.assertEqual(B.today_by_cfg(self.cfg(date_source="utc_offset", platform_utc_offset_hours=4)), "2026-12-09")

    def test_missing_key_means_local(self):
        c = self.cfg()
        del c["date_source"]
        self.assertEqual(B.today_by_cfg(c), "2026-12-09")


# ---- 假页面：每个标签一个「注册时间」筛选行（同CPF 也有） ----
class FakeInput:
    def __init__(self, page, i): self.page, self.i = page, i
    def click(self, **k): pass
    def fill(self, v): self.page.vals[self.page.tab][self.i] = v
    def input_value(self): return self.page.vals[self.page.tab][self.i]
    def press(self, *_a, **_k): pass


class FakeInputs:
    def __init__(self, page, has_box): self.page, self.has_box = page, has_box
    def count(self): return 2 if self.has_box(self.page.tab) else 0
    def nth(self, i): return FakeInput(self.page, i)


class FakeLoc:
    def __init__(self, page, kind): self.page, self.kind = page, kind
    def filter(self, **k): return FakeLoc(self.page, self.kind)
    def locator(self, sel, **k):
        if "el-range-input" in sel:
            return FakeInputs(self.page, self.page.has_box)
        return FakeLoc(self.page, "x")
    def count(self): return 0


class FakeKeyboard:
    def press(self, *_a): pass


class FakePage:
    url = "https://7x-000000.example.invalid/?#/layout/memberManage/ipDevice"

    def __init__(self, has_box=lambda tab: True):
        self.tab = None
        self.has_box = has_box
        self.vals = {label: ["", ""] for _, label in BR.TABS}   # 切标签后筛选被重置成空
        self.vals.setdefault("同CPF", ["", ""])   # 同CPF 已不在 TABS（2026-12-09c），这里只当一个任意标签名用
        self.keyboard = FakeKeyboard()

    def locator(self, sel, **k): return FakeLoc(self, "root")
    def evaluate(self, js, *a): return ["100条/页"]


class FilterTests(unittest.TestCase):
    def make(self, page):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        bot = B.BanBot(cfg, ctx=None, live_ban=False)
        bot.cfg["date_box_wait_s"] = 0
        return bot

    def test_all_three_tabs_set_to_today(self):
        page = FakePage()
        bot = self.make(page)
        self.assertEqual([l for _, l in BR.TABS], ["同注册IP", "同设备", "同手机号"])
        for _, label in BR.TABS:
            page.tab = label
            res = B.SiteBan("7x-000000")
            bot.ensure_filters(page, "7x-000000", "2026-12-09", res)
            self.assertEqual(page.vals[label], ["2026-12-09", "2026-12-09"], label)
            self.assertEqual(res.notes, [], label)

    def test_tab_without_box_is_noted_not_set(self):
        page = FakePage(has_box=lambda tab: tab != "同CPF")
        bot = self.make(page)
        page.tab = "同CPF"
        res = B.SiteBan("7x-000000")
        bot.ensure_filters(page, "7x-000000", "2026-12-09", res)
        self.assertEqual(page.vals["同CPF"], ["", ""])
        self.assertTrue(any("找不到" in n for n in res.notes))

    def test_missing_box_note_names_each_tab(self):
        page = FakePage(has_box=lambda tab: tab not in ("同手机号", "同CPF"))
        bot = self.make(page)
        res = B.SiteBan("7x-000000")
        for label in ("同手机号", "同CPF", "同CPF"):
            page.tab = label
            bot.ensure_filters(page, "7x-000000", "2026-12-09", res, label)
        self.assertEqual(len(res.notes), 2, res.notes)
        self.assertIn("标签「同手机号」", res.notes[0])
        self.assertIn("标签「同CPF」", res.notes[1])
        self.assertTrue(all("找不到" in n for n in res.notes))

    def test_box_that_appears_late_is_still_set(self):
        page = FakePage()
        calls = {"n": 0}

        def late(tab):
            calls["n"] += 1
            return calls["n"] > 3      # 前几次还没渲染出来
        page.has_box = late
        bot = self.make(page)
        bot.cfg["date_box_wait_s"] = 5
        page.tab = "同CPF"
        bot.ensure_filters(page, "7x-000000", "2026-12-09", B.SiteBan("7x-000000"))
        self.assertEqual(page.vals["同CPF"], ["2026-12-09", "2026-12-09"])

    def test_do_site_uses_brazil_today_on_all_tabs(self):
        orig = B.datetime
        B.datetime = FakeDT
        try:
            page = FakePage()
            bot = self.make(page)
            seen = []
            seen_labels = []
            bot.open_site = lambda site: page
            bot.assert_no_dialog = lambda p: None
            bot.check_fatal = lambda p: None
            bot.select_tab = lambda p, label: setattr(page, "tab", label)
            bot.read_groups = lambda p, tab, site: ([], {})
            bot._pager_total = lambda p: None
            bot.click_button = lambda *a, **k: bot.req_log.append(
                {"method": "POST", "url": "https://x/api/member/getIpDeviceList", "body": '{"registerTime":["2026-12-08","2026-12-08"]}'})

            real = bot.ensure_filters
            def spy(p, site, today, res=None, label="", force=False):
                seen_labels.append(label)
                real(p, site, today, res, label, force)
                seen.append((page.tab, list(page.vals[page.tab])))
            bot.ensure_filters = spy
            res = bot.do_site("7x-000000")
            self.assertEqual(res.platform_date, "2026-12-08")
            self.assertEqual([t for t, _ in seen], ["同注册IP", "同设备", "同手机号"])    # 同CPF 不填注册时间（改按更新数据时间筛）
            self.assertTrue(all(v == ["2026-12-08", "2026-12-08"] for _, v in seen), seen)
            self.assertEqual(seen_labels, ["同注册IP", "同设备", "同手机号"])
        finally:
            B.datetime = orig


# ---- Bug 2：筛选没生效 -> 这个标签跳过，不读列表、不禁号 ----
from unittest import mock


class EvidenceTests(unittest.TestCase):
    TZ = timezone(__import__("datetime").timedelta(hours=-3))

    def ev(self, reqs, today="2026-12-08"):
        return B.filter_evidence([{"url": u, "body": b} for u, b in reqs], today, self.TZ)[0]

    def test_plain_date_ok(self):
        self.assertTrue(self.ev([("/api/x", '{"registerTime":["2026-12-08","2026-12-08"]}')]))
        self.assertTrue(self.ev([("/api/x?start=2026-12-08%2000:00:00&end=2026-12-08%2023:59:59", "")]))
        self.assertTrue(self.ev([("/api/x", "startTime=2026/12/08&endTime=2026/12/08")]))

    def test_iso_utc_shift_ok(self):
        self.assertTrue(self.ev([("/api/x", '{"s":"2026-12-08T03:00:00.000Z","e":"2026-12-09T02:59:59.999Z"}')]))

    def test_epoch_in_platform_tz_ok(self):
        import datetime as dt
        s = int(dt.datetime(2026, 12, 8, 0, 0, tzinfo=self.TZ).timestamp()) * 1000
        e = int(dt.datetime(2026, 12, 8, 23, 59, 59, tzinfo=self.TZ).timestamp()) * 1000
        self.assertTrue(self.ev([("/api/x", '{"s":%d,"e":%d}' % (s, e))]))

    def test_not_applied_cases(self):
        self.assertFalse(self.ev([("/api/x", '{"registerTime":["2026-12-08"]}')]))           # 只带了一个日期
        self.assertFalse(self.ev([]))                                                        # 没请求
        self.assertFalse(self.ev([("/api/x", '{"page":1,"pageSize":100}')]))                 # 请求里没日期 = 筛选没带上
        self.assertFalse(self.ev([("/api/x", '{"registerTime":["2026-12-09","2026-12-09"]}')]))   # 日期不是今天（巴西还是 8 号）
        self.assertFalse(self.ev([("/api/x", '{"registerTime":["2026-11-01","2026-12-08"]}')]))   # 范围太宽
        self.assertFalse(self.ev([("/api/x", '{"registerTime":["","2026-12-08"]}'), ("/api/y", "x=2026-12-01")]))


class SkipWhenNotAppliedTests(unittest.TestCase):
    TODAY = "2026-12-08"
    OK_REQ = {"method": "POST", "url": "https://x/api/ipDevice", "body": '{"registerTime":["2026-12-08","2026-12-08"]}'}
    BAD_REQ = {"method": "POST", "url": "https://x/api/ipDevice", "body": '{"page":1,"pageSize":100}'}

    def make(self, tmp):
        page = FakePage()
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        cfg["date_box_wait_s"] = 0
        bot = B.BanBot(cfg, ctx=None, live_ban=False)
        bot.log_dir = tmp
        bot.check_fatal = lambda p: None
        return page, bot

    def run_query(self, bot, page, label, click):
        page.tab = label
        bot.click_button = click
        with mock.patch.object(B.time, "sleep", lambda *_a: None):
            return bot.query(page, "7x-000000", self.TODAY, B.SiteBan("7x-000000"), label)

    def test_applied_ok_for_all_four_tabs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            page, bot = self.make(tmp)
            for _, label in BR.TABS:
                self.run_query(bot, page, label, lambda *a, **k: bot.req_log.append(dict(self.OK_REQ)))
                self.assertEqual(page.vals[label], [self.TODAY, self.TODAY], label)
            self.assertEqual(os.listdir(tmp), [])

    def test_request_without_date_skips_and_logs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            page, bot = self.make(tmp)
            with self.assertRaises(B.FilterNotApplied):
                self.run_query(bot, page, "同CPF", lambda *a, **k: bot.req_log.append(dict(self.BAD_REQ)))
            logs = [n for n in os.listdir(tmp) if n.startswith("filter-unconfirmed-")]
            self.assertEqual(len(logs), 1)

    def test_no_request_at_all_skips(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            page, bot = self.make(tmp)
            with self.assertRaises(B.FilterNotApplied):
                self.run_query(bot, page, "同设备", lambda *a, **k: None)

    def test_page_reverts_dates_after_query_skips(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            page, bot = self.make(tmp)

            def click(*a, **k):
                bot.req_log.append(dict(self.OK_REQ))
                page.vals[page.tab] = ["", ""]          # 页面把日期清掉了（日期没真正提交）
            with self.assertRaises(B.FilterNotApplied) as cm:
                self.run_query(bot, page, "同手机号", click)
            self.assertIn("不是 2026-12-08", str(cm.exception))

    def test_tab_without_date_box_skips(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            page, bot = self.make(tmp)
            page.has_box = lambda tab: False
            with self.assertRaises(B.FilterNotApplied):
                self.run_query(bot, page, "同CPF", lambda *a, **k: bot.req_log.append(dict(self.OK_REQ)))

    def test_second_attempt_can_succeed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            page, bot = self.make(tmp)
            n = {"i": 0}

            def click(*a, **k):
                n["i"] += 1
                bot.req_log.append(dict(self.BAD_REQ if n["i"] == 1 else self.OK_REQ))
            self.run_query(bot, page, "同注册IP", click)
            self.assertEqual(n["i"], 2)

    def test_do_site_skips_unapplied_tab_without_reading_or_banning(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            page, bot = self.make(tmp)
            reads, groups = [], []
            bot.open_site = lambda site: page
            bot.assert_no_dialog = lambda p: None
            bot.select_tab = lambda p, label: setattr(page, "tab", label)
            bot.platform_date = lambda: self.TODAY      # 固定“今天”，测试不随真实日期变（只改测试，不改程序）

            def read_groups(p, tab, site):
                reads.append(tab)
                return [BR.GroupRow(tab, "k", B.Decimal(5))], {}
            bot.read_groups = read_groups
            bot._pager_total = lambda p: None
            bot.handle_group = lambda *a, **k: groups.append(a) or None
            bot.ban_accounts = lambda *a, **k: self.fail("不该禁")
            # 同手机号 筛选没生效（请求里没日期），其余生效
            bot.query_no_register_filter = lambda p: None
            def click(*a, **k):
                bot.req_log.append(dict(self.BAD_REQ if page.tab == "同手机号" else self.OK_REQ))
            bot.click_button = click
            with mock.patch.object(B.time, "sleep", lambda *_a: None):
                res = bot.do_site("7x-000000")
            self.assertEqual(reads, ["reg_ip", "device"])          # 同手机号 一次都没读
            self.assertEqual([a[2] for a in groups], ["reg_ip", "device"])   # 只开了这两个标签的组
            self.assertTrue(any("同手机号" in n and "跳过" in n and "不读列表、不禁任何号" in n for n in res.notes), res.notes)
            self.assertEqual(res.banned, 0)


if __name__ == "__main__":
    unittest.main()
