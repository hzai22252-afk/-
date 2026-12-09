# -*- coding: utf-8 -*-
"""提现订单页时间筛选：「今天」按本机本地日期；创建时间（可配 回调时间）起止都要设成当日。浏览器全部换成假的。"""
import os, re, sys, unittest
from datetime import datetime, timezone
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B


class FakeDT(datetime):
    """本机本地 2026-12-09 01:30（亚美尼亚 UTC+4）= UTC 2026-12-08 21:30。"""
    @classmethod
    def now(cls, tz=None):
        if tz is not None:
            return datetime(2026, 12, 8, 21, 30, tzinfo=timezone.utc).astimezone(tz)
        return datetime(2026, 12, 9, 1, 30)


def cfg_of(**kw):
    c = B.load_config(os.path.join(HERE, "config.json"))
    c.update(kw)
    return c


class TodayTests(unittest.TestCase):
    def setUp(self):
        self.orig = B.datetime
        B.datetime = FakeDT

    def tearDown(self):
        B.datetime = self.orig

    def test_default_is_local(self):
        self.assertEqual(cfg_of()["date_source"], "local")
        self.assertEqual(B.BanBot(cfg_of(), ctx=None, live_reject=False, live_ban=False).platform_date(), "2026-12-09")

    def test_local_ignores_utc_offset(self):
        self.assertEqual(B.today_by_cfg(cfg_of(date_source="local", platform_utc_offset_hours=0)), "2026-12-09")

    def test_utc_offset_compat(self):
        self.assertEqual(B.today_by_cfg(cfg_of(date_source="utc_offset", platform_utc_offset_hours=0)), "2026-12-08")
        self.assertEqual(B.today_by_cfg(cfg_of(date_source="utc_offset", platform_utc_offset_hours=4)), "2026-12-09")

    def test_missing_key_means_local(self):
        c = cfg_of()
        del c["date_source"]
        self.assertEqual(B.today_by_cfg(c), "2026-12-09")

    def test_default_labels(self):
        self.assertEqual(cfg_of()["date_filter_labels"], [])
        self.assertEqual(B.BanBot(cfg_of(), ctx=None, live_reject=False, live_ban=False).date_filter_labels(), [])


# ---- 假页面：筛选栏有「创建时间」「回调时间」两个起止框 ----
class FakeInput:
    def __init__(self, page, label, i): self.page, self.label, self.i = page, label, i
    def click(self, **k): pass
    def fill(self, v): self.page.vals[self.label][self.i] = v
    def input_value(self): return self.page.vals[self.label][self.i]
    def press(self, *_a, **_k): pass


class FakeInputs:
    def __init__(self, page, label): self.page, self.label = page, label
    def count(self): return 2 if self.label in self.page.boxes else 0
    def nth(self, i): return FakeInput(self.page, self.label, i)


class FakeLoc:
    def __init__(self, page, label=None, kind="root"): self.page, self.label, self.kind = page, label, kind
    def filter(self, **k):
        pat = k.get("has_text")
        lab = self.label
        if k.get("has") is not None:
            return FakeLoc(self.page, k["has"].label, self.kind)
        if pat is not None:
            for name in self.page.vals:
                if re.search(pat.pattern, name):
                    lab = name
                    break
            else:
                lab = "__none__"
        return FakeLoc(self.page, lab, self.kind)
    def locator(self, sel, **k):
        if "el-range-input" in sel:
            return FakeInputs(self.page, self.label)
        if "datetimerange" in sel:
            return FakeCount(1 if self.label in self.page.datetime_labels else 0)
        return FakeLoc(self.page, self.label, "x")
    def count(self): return 0


class FakeCount:
    def __init__(self, n): self.n = n
    def count(self): return self.n


class FakeKeyboard:
    def press(self, *_a): pass


class FakePage:
    url = "https://9n-000000.example.invalid/?#/layout/payment/paymentWithdraw"

    def __init__(self, boxes=("创建时间", "回调时间"), datetime_labels=()):
        self.boxes = set(boxes)
        self.datetime_labels = set(datetime_labels)
        self.vals = {"创建时间": ["", ""], "回调时间": ["", ""]}
        self.keyboard = FakeKeyboard()

    def locator(self, sel, **k): return FakeLoc(self, None)
    def evaluate(self, js, *a): return ["100条/页"]


