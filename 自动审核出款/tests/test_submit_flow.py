# -*- coding: utf-8 -*-
"""用假页面测 submit_batch 的安全检查（不开浏览器）。"""
import os
import sys
import unittest
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A
from rules import Row


class Loc:
    def __init__(self, texts=None, n=1, log=None, name=""):
        self.texts, self.n, self.log, self.name = texts or [], n, log, name

    def count(self): return self.n
    @property
    def first(self): return self
    def nth(self, i): return self
    def wait_for(self, **kw): pass
    def all_inner_texts(self): return self.texts
    def click(self, **kw): self.log.append("click:" + self.name)


class Dlg:
    def __init__(self, title, body, mult_values, log, buttons=("取消", "确认拒绝", "确定")):
        self.title, self.body, self.log = title, body, log
        self.mult = list(mult_values)
        self.buttons = buttons

    def wait_for(self, **kw): pass

    def locator(self, sel, has_text=None):
        if "title" in sel:
            return Loc([self.title] if self.title else [])
        if "body" in sel:
            return Loc([self.body])
        if has_text == "追加打码量倍数":
            return Inp(self)
        if has_text == "备注":
            return Loc(n=0)
        raise AssertionError(sel)

    def get_by_role(self, role, name, exact):
        return Loc(n=1 if name in self.buttons else 0, log=self.log, name=name)


class Inp:
    def __init__(self, d): self.d = d; self.n = 1
    def count(self): return 1
    @property
    def first(self): return self
    def locator(self, sel): return self
    def input_value(self): return self.d.mult[0] if len(self.d.mult) == 1 else self.d.mult.pop(0)
    def click(self, **kw): pass
    def fill(self, v): pass
    def press(self, k): pass


class Page:
    def __init__(self, dlg, log): self.dlg, self.log = dlg, log
    def locator(self, sel): return Loc(log=self.log, name="dlg", n=1) if False else DlgLoc(self.dlg)


class DlgLoc(Loc):
    def __init__(self, dlg): super().__init__(); self.dlg = dlg
    @property
    def first(self): return self.dlg
    def nth(self, i): return self.dlg


def rows(n):
    return [Row(uid=f"{i:012d}", order_no=f"o{i}", amount=D(10)) for i in range(n)]


def make(dlg, log):
    cfg = A.load_config(None)
    rv = A.Reviewer(cfg, None, False)
    rv.assert_no_dialog = lambda page: None
    rv.check_fatal = lambda page: None
    rv.uncheck_all = lambda page: log.append("uncheck")
    rv.check_row = lambda page, key: True
    rv.checked_keys = lambda page: [r.key for r in planned]
    rv.click_button = lambda scope, key, text: log.append("btn:" + text)
    rv._cancel_dialogs = lambda page: log.append("CANCEL")
    return rv


planned = []


class TestSubmit(unittest.TestCase):
    def run_batch(self, kind, dlg_title, body, mult, n=2):
        global planned
        planned = rows(n)
        log = []
        dlg = Dlg(dlg_title, body, mult, log)
        rv = make(dlg, log)
        res = A.SiteResult("gd7-000000")
        err = None
        try:
            rv.submit_batch(Page(dlg, log), "gd7-000000", kind, planned, res)
        except A.FatalStop as e:
            err = e
        return res, log, err

    def test_reject_ok(self):
        res, log, err = self.run_batch("reject", "批量拒绝", "确定驳回选中的 2 笔订单？", ["0.00", "2.00"])
        self.assertIsNone(err)
        self.assertEqual(res.rejected, 2)
        self.assertIn("click:确认拒绝", log)
        self.assertNotIn("CANCEL", log)

    def test_approve_ok(self):
        res, log, err = self.run_batch("approve", "批量通过", "确定通过选中的 2 笔订单？", ["x"])
        self.assertEqual(res.approved, 2)
        self.assertIn("click:确定", log)

    def test_wrong_title_cancels_and_stops(self):
        res, log, err = self.run_batch("approve", "批量没收", "确定没收选中的 2 笔订单？", ["x"])
        self.assertIsInstance(err, A.FatalStop)
        self.assertIn("CANCEL", log)
        self.assertNotIn("click:确定", log)
        self.assertEqual(res.approved, 0)

    def test_count_mismatch_cancels(self):
        res, log, err = self.run_batch("approve", "批量通过", "确定通过选中的 3 笔订单？", ["x"], n=2)
        self.assertIsNone(err)
        self.assertIn("CANCEL", log)
        self.assertNotIn("click:确定", log)
        self.assertEqual(res.approved, 0)
        self.assertTrue(res.notes)

    def test_multiplier_wrong_cancels(self):
        res, log, err = self.run_batch("reject", "批量拒绝", "确定驳回选中的 2 笔订单？", ["0.00", "22.00", "0.20"])
        self.assertIsNone(err)
        self.assertIn("CANCEL", log)
        self.assertNotIn("click:确认拒绝", log)
        self.assertEqual(res.rejected, 0)

    def test_multiplier_default_is_2_00(self):
        res, log, err = self.run_batch("reject", "批量拒绝", "确定驳回选中的 2 笔订单？", ["2.00"])
        self.assertEqual(res.rejected, 2)

    def test_observer_skips_fake_page(self):
        # 假 Page 没有 evaluate，观察函数必须直接返回，不能抛，也不能挡住提交
        res, log, err = self.run_batch("reject", "批量拒绝", "确定驳回选中的 2 笔订单？", ["2.00"])
        self.assertIsNone(err)
        self.assertEqual(res.rejected, 2)


if __name__ == "__main__":
    unittest.main()
