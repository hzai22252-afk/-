# -*- coding: utf-8 -*-
"""2026-12-09c：删掉「同CPF」标签后的翻页检查（取代原来的同CPF 翻页提前停测试）。
  * 只跑 同注册IP / 同设备 / 同手机号 三个标签，从不切到「同CPF」；
  * 三个标签的翻页逻辑不变：整页都是旧日期也照样一页页往后翻，直到没有下一页（或 max_pages_per_tab）。
用一个能翻页的假页面驱动 BanBot.do_site。"""
import os, sys, tempfile, unittest
from decimal import Decimal as D
from unittest import mock
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR

TODAY = "2026-12-08"
YDAY = "2026-12-07 10:00:00"


def G(tab, key, count, upd=""):
    return BR.GroupRow(tab, key, D(count), update_time_raw=upd)


class _Next:
    def __init__(self, page):
        self.p = page
        self.first = self

    def count(self):
        return 1

    def is_disabled(self):
        return self.p.pg >= len(self.p.pages.get(self.p.tab) or [[]]) - 1

    def click(self):
        self.p.pg += 1
        self.p.next_clicks.append((self.p.tab, self.p.pg))


class PagedPage:
    url = "https://x.example.invalid/?#/layout/memberManage/ipDevice"

    def __init__(self):
        self.tab = "reg_ip"
        self.pg = 0
        self.pages = {}
        self.next_clicks = []

    def locator(self, sel, *a, **k):
        return _Next(self)


class PagingTests(unittest.TestCase):
    def make(self, tmp, pages):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        cfg["related_read_calibrated"] = True
        bot = B.BanBot(cfg, ctx=None, live_ban=False)
        bot.log_dir = tmp
        bot.calls = []
        page = PagedPage()
        page.pages = pages
        labels = {lbl: t for t, lbl in BR.TABS}

        def select_tab(p, label):
            page.tab = labels.get(label, label)
            page.pg = 0
            bot.calls.append(("tab", label))
        bot.open_site = lambda s: page
        bot.assert_no_dialog = lambda p: None
        bot.check_fatal = lambda p: None
        bot.select_tab = select_tab
        bot.query = lambda p, site, today, res=None, label="": None
        bot.query_no_register_filter = lambda p: bot.calls.append(("query_plain",))
        bot._pager_total = lambda p: None
        bot.platform_date = lambda: TODAY

        def read_groups(p, tab, site):
            bot.calls.append(("read", tab, p.pg))
            pgs = p.pages.get(tab) or [[]]
            return list(pgs[min(p.pg, len(pgs) - 1)]), {}
        bot.read_groups = read_groups

        def handle_group(p, site, tab, row, res, probe):
            bot.calls.append(("group", tab, row.key))
            return None
        bot.handle_group = handle_group
        return bot, page

    def run_site(self, pages):
        with tempfile.TemporaryDirectory() as tmp:
            bot, page = self.make(tmp, pages)
            with mock.patch.object(B.time, "sleep", lambda *_a: None):
                res = bot.do_site("x")
        return bot, page, res

    def test_tabs_are_three_without_cpf(self):
        self.assertEqual(BR.TABS, (("reg_ip", "同注册IP"), ("device", "同设备"), ("phone", "同手机号")))

    def test_do_site_never_selects_cpf(self):
        bot, page, res = self.run_site({})
        tabs = [c[1] for c in bot.calls if c[0] == "tab"]
        self.assertEqual(tabs, ["同注册IP", "同设备", "同手机号"])
        self.assertNotIn("同CPF", tabs)
        self.assertNotIn(("query_plain",), bot.calls)      # 不走同CPF 的 update_time 查询分支
        self.assertFalse(any("同CPF" in n for n in res.notes), res.notes)

    # ---- 前三个 register_time 标签：翻页逻辑不变 ----
    def test_register_time_tabs_paging_unchanged(self):
        old = [[G("x", f"r{i}", 5, YDAY)] for i in range(3)]
        pages = {"reg_ip": old, "device": old, "phone": old}
        bot, page, res = self.run_site(pages)
        for t in ("reg_ip", "device", "phone"):
            self.assertEqual([c[2] for c in bot.calls if c[0] == "read" and c[1] == t], [0, 1, 2], t)


if __name__ == "__main__":
    unittest.main()
