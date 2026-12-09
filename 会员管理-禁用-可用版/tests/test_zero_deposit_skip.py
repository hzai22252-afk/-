# -*- coding: utf-8 -*-
"""新规则：充值 = 0 的账号不禁用。人数/差值判定照旧按全组(含 0)算，只在执行禁用时剔除 0 充值。"""
import os, sys, unittest
from datetime import datetime
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ban_rules as BR
import apex_ban as B


def acc(uid, dep, st="启用"):
    return BR.Account(uid=uid, deposit_raw=dep, status_raw=st)


def ev(accs, **kw):
    return BR.evaluate_group(accs, expected_count=len(accs), **kw)


class Split(unittest.TestCase):
    def test_split(self):
        a = [acc("1", "0"), acc("2", "0.00"), acc("3", "10"), acc("4", "")]
        self.assertEqual(BR.split_zero_deposit(["1", "2", "3", "4", "5"], a), (["3", "4", "5"], ["1", "2"]))

    def test_all_zero(self):
        a = [acc(str(i), "0") for i in range(1, 4)]
        self.assertEqual(BR.split_zero_deposit(["1", "2", "3"], a), ([], ["1", "2", "3"]))


class DecisionZeroExcluded(unittest.TestCase):
    """新规则（完全当不存在）：0 充值不计入人数、不参与差值、不禁。"""
    def test_all_zero_group_not_ban(self):
        d = ev([acc("1", "0"), acc("2", "0"), acc("3", "0")])
        self.assertEqual(d.action, BR.ZERO_TOO_FEW)
        self.assertEqual(d.to_ban, [])
        self.assertEqual(d.zero_excluded, ["1", "2", "3"])
        self.assertEqual(d.nonzero_count, 0)

    def test_remaining_two_not_ban(self):
        d = ev([acc("1", "0"), acc("2", "0"), acc("3", "10"), acc("4", "10")])
        self.assertEqual(d.action, BR.ZERO_TOO_FEW)       # 剩 2 个 < 3
        self.assertEqual(d.nonzero_count, 2)

    def test_zero_not_in_diff(self):
        # 全组 0、10、20、60 差值 60；剔除 0 后 10、20、60 差值 50 <= 50 -> 该禁，只禁 3 个非 0
        d = ev([acc("1", "0"), acc("2", "10"), acc("3", "20"), acc("4", "60")])
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(d.diff, D(50))
        self.assertEqual(sorted(d.to_ban), ["2", "3", "4"])
        self.assertEqual(d.zero_excluded, ["1"])
        self.assertEqual(d.nonzero_count, 3)

    def test_zero_not_counted_but_remaining_three_ban(self):
        d = ev([acc("1", "0"), acc("2", "10"), acc("3", "10"), acc("4", "10"), acc("5", "10")])
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(sorted(d.to_ban), ["2", "3", "4", "5"])

    def test_no_zero_unchanged(self):
        d = ev([acc("1", "10"), acc("2", "20"), acc("3", "30")])
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(d.zero_excluded, [])

    def test_read_checks_still_full_group(self):
        # 列表和数字对不上仍按全组检查
        a = [acc("1", "0"), acc("2", "10"), acc("3", "10")]
        self.assertEqual(BR.evaluate_group(a, expected_count=5).action, BR.UNREADABLE)

    def test_protect_500_still(self):
        d = ev([acc("1", "480"), acc("2", "500"), acc("3", "490")])
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(sorted(d.to_ban), ["1", "3"])
        self.assertEqual([u for u, _ in d.protected], ["2"])

    def test_disabled_zero_excluded_from_counts(self):
        d = ev([acc("1", "0", "禁用"), acc("2", "10"), acc("3", "10"), acc("4", "10")])
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(d.already_disabled, 0)
        self.assertEqual(sorted(d.to_ban), ["2", "3", "4"])


class _Click:
    def __init__(self, st, i): self.st, self.i = st, i
    @property
    def first(self): return self
    def locator(self, _): return self
    def click(self): self.st["rows"][self.i]["checked"] = not self.st["rows"][self.i]["checked"]


