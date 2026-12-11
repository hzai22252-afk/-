# -*- coding: utf-8 -*-
"""点确认后弹窗 30 秒没关：不停整个脚本，跳过这个站；浏览器被关时退出。用假页面，不开浏览器。"""
import os
import sys
import unittest
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A
from rules import Row


class TargetClosedError(Exception):
    pass


TargetClosedError.__module__ = "playwright._impl._errors"


class TimeoutError_(Exception):
    pass


class WaitLoc:
    def __init__(self, page): self.page = page
    @property
    def first(self): return self
    def wait_for(self, state=None, timeout=None):
        if state == "hidden":
            self.page.hidden_waits.append(timeout)
            if self.page.closed_on_wait:
                raise TargetClosedError("Page.wait_for: Target page, context or browser has been closed")
            if self.page.never_closes:
                raise TimeoutError_("Timeout")
        return None
    def count(self): return 1


class Btn:
    def __init__(self, log, name, n=1): self.log, self.name, self.n = log, name, n
    @property
    def first(self): return self
    def count(self): return self.n
    def click(self, **kw): self.log.append("click:" + self.name)


class Dlg:
    def __init__(self, title, body, log): self.title, self.body, self.log = title, body, log
    def locator(self, sel, has_text=None):
        class L:
            def __init__(s, t): s.t = t
            def all_inner_texts(s): return s.t
            def count(s): return 1 if s.t else 0
        if "title" in sel:
            return L([self.title])
        if "body" in sel:
            return L([self.body])
        if has_text == "追加打码量倍数":
            return Inp()
        return L([])
    def get_by_role(self, role, name, exact):
        return Btn(self.log, name, 1 if name in ("取消", "确认拒绝", "确定") else 0)


class Inp:
    count = lambda self: 1
    first = property(lambda self: self)
    locator = lambda self, sel: self
    input_value = lambda self: "2.00"
    click = fill = press = lambda self, *a, **k: None


class DlgLoc:
    def __init__(self, dlg, page): self.dlg, self.page = dlg, page
    @property
    def first(self): return WaitFirst(self.dlg, self.page)
    def nth(self, i): return self.dlg
    def count(self): return 1


class WaitFirst:
    def __init__(self, dlg, page): self.dlg, self.page = dlg, page
    def wait_for(self, **kw): return WaitLoc(self.page).wait_for(**kw)
    def __getattr__(self, k): return getattr(self.dlg, k)


class Page:
    def __init__(self, dlg, log, never_closes=False, closed_on_wait=False):
        self.dlg, self.log = dlg, log
        self.never_closes, self.closed_on_wait = never_closes, closed_on_wait
        self.hidden_waits, self.gotos = [], []
    def locator(self, sel): return DlgLoc(self.dlg, self)
    def wait_for_timeout(self, ms): pass
    def goto(self, url, **kw): self.gotos.append(url)


planned = []


def make(log, shown_titles):
    cfg = A.load_config(None)
    rv = A.Reviewer(cfg, None, False)
    rv.assert_no_dialog = lambda page: None
    rv.check_fatal = lambda page: None
    rv.uncheck_all = lambda page: log.append("uncheck")
    rv.check_row = lambda page, key: True
    rv.checked_keys = lambda page: [r.key for r in planned]
    rv.click_button = lambda scope, key, text: log.append("btn:" + text)
    rv._cancel_dialogs = lambda page: log.append("CANCEL")
    rv.visible_texts = lambda page, sel: list(shown_titles)
    return rv


class TestPopupTimeout(unittest.TestCase):
    def setUp(self):
        self._orig_site_url = A.site_url
        A.site_url = lambda cfg, site: f"https://example.invalid/{site}"   # 测试配置里没有 base_domain

    def tearDown(self):
        A.site_url = self._orig_site_url

    def run_batch(self, kind="approve", never_closes=True, closed_on_wait=False, shown=("批量通过",)):
        global planned
        planned = [Row(uid=f"{i:012d}", order_no=f"o{i}", amount=D(10)) for i in range(2)]
        log = []
        title = "批量拒绝" if kind == "reject" else "批量通过"
        dlg = Dlg(title, "确定 2 笔订单？", log)
        page = Page(dlg, log, never_closes, closed_on_wait)
        rv = make(log, shown if kind == "approve" else ("批量拒绝",))
        res = A.SiteResult("gd7-3777s7")
        rv.cur = res
        err = None
        try:
            rv.submit_batch(page, "gd7-3777s7", kind, planned, res)
        except Exception as e:
            err = e
        return rv, res, log, page, err

    def test_normal_waits_30s_and_counts(self):
        rv, res, log, page, err = self.run_batch(never_closes=False)
        self.assertIsNone(err)
        self.assertEqual(page.hidden_waits, [30000])
        self.assertEqual(res.approved, 2)

    def test_timeout_skips_site_not_fatal(self):
        for kind in ("approve", "reject"):
            rv, res, log, page, err = self.run_batch(kind=kind)
            self.assertIsInstance(err, A.ConfirmPopupStuck)
            self.assertNotIsInstance(err, A.FatalStop)
            self.assertEqual(page.hidden_waits, [30000])
            self.assertEqual(res.approved + res.rejected, 0)       # 不知道交没交上：不算已提交
            self.assertTrue(any("确认后弹窗没关，已跳过，下一圈再审" in n for n in res.notes))
            self.assertIn("CANCEL", log)                            # 只点取消
            confirm = "确认拒绝" if kind == "reject" else "确定"
            self.assertEqual(log.count("click:" + confirm), 1)       # 确认只点过一次，绝不重点
            self.assertEqual(len(page.gotos), 1)                    # 重新打开提现页
            self.assertFalse(rv.confirm_in_flight)
            self.assertIs(err.partial, res)

    def test_unknown_dialog_not_cancelled(self):
        rv, res, log, page, err = self.run_batch(shown=("批量没收",))
        self.assertIsInstance(err, A.ConfirmPopupStuck)
        self.assertNotIn("CANCEL", log)

    def test_target_closed_propagates(self):
        rv, res, log, page, err = self.run_batch(closed_on_wait=True)
        self.assertIsInstance(err, TargetClosedError)
        self.assertTrue(A.is_closed_error(err))

    def test_run_one_site_records_skip_and_continues(self):
        rv = A.Reviewer(A.load_config(None), None, False)
        part = A.SiteResult("gd7-3777s7")
        part.rejected = 1
        part.notes.append("批量通过（计划 2 笔）点了确认后 30 秒弹窗还没关：这一批算没确认（不知道交没交上），确认后弹窗没关，已跳过，下一圈再审。")
        def boom(site):
            rv.cur = part
            raise A.ConfirmPopupStuck("确认后弹窗没关，已跳过，下一圈再审", part)
        rv.review_site_with_retry = boom
        rv.ctx = None
        res, fatal, kind = A.run_one_site(rv, "gd7-3777s7")
        self.assertIsNone(fatal)
        self.assertEqual(res.rejected, 1)
        self.assertIsNone(res.skipped)
        self.assertTrue(any("确认后弹窗没关，已跳过，下一圈再审" in n for n in res.notes))


if __name__ == "__main__":
    unittest.main()
