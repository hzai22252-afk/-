# -*- coding: utf-8 -*-
"""阶段 A：r9 渠道 14993 的 批量禁用 弹窗校准（假页面，不开浏览器）。"""
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A
from rules import LEAVE, PASS, Row

R9 = "r9-000000"


def R(uid, channel="14993", **kw):
    base = dict(uid=uid, order_no="o" + uid, acct_status="启用", user_type="新用户", amount=D(50), balance_after=D(0),
                deposit_today=D(20), deposit_count=D(1), bet_today=D(60), total_deposit=D(100), total_withdraw=D(0),
                ip=D(1), device=D(1), cpf=D(1), status="待审核", channel=channel)
    base.update(kw)
    return Row(**base)


class Btn:
    def __init__(self, text, log, disabled=False, n=1):
        self.text, self.log, self.disabled, self.n = text, log, disabled, n
    def count(self): return self.n
    @property
    def first(self): return self
    def inner_text(self): return self.text
    def is_disabled(self): return self.disabled
    def click(self, **kw): self.log.append("click:" + self.text)
    def filter(self, has_text=None):
        return self if has_text in self.text else Btn(self.text, self.log, n=0)
    def wait_for(self, **kw): pass


class BanPage:
    def __init__(self, text, log, **kw): self.btn = Btn(text, log, **kw)
    def locator(self, sel): return self.btn


def reviewer(tmp, log, dialogs=None, after_status="启用", still_open=False, rows=None):
    cfg = A.load_config(None)
    cfg["log_dir"] = tmp
    rv = A.Reviewer(cfg, None, False)
    state = {"ticked": []}
    rv.assert_no_dialog = lambda page: None
    rv.check_fatal = lambda page: None
    rv.uncheck_all = lambda page: (log.append("uncheck"), state.__setitem__("ticked", []))
    rv.check_row = lambda page, key: (log.append("tick:" + key), state["ticked"].append(key)) and True or True
    rv.checked_keys = lambda page: list(state["ticked"])
    rv._click_ban_button = lambda page, site, rs: log.append("click:批量禁用")
    rv._dump_dialogs = lambda page: (dialogs if dialogs is not None else [{"title": ["批量禁用"], "text": "确定禁用选中的 1 个账号？", "buttons": [{"text": "取消"}, {"text": "确定"}]}]) if not log or log[-1] != "cancel" or still_open else []
    rv._cancel_ban_dialog = lambda page: (log.append("cancel"), "取消")[1]
    rv._dialog_open = lambda page: still_open
    rv.read_page_rows = lambda page: ([], [Row(uid=r.uid, order_no=r.order_no, amount=r.amount, acct_status=after_status) for r in (rows or [])], {})
    return rv


class WaitPage:
    def locator(self, sel): return Btn("", [])