class BanAccountsFilter(unittest.TestCase):
    """ban_accounts：剔除 0 后只勾非 0 的；全 0 不勾不点。用假列表，不开浏览器。"""
    def _setup(self, deps):
        bot = B.BanBot.__new__(B.BanBot)
        bot.cfg = B.load_config(os.path.join(HERE, "config.json"))
        bot.sel = bot.cfg["selectors"]
        bot.live_ban = True
        bot.uid_pool = set()
        accs = [acc(str(100000 + i), dep) for i, dep in enumerate(deps)]
        st = {"rows": [{"cells": ["", a.uid, a.deposit_raw, "启用"], "uid_info": None, "checked": False, "dom_index": i}
                       for i, a in enumerate(accs)]}
        bot.extract = lambda page, root="", must=None: {"headers": ["", "UID", "充值金额", "账号状态"], "rows": st["rows"], "table_index": 0}
        bot._row_loc = lambda page, raw, dom_index, root="": _Click(st, dom_index)
        bot.uncheck_all = lambda *a, **k: None
        bot.read_related = lambda view: (accs, len(accs), "", None)
        calls = []
        def open_confirm(view):
            calls.append([r["cells"][1] for r in st["rows"] if r["checked"]])
            return None, "测试：不弹确认框"
        bot._open_ban_confirm = open_confirm
        return bot, st, accs, calls

    def _rec(self, to_ban):
        rec = B.GroupRecord("ck7-x", "device", "k", len(to_ban))
        rec.decision = BR.GroupDecision(BR.BAN, to_ban=list(to_ban))
        return rec

    def test_mixed_only_ticks_nonzero(self):
        bot, st, accs, calls = self._setup(["0", "0", "10", "10"])
        uids = [a.uid for a in accs]
        rec = self._rec(uids)
        rec.ban_targets, rec.zero_skipped = BR.split_zero_deposit(uids, accs)
        bot.ban_accounts(B.RelatedView("dialog", object(), "x"), "ck7-x", rec.ban_targets, rec, B.SiteBan("ck7-x"))
        self.assertEqual(calls, [uids[2:]])                 # 只勾了两个 10
        self.assertEqual(rec.ban_targets, uids[2:])
        self.assertEqual(rec.zero_skipped, uids[:2])

    def test_all_zero_does_nothing(self):
        bot, st, accs, calls = self._setup(["0", "0", "0"])
        uids = [a.uid for a in accs]
        rec = self._rec(uids)
        bot.ban_accounts(B.RelatedView("dialog", object(), "x"), "ck7-x", uids, rec, B.SiteBan("ck7-x"))
        self.assertEqual(calls, [])
        self.assertFalse(any(r["checked"] for r in st["rows"]))
        self.assertIn("不足 3 个，未禁", rec.note)
        self.assertEqual(rec.banned, 0)
        self.assertEqual(rec.ban_targets, [])

    def test_fresh_read_drops_newly_zero(self):
        # 判定时以为有充值，禁用前重读发现是 0 -> 也剔除
        bot, st, accs, calls = self._setup(["0", "10", "10"])
        uids = [a.uid for a in accs]
        rec = self._rec(uids)
        bot.ban_accounts(B.RelatedView("dialog", object(), "x"), "ck7-x", uids, rec, B.SiteBan("ck7-x"))
        self.assertEqual(calls, [])                          # 剩 2 个 < 3 -> 不禁
        self.assertIn("不足 3 个，未禁", rec.note)

    def test_fresh_read_zero_but_still_three(self):
        bot, st, accs, calls = self._setup(["0", "10", "10", "10"])
        uids = [a.uid for a in accs]
        rec = self._rec(uids)
        bot.ban_accounts(B.RelatedView("dialog", object(), "x"), "ck7-x", uids, rec, B.SiteBan("ck7-x"))
        self.assertEqual(calls, [uids[1:]])


class Report(unittest.TestCase):
    def _txt(self, rec, live=True):
        r = B.SiteBan("ck7-x")
        r.groups.append(rec)
        return B.format_report(1, datetime(2026, 12, 9, 5, 0), datetime(2026, 12, 9, 5, 5), [r], live, False)

    def test_all_zero_report(self):
        rec = B.GroupRecord("ck7-x", "device", "c71", 3)
        rec.decision = ev([acc("1", "0"), acc("2", "0"), acc("3", "0")])
        t = self._txt(rec)
        self.assertIn("因 0 充值剔除 3 个（UID 1、2、3）", t)
        self.assertIn("不足 3 个，不禁", t)

    def test_mixed_ban_report(self):
        rec = B.GroupRecord("ck7-x", "phone", "p", 4)
        rec.decision = ev([acc("1", "0"), acc("2", "10"), acc("3", "20"), acc("4", "60")])
        rec.banned = 3
        rec.en_before, rec.dis_before, rec.en_after, rec.dis_after = 4, 0, 1, 3
        t = self._txt(rec)
        self.assertIn("新禁 3 个", t)
        self.assertIn("因 0 充值剔除 1 个（UID 1）后剩 3 个充过值的，按这 3 个判定", t)
        self.assertIn("禁后核对 启用 1/禁用 3", t)


if __name__ == "__main__":
    unittest.main()
