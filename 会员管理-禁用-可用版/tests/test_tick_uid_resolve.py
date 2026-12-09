# -*- coding: utf-8 -*-
"""回归：勾选阶段读到的缩写 UID，必须和判断阶段一样用完整 UID 池还原，否则「在关联列表里找到 0 行」。"""
import os, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B

FULL = ["17293822569123227055", "11529215046088943244", "1729382256930671389", "20399534"]


def row(shown, full=None):
    return {"cells": ["", shown, "0.00", "启用"], "uid_info": {"shown": shown, "full": full} if full else None}


class TickUid(unittest.TestCase):
    def test_old_row_uid_fails_on_abbrev(self):
        r = row("1729...27055")
        self.assertNotEqual(B.row_uid(r, 1), FULL[0])         # 旧逻辑：缩写 != 完整 -> 0 行

    def test_resolve_with_pool(self):
        self.assertEqual(B.resolve_row_uid(row("1729...27055"), 1, FULL), FULL[0])
        self.assertEqual(B.resolve_row_uid(row("1152...43244"), 1, FULL), FULL[1])
        self.assertEqual(B.resolve_row_uid(row("20399534"), 1, FULL), "20399534")

    def test_resolve_with_dom_full(self):
        self.assertEqual(B.resolve_row_uid(row("1729...27055", FULL[0]), 1, []), FULL[0])

    def test_resolve_with_targets_when_pool_empty(self):
        self.assertEqual(B.resolve_row_uid(row("1729...27055"), 1, [], FULL), FULL[0])

    def test_ambiguous_not_resolved(self):
        pool = FULL + ["17290000000000027055"]
        self.assertEqual(B.resolve_row_uid(row("1729...27055"), 1, pool), "1729...27055")
        self.assertEqual(B.resolve_row_uid(row("1729...27055"), 1, [], pool), "1729...27055")

    def test_unrelated_not_resolved(self):
        self.assertEqual(B.resolve_row_uid(row("9999...11111"), 1, FULL, FULL), "9999...11111")


class _Click:
    def __init__(self, st, i): self.st, self.i = st, i
    @property
    def first(self): return self
    def locator(self, _): return self
    def click(self): self.st["rows"][self.i]["checked"] = not self.st["rows"][self.i]["checked"]


class TickAccountsFlow(unittest.TestCase):
    """假页面：表里只显示缩写 UID，完整 UID 只在 uid_pool（接口）里 -> 勾选必须成功，且只勾要禁的。"""
    def _bot(self, shown, pool):
        bot = B.BanBot.__new__(B.BanBot)
        bot.cfg = B.load_config(os.path.join(HERE, "config.json"))
        bot.sel = bot.cfg["selectors"]
        bot.uid_pool = set(pool)
        st = {"rows": [{"cells": ["", s, "0.00", "启用"], "uid_info": None, "checked": False, "dom_index": i}
                       for i, s in enumerate(shown)]}
        bot.extract = lambda page, root="", must=None: {"headers": ["", "UID", "充值金额", "账号状态"], "rows": st["rows"], "table_index": 0}
        bot._row_loc = lambda page, raw, dom_index, root="": _Click(st, dom_index)
        bot.uncheck_all = lambda *a, **k: None
        return bot, st

    def test_tick_with_abbreviated_rows(self):
        shown = ["1729...27055", "1152...43244", "1729...71389", "20399534", "1787...01340"]
        pool = FULL + ["17870283321426601340"]
        bot, st = self._bot(shown, pool)
        view = B.RelatedView("dialog", object(), "x")
        self.assertIsNone(bot._tick_accounts(view, FULL + ["17870283321426601340"]))
        self.assertEqual([r["checked"] for r in st["rows"]], [True] * 5)

    def test_tick_only_targets(self):
        shown = ["1729...27055", "1152...43244", "1729...71389", "20399534", "1787...01340"]
        bot, st = self._bot(shown, FULL + ["17870283321426601340"])
        view = B.RelatedView("dialog", object(), "x")
        self.assertIsNone(bot._tick_accounts(view, [FULL[0], FULL[1]]))
        self.assertEqual([r["checked"] for r in st["rows"]], [True, True, False, False, False])

    def test_missing_uid_reports_not_ticks(self):
        bot, st = self._bot(["9999...11111", "8888...22222"], FULL)
        import time as _t; _t.sleep = lambda *_: None
        err = B.BanBot._tick_accounts(bot, B.RelatedView("dialog", object(), "x"), [FULL[0]])
        self.assertIn("找到 0 行", err)
        self.assertEqual([r["checked"] for r in st["rows"]], [False, False])


if __name__ == "__main__":
    unittest.main()