class TestCalibrate(unittest.TestCase):
    def test_happy_path_records_and_cancels_never_confirms(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            rows = [R("11111111111"), R("22222222222")]
            rv = reviewer(tmp, log, rows=rows)
            res = A.SiteResult(R9)
            rv.ban_calibrate(WaitPage(), R9, rows, res)
            self.assertIn("click:批量禁用", log)
            self.assertIn("cancel", log)
            self.assertFalse(any("确定" in x or "确认" in x for x in log), log)
            self.assertLess(log.index("click:批量禁用"), log.index("cancel"))
            self.assertEqual(log[-1], "uncheck")
            files = [n for n in os.listdir(tmp) if n.startswith("r9-ban-calib-")]
            self.assertEqual(len(files), 1)
            info = json.load(open(os.path.join(tmp, files[0]), encoding="utf-8"))
            self.assertTrue(info["dialog_closed"] and info["still_enabled"] and info["unticked"])
            self.assertEqual(info["dialogs"][0]["title"], ["批量禁用"])
            self.assertTrue(rv._ban_calib_done())
            self.assertIn("没禁用", res.notes[0])

    def test_stuck_dialog_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            rows = [R("11111111111")]
            rv = reviewer(tmp, log, rows=rows, still_open=True)
            with self.assertRaises(A.FatalStop):
                rv.ban_calibrate(WaitPage(), R9, rows, A.SiteResult(R9))
            self.assertTrue(any(n.startswith("r9-bancalib-fail-") for n in os.listdir(tmp)))
            self.assertFalse(any(n.startswith("r9-ban-calib-") for n in os.listdir(tmp)))

    def test_tick_mismatch_does_not_click(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            rows = [R("11111111111")]
            rv = reviewer(tmp, log, rows=rows)
            rv.checked_keys = lambda page: ["somethingelse"]
            res = A.SiteResult(R9)
            rv.ban_calibrate(WaitPage(), R9, rows, res)
            self.assertNotIn("click:批量禁用", log)
            self.assertIn("没做成", res.notes[0])
            self.assertTrue(any(n.startswith("r9-bancalib-fail-") for n in os.listdir(tmp)))


class TestBanButtonGuard(unittest.TestCase):
    def rv(self):
        return A.Reviewer(A.load_config(None), None, False)

    def test_only_r9(self):
        log = []
        with self.assertRaises(A.FatalStop):
            self.rv()._click_ban_button(BanPage("批量禁用", log), "m7-000000", [R("1")])
        self.assertEqual(log, [])

    def test_only_14993_rows(self):
        log = []
        with self.assertRaises(A.FatalStop):
            self.rv()._click_ban_button(BanPage("批量禁用", log), R9, [R("1"), R("2", channel="7")])
        with self.assertRaises(A.FatalStop):
            self.rv()._click_ban_button(BanPage("批量禁用", log), R9, [])
        self.assertEqual(log, [])

    def test_exact_text_and_clicks(self):
        log = []
        self.rv()._click_ban_button(BanPage(" 批量禁用 ", log), R9, [R("1")])
        self.assertEqual(log, ["click: 批量禁用 "])

    def test_wrong_text_never_clicked(self):
        for t in ("批量禁用封号", "批量没收", "封号", "解封"):
            log = []
            with self.assertRaises((A.FatalStop, A.SiteSkip)):
                self.rv()._click_ban_button(BanPage(t, log), R9, [R("1")])
            self.assertEqual(log, [], t)

    def test_disabled_button_skips(self):
        log = []
        with self.assertRaises(A.SiteSkip):
            self.rv()._click_ban_button(BanPage("批量禁用", log, disabled=True), R9, [R("1")])
        self.assertEqual(log, [])

    def test_general_click_guard_still_forbids(self):
        for t in ("批量禁用", "批量没收", "封号", "解封"):
            with self.assertRaises(A.FatalStop):
                self.rv().click_button(None, "", t)


class TestReviewSiteHook(unittest.TestCase):
    def run_site(self, tmp, dry_run=False, site=R9, existing=False):
        cfg = A.load_config(None)
        cfg["kill_channel_rule"] = {"enabled": False}   # 这里测的是旧 r9 14993 校准；渠道黑名单开着时 r9 14993 走黑名单
        cfg["log_dir"] = tmp
        if existing:
            open(os.path.join(tmp, "r9-ban-calib-20261205-000000.json"), "w").write("{}")
        rv = A.Reviewer(cfg, None, dry_run)
        rows = [R("11111111111"), R("22222222222", channel="7")]
        rv.read_site = lambda s: (None, rows, len(rows))
        calls, batches = [], []
        rv.ban_calibrate = lambda page, s, rs, res: calls.append([r.uid for r in rs])
        rv.submit_batch = lambda page, s, kind, rs, res: batches.append((kind, [r.uid for r in rs]))
        res = rv.review_site(site)
        return res, calls, batches

    def test_submit_mode_calibrates_and_leaves(self):
        with tempfile.TemporaryDirectory() as tmp:
            res, calls, batches = self.run_site(tmp)
            self.assertEqual(calls, [["11111111111"]])
            self.assertEqual(batches, [("approve", ["22222222222"])])   # 14993 那笔不进任何批量
            self.assertEqual(res.table[0][1].verdict, LEAVE)

    def test_skips_when_calib_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, calls, _ = self.run_site(tmp, existing=True)
            self.assertEqual(calls, [])

    def test_dry_run_never_calibrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, calls, batches = self.run_site(tmp, dry_run=True)
            self.assertEqual((calls, batches), ([], []))

    def test_other_site_never_calibrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, calls, _ = self.run_site(tmp, site="m7-000000")
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