class FilterTests(unittest.TestCase):
    def make(self, **kw):
        cfg = cfg_of(**{"date_box_wait_s": 0, "date_filter_labels": ["创建时间"], **kw})
        bot = B.BanBot(cfg, ctx=None, live_reject=False, live_ban=False)
        bot._filters_ok = lambda page: (True, True)      # 状态=待审核、每页100 这里不测
        return bot

    def setUp(self):
        self.orig = B.datetime
        B.datetime = FakeDT

    def tearDown(self):
        B.datetime = self.orig

    def test_created_time_set_to_today_both_ends(self):
        page = FakePage()
        res = B.SiteBan("9n-000000")
        self.make().ensure_filters(page, "9n-000000", res)
        self.assertEqual(page.vals["创建时间"], ["2026-12-09", "2026-12-09"])
        self.assertEqual(page.vals["回调时间"], ["", ""])      # 默认不动回调时间
        self.assertEqual(res.notes, [])

    def test_callback_time_too_when_configured(self):
        page = FakePage()
        self.make(date_filter_labels=["创建时间", "回调时间"]).ensure_filters(page, "9n-000000", B.SiteBan("9n-000000"))
        self.assertEqual(page.vals["创建时间"], ["2026-12-09", "2026-12-09"])
        self.assertEqual(page.vals["回调时间"], ["2026-12-09", "2026-12-09"])

    def test_datetime_picker_gets_full_day(self):
        page = FakePage(datetime_labels=["创建时间"])
        self.make().ensure_filters(page, "9n-000000", B.SiteBan("9n-000000"))
        self.assertEqual(page.vals["创建时间"], ["2026-12-09 00:00:00", "2026-12-09 23:59:59"])

    def test_already_today_is_left_alone(self):
        page = FakePage()
        page.vals["创建时间"] = ["2026-12-09", "2026-12-09"]
        calls = []
        bot = self.make()
        bot._set_date_range = lambda *a, **k: calls.append(a)
        bot.ensure_filters(page, "9n-000000", B.SiteBan("9n-000000"))
        self.assertEqual(calls, [])

    def test_yesterday_value_is_reset_to_today(self):
        page = FakePage()
        page.vals["创建时间"] = ["2026-12-08", "2026-12-08"]
        self.make().ensure_filters(page, "9n-000000", B.SiteBan("9n-000000"))
        self.assertEqual(page.vals["创建时间"], ["2026-12-09", "2026-12-09"])

    def test_empty_labels_means_no_date_change(self):
        page = FakePage()
        self.make(date_filter_labels=[]).ensure_filters(page, "9n-000000", B.SiteBan("9n-000000"))
        self.assertEqual(page.vals["创建时间"], ["", ""])

    def test_missing_box_is_noted_not_fatal(self):
        page = FakePage(boxes=())
        res = B.SiteBan("9n-000000")
        self.make().ensure_filters(page, "9n-000000", res)
        self.assertTrue(any("找不到" in n and "创建时间" in n for n in res.notes))

    def test_box_that_appears_late_is_still_set(self):
        page = FakePage(boxes=())
        calls = {"n": 0}
        real = FakeInputs.count

        def late(self):
            calls["n"] += 1
            return 2 if calls["n"] > 6 else 0
        FakeInputs.count = late
        try:
            bot = self.make(date_box_wait_s=5)
            bot.ensure_filters(page, "9n-000000", B.SiteBan("9n-000000"))
        finally:
            FakeInputs.count = real
        self.assertEqual(page.vals["创建时间"], ["2026-12-09", "2026-12-09"])

    def test_query_sets_date_before_clicking_query(self):
        page = FakePage()
        bot = self.make()
        order = []
        bot.click_button = lambda p, name, sel="": order.append((name, list(page.vals["创建时间"])))
        bot.check_fatal = lambda p: None
        bot.query(page, "9n-000000", B.SiteBan("9n-000000"))
        self.assertEqual(order, [("查询", ["2026-12-09", "2026-12-09"])])


class EmptyLabelsTests(unittest.TestCase):
    """用户 2026-12-09 定：提现审核不筛时间、看全部待审核。date_filter_labels=[] 时一个日期框都不碰。"""

    def test_default_never_touches_any_date_input(self):
        page = FakePage()
        page.vals["创建时间"] = ["2026-12-08", "2026-12-08"]     # 页面上就算有旧日期，也不动
        touches = []
        bot = B.BanBot(cfg_of(), ctx=None, live_reject=False, live_ban=False)
        bot._filters_ok = lambda p: (True, True)
        for name in ("_range_inputs", "_dates_state", "_set_date_range", "_is_datetime_range"):
            setattr(bot, name, (lambda n: lambda *a, **k: touches.append(n))(name))
        res = B.SiteBan("9n-000000")
        bot.ensure_filters(page, "9n-000000", res)
        self.assertEqual(touches, [])
        self.assertEqual(page.vals["创建时间"], ["2026-12-08", "2026-12-08"])
        self.assertEqual(res.notes, [])

    def test_missing_key_also_no_date_filter(self):
        c = cfg_of()
        del c["date_filter_labels"]
        self.assertEqual(B.BanBot(c, ctx=None, live_reject=False, live_ban=False).date_filter_labels(), [])

    def test_status_and_size_still_set_and_no_skip(self):
        page = FakePage()
        bot = B.BanBot(cfg_of(), ctx=None, live_reject=False, live_ban=False)
        state = {"status": False, "size": False}
        bot._filters_ok = lambda p: (state["status"], state["size"])
        picked = []

        def pick(p, loc, text):
            picked.append(text)
            if text == "待审核":
                state["status"] = True
            if text == "100条/页":
                state["size"] = True
            return True
        bot._pick_option = pick
        calls = []
        bot._set_date_range = lambda *a, **k: calls.append(a)
        bot.ensure_filters(page, "9n-000000", B.SiteBan("9n-000000"))
        self.assertEqual(sorted(picked), sorted(["待审核", "100条/页"]))
        self.assertEqual(calls, [])

    def test_skip_message_same_as_original_when_empty(self):
        page = FakePage()
        bot = B.BanBot(cfg_of(), ctx=None, live_reject=False, live_ban=False)
        bot._filters_ok = lambda p: (False, False)
        bot._pick_option = lambda *a, **k: False
        try:
            bot.ensure_filters(page, "9n-000000", B.SiteBan("9n-000000"))
            self.fail("should skip")
        except B.SiteSkip as e:
            self.assertEqual(str(e), "状态/每页条数设不上（待审核 + 100条/页）")


if __name__ == "__main__":
    unittest.main()
