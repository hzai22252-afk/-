# -*- coding: utf-8 -*-
"""点确认（确认拒绝 / 确认禁用）后 30 秒弹框没关：不停整个脚本，跳过这个站，下一圈再审。用假页面，不开浏览器。"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from decimal import Decimal as D
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR

SITE = "m7-3777s7"


class TargetClosedError(Exception):
    pass


class TimeoutErr(Exception):
    pass


class Btn:
    def __init__(self, log, name, n=1):
        self.log, self.name, self.n = log, name, n

    @property
    def first(self):
        return self

    def count(self):
        return self.n

    def click(self, **kw):
        self.log.append("click:" + self.name)


class Items:
    def __init__(self, texts):
        self.texts = texts

    def all_inner_texts(self):
        return list(self.texts)


class Dlg:
    """驳回弹框「批量拒绝」。"""
    def __init__(self, log, title="批量拒绝"):
        self.log, self.title = log, title

    def locator(self, sel, has_text=None):
        if "title" in sel:
            return Items([self.title])
        if "body" in sel:
            return Items(["确定拒绝 1 笔订单？"])
        return Inp()

    def get_by_role(self, role, name, exact=True):
        return Btn(self.log, name, 1 if name in ("取消", "确认拒绝") else 0)


class Inp:
    @property
    def first(self):
        return self

    def count(self):
        return 1

    def locator(self, sel):
        return self

    def input_value(self):
        return ""


class Nth:
    def __init__(self, dlg):
        self.dlg = dlg

    def locator(self, sel, has_text=None):
        return self.dlg.locator(sel, has_text)

    def get_by_role(self, role, name, exact=True):
        return self.dlg.get_by_role(role, name, exact)


class DlgLoc:
    """page.locator(可见弹框) / 标记的禁用确认框。"""
    def __init__(self, page, kind):
        self.page, self.kind = page, kind

    @property
    def first(self):
        return self

    def nth(self, i):
        return Nth(self.page.dlg)

    def count(self):
        return 1

    def wait_for(self, state=None, timeout=None):
        if state == "hidden":
            self.page.hidden_waits.append(timeout)
            if self.page.closed_on_wait:
                raise TargetClosedError("Target page, context or browser has been closed")
            if self.page.never_closes:
                raise TimeoutErr("Timeout")
        return None

    def locator(self, sel, has_text=None):
        return self.page.dlg.locator(sel, has_text)

    def get_by_role(self, role, name, exact=True):
        if self.kind == "ban":
            return Btn(self.page.log, name, 1)
        return self.page.dlg.get_by_role(role, name, exact)


class Page:
    def __init__(self, log, never_closes=True, closed_on_wait=False, title="批量拒绝"):
        self.log = log
        self.never_closes, self.closed_on_wait = never_closes, closed_on_wait
        self.dlg = Dlg(log, title)
        self.hidden_waits, self.gotos = [], []

    def locator(self, sel):
        return DlgLoc(self, "ban" if "apexban-confirm" in sel else "dlg")

    def evaluate(self, js, arg=None):
        return {"text": "禁用 数量：1", "buttons": ["取消", "确认禁用"]}

    def goto(self, url, **kw):
        self.gotos.append(url)

    def close(self):
        self.log.append("close-tab")

    class _kb:
        @staticmethod
        def press(k):
            pass
    keyboard = _kb()


def bot_for(page):
    cfg = B.load_config(os.path.join(HERE, "config.json"))
    bot = B.BanBot(cfg, ctx=None, live_reject=True, live_ban=True, calibrate_ban=False, state={})
    bot.log_dir = "/tmp"
    bot.pages[SITE] = page
    bot.visited.add(SITE)
    return bot


def order():
    return BR.Order(uid="1729000111", order_no="o1", status="待审核", acct_status="禁用", amount=D(50))


class RejectTimeout(unittest.TestCase):
    def run_reject(self, never_closes=True, closed_on_wait=False, title="批量拒绝"):
        log = []
        page = Page(log, never_closes, closed_on_wait, title)
        bot = bot_for(page)
        o = order()
        raw = {"headers": [], "rows": []}
        bot.assert_no_dialog = lambda p: None
        bot.check_fatal = lambda p: None
        bot.uncheck_all = lambda p, *a, **k: log.append("uncheck")
        bot.extract = lambda p, *a, **k: raw
        bot._find_order = lambda r, key: (0, o)
        bot._row_loc = lambda p, r, i, root="": mock.MagicMock()
        bot.checked_order_keys = lambda p: [o.key]
        bot.click_button = lambda scope, text, css="", allow_ban=False: log.append("btn:" + text)
        bot._set_multiplier = lambda dlg: True
        bot._remark_empty = lambda dlg: True
        bot._cancel_all = lambda p: log.append("CANCEL")
        res = B.SiteBan(SITE)
        bot.cur = res
        err = None
        with redirect_stdout(io.StringIO()):
            try:
                bot.reject_one(page, SITE, o, res)
            except Exception as e:
                err = e
        return bot, res, log, page, err

    def test_normal_waits_30s(self):
        bot, res, log, page, err = self.run_reject(never_closes=False)
        self.assertIsNone(err)
        self.assertEqual(page.hidden_waits, [30000])

    def test_timeout_skips_site_not_fatal(self):
        bot, res, log, page, err = self.run_reject()
        self.assertIsInstance(err, B.ConfirmPopupStuck)
        self.assertIsInstance(err, B.SiteSkip)
        self.assertNotIsInstance(err, B.FatalStop)
        self.assertEqual(page.hidden_waits, [30000])
        self.assertEqual(res.rejected, [])
        self.assertTrue(any("确认后弹框没关，已跳过，下一圈再审" in n for n in res.notes))
        self.assertIn("CANCEL", log)
        self.assertEqual(log.count("click:确认拒绝"), 1)        # 确认只点一次
        self.assertEqual(len(page.gotos), 1)
        self.assertNotIn(SITE, bot.visited)

    def test_other_dialog_not_cancelled(self):
        # 确认前标题必须是「批量拒绝」（否则原有 FatalStop 不变）；确认后若变成别的框，收拾时不点取消
        bot, res, log, page, err = self.run_reject()
        log2 = []
        page2 = Page(log2, title="批量没收")
        bot2 = bot_for(page2)
        bot2._cancel_all = lambda p: log2.append("CANCEL")
        with redirect_stdout(io.StringIO()):
            bot2._cleanup_after_stuck_confirm(page2, SITE, ban=False)
        self.assertNotIn("CANCEL", log2)
        page3 = Page(log2, title="批量拒绝")
        with redirect_stdout(io.StringIO()):
            bot2._cleanup_after_stuck_confirm(page3, SITE, ban=False)
        self.assertIn("CANCEL", log2)

    def test_target_closed_propagates(self):
        bot, res, log, page, err = self.run_reject(closed_on_wait=True)
        self.assertIsInstance(err, TargetClosedError)
        self.assertEqual(page.gotos, [])

    def test_run_one_site_catches_as_skip(self):
        class Bot:
            pages = {}
            ctx = None
            def do_site(self, site):
                r = B.SiteBan(site)
                r.notes.append("UID 1 驳回：点了确认后 30 秒弹框还没关，确认后弹框没关，已跳过，下一圈再审")
                self.cur = r
                raise B.ConfirmPopupStuck("确认后弹框没关，已跳过，下一圈再审")
        with redirect_stdout(io.StringIO()), mock.patch.object(B, "browser_alive", lambda c: True), \
                mock.patch.object(B, "page_alive", lambda p: True):
            res, fatal, kind = B.run_one_site(Bot(), SITE)
        self.assertIsNone(fatal)
        self.assertEqual(kind, "skip")
        self.assertIsNone(res.skipped)


class BanTimeout(unittest.TestCase):
    def _prep(self, bot, log):
        bot.assert_no_dialog = lambda p: None
        bot.check_fatal = lambda p: None
        bot.uncheck_all = lambda p, *a, **k: log.append("uncheck")
        bot._cancel_all = lambda p: log.append("CANCEL")

    def test_direct_ban_timeout_skips(self):
        for never in (False, True):
            log = []
            page = Page(log, never_closes=never)
            bot = bot_for(page)
            self._prep(bot, log)
            o = BR.Order(uid="1729000111", order_no="o1", status="待审核", acct_status="启用", amount=D(50))
            c = mock.MagicMock(order=o, tag="t")
            bot.extract = lambda p, *a, **k: {"rows": []}
            bot._find_order = lambda r, key: (0, o)
            bot.direct_candidates = lambda orders, res: [c]
            bot._row_loc = lambda p, r, i, root="": mock.MagicMock()
            bot.checked_order_keys = lambda p: [o.key]
            bot.query = lambda p, s, r=None: None
            bot.read_stable = lambda p: ([], {})
            bot.click_button = lambda scope, text, css="", allow_ban=False: log.append("btn:" + text)
            bot._confirm_ok = lambda info, n: ""
            res = B.SiteBan(SITE)
            bot.cur = res
            err = None
            with redirect_stdout(io.StringIO()), mock.patch.object(B.time, "sleep"):
                try:
                    bot.direct_ban_main(page, SITE, [c], res)
                except Exception as e:
                    err = e
            self.assertEqual(page.hidden_waits, [30000])
            if never:
                self.assertIsInstance(err, B.ConfirmPopupStuck)
                self.assertEqual(res.direct_banned, [])
                self.assertTrue(any("确认后弹框没关，已跳过，下一圈再审" in n for n in res.notes))
                self.assertEqual(log.count("click:取消"), 1)
                self.assertEqual(log.count("click:确认禁用"), 1)
                self.assertEqual(len(page.gotos), 1)
            else:
                self.assertIsNone(err)

    def test_related_ban_timeout_skips(self):
        log = []
        page = Page(log, never_closes=True)
        bot = bot_for(page)
        self._prep(bot, log)
        bot.cfg["related_ban_needs_confirm"] = True
        view = B.RelatedView("dialog", page, SITE)
        bot.read_related = lambda v: ([], None, "", None)
        bot._tick_accounts = lambda v, uids: None
        bot._open_ban_confirm = lambda v: ({"text": "禁用", "buttons": ["取消", "确认禁用"]}, "")
        bot._confirm_ok = lambda info, n: ""
        rec = B.GroupRecord(SITE, "999", "same_ip", 3)
        res = B.SiteBan(SITE)
        bot.cur = res
        err = None
        with redirect_stdout(io.StringIO()), mock.patch.object(B.time, "sleep"):
            try:
                bot.ban_accounts(view, SITE, ["111", "222"], rec, res)
            except Exception as e:
                err = e
        self.assertIsInstance(err, B.ConfirmPopupStuck)
        self.assertEqual(page.hidden_waits, [30000])
        self.assertEqual(rec.banned, 0)
        self.assertIn("30 秒", rec.note)
        self.assertTrue(any("确认后弹框没关，已跳过，下一圈再审" in n for n in res.notes))
        self.assertEqual(log.count("click:确认禁用"), 1)
        self.assertEqual(log.count("click:取消"), 1)


if __name__ == "__main__":
    unittest.main()
