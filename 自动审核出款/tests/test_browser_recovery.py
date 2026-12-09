# -*- coding: utf-8 -*-
"""浏览器自动恢复（20261209h）的测试：全部用假的浏览器对象，不开真浏览器。"""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_review as B


class TargetClosedError(Exception):
    pass


TargetClosedError.__module__ = "playwright._impl._errors"


class FakeTimeout(Exception):
    pass


FakeTimeout.__module__ = "playwright._impl._errors"


CLOSED_MSG = "Locator.click: Target page, context or browser has been closed"


class FakePage:
    def __init__(self, closed=False, dead=False):
        self.closed = closed          # 标签页被关（is_closed 知道）
        self.dead = dead              # 浏览器进程没了（is_closed 不知道，evaluate 才报错）
        self.url = "about:blank"

    def is_closed(self):
        return self.closed

    def evaluate(self, js):
        if self.closed or self.dead:
            raise TargetClosedError("Page.evaluate: Target page, context or browser has been closed")
        return 1


class FakeBrowser:
    def __init__(self, connected=True):
        self.connected = connected

    def is_connected(self):
        return self.connected


class FakeCtx:
    def __init__(self, pages=None, connected=True):
        self.pages = pages if pages is not None else [FakePage()]
        self.browser = FakeBrowser(connected)
        self.closed_called = False

    def close(self):
        self.closed_called = True


class FakeChromium:
    def __init__(self, fail_times=0):
        self.fail_times = fail_times
        self.calls = []

    def launch_persistent_context(self, udd, **kwargs):
        self.calls.append((udd, kwargs))
        if self.fail_times > 0:
            self.fail_times -= 1
            raise Exception("BrowserType.launch_persistent_context: Opening in existing browser session.")
        return FakeCtx()


class FakeP:
    def __init__(self, fail_times=0):
        self.chromium = FakeChromium(fail_times)


class FakeBot:
    def __init__(self, ctx, outcomes):
        self.ctx = ctx
        self.pages = {}
        self.visited = set()
        self.outcomes = list(outcomes)     # 每次 do_site 的结果
        self.calls = []
        self.cur = None
        self.last_confirm_unknown = False
        self.confirm_in_flight = False
        self.cfg = B.load_config(os.path.join(HERE, "config.json"))

    def review_site_with_retry(self, site):
        self.calls.append(site)
        kind = self.outcomes.pop(0)
        if kind == "ok":
            return B.SiteResult(site)
        if kind == "approved_then_closed":
            self.cur = B.SiteResult(site, approved=3)
            raise TargetClosedError(CLOSED_MSG)
        if kind == "closed_exc":
            raise TargetClosedError(CLOSED_MSG)
        if kind == "closed_skip":
            raise B.SiteSkip("没有看到提现订单表格（选择器可能要改）。网址 x")
        if kind == "no_table":
            raise B.SiteSkip("没有看到提现订单表格（选择器可能要改）。网址 x")
        if kind == "timeout":
            raise FakeTimeout("Locator.click: Timeout 8000ms exceeded.")
        raise AssertionError(kind)


CFG = B.load_config(os.path.join(HERE, "config.json"))


class Detect(unittest.TestCase):
    def test_closed_error(self):
        self.assertTrue(B.is_closed_error(TargetClosedError(CLOSED_MSG)))
        self.assertTrue(B.is_closed_error(Exception("BrowserContext.new_page: Protocol error: Failed to open a new tab")))
        self.assertFalse(B.is_closed_error(Exception("Timeout 8000ms exceeded")))

    def test_browser_alive_normal(self):
        self.assertTrue(B.browser_alive(FakeCtx()))

    def test_browser_dead_process_killed(self):
        # 进程被杀：is_closed 还是 False、is_connected 还是 True，但 ctx.pages 空了
        self.assertFalse(B.browser_alive(FakeCtx(pages=[])))

    def test_browser_dead_pages_dead(self):
        self.assertFalse(B.browser_alive(FakeCtx(pages=[FakePage(dead=True)])))

    def test_browser_disconnected(self):
        self.assertFalse(B.browser_alive(FakeCtx(connected=False)))
        self.assertFalse(B.browser_alive(None))

    def test_page_alive(self):
        self.assertTrue(B.page_alive(FakePage()))
        self.assertFalse(B.page_alive(FakePage(closed=True)))
        self.assertFalse(B.page_alive(FakePage(dead=True)))
        self.assertFalse(B.page_alive(None))


class RunOneSite(unittest.TestCase):
    def test_ok(self):
        bot = FakeBot(FakeCtx(), ["ok"])
        res, fatal, kind = B.run_one_site(bot, "ab1-abc123")
        self.assertIsNone(fatal)
        self.assertEqual(kind, "ok")

    def test_closed_exception(self):
        bot = FakeBot(FakeCtx(), ["closed_exc"])
        with redirect_stdout(io.StringIO()):
            res, fatal, kind = B.run_one_site(bot, "ab1-abc123")
        self.assertEqual(kind, "closed")
        self.assertIn("TargetClosedError", res.skipped)

    def test_swallowed_closed_becomes_no_table(self):
        # 浏览器死了但错误被吞掉，变成「没有看到提现订单表格」
        bot = FakeBot(FakeCtx(pages=[]), ["no_table"])
        with redirect_stdout(io.StringIO()):
            res, fatal, kind = B.run_one_site(bot, "ab1-abc123")
        self.assertEqual(kind, "closed")

    def test_no_table_browser_alive(self):
        bot = FakeBot(FakeCtx(), ["no_table"])
        with redirect_stdout(io.StringIO()):
            res, fatal, kind = B.run_one_site(bot, "ab1-abc123")
        self.assertEqual(kind, "no_table")

    def test_site_tab_closed_browser_alive(self):
        ctx = FakeCtx()
        bot = FakeBot(ctx, ["no_table"])
        bot.pages["ab1-abc123"] = FakePage(closed=True)
        with redirect_stdout(io.StringIO()):
            res, fatal, kind = B.run_one_site(bot, "ab1-abc123")
        self.assertEqual(kind, "closed")

    def test_other_playwright_error_not_closed(self):
        bot = FakeBot(FakeCtx(), ["timeout"])
        with redirect_stdout(io.StringIO()):
            res, fatal, kind = B.run_one_site(bot, "ab1-abc123")
        self.assertEqual(kind, "skip")


class ActedNoRetry(unittest.TestCase):
    def test_closed_after_approving_is_not_retried(self):
        bot = FakeBot(FakeCtx(), ["approved_then_closed"])
        with redirect_stdout(io.StringIO()):
            res, fatal, kind = B.run_one_site(bot, "ab1-abc123")
        self.assertEqual(kind, "skip")           # 已经提交过的站：不重试

    def test_closed_while_confirming_is_not_retried(self):
        bot = FakeBot(FakeCtx(), ["closed_exc"])
        bot.last_confirm_unknown = True
        # run_one_site 一开头会清掉这个标记，所以由 review 那边在出错时重新置位
        orig = bot.review_site_with_retry
        def flagged(site):
            bot.last_confirm_unknown = True
            return orig(site)
        bot.review_site_with_retry = flagged
        with redirect_stdout(io.StringIO()):
            res, fatal, kind = B.run_one_site(bot, "ab1-abc123")
        self.assertEqual(kind, "skip")


class RetryWrapperClosed(unittest.TestCase):
    def test_closed_error_skips_refresh_retry(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        rv = B.Reviewer(cfg, FakeCtx(), True)
        calls = []
        def boom(site):
            calls.append(site)
            raise TargetClosedError(CLOSED_MSG)
        rv.review_site = boom
        rv.prepare_retry = lambda site: calls.append("prepare")
        rv.confirm_in_flight = True
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(TargetClosedError):
                rv.review_site_with_retry("ab1-abc123")
        self.assertEqual(calls, ["ab1-abc123"])          # 没有刷新重试
        self.assertTrue(rv.last_confirm_unknown)
        self.assertFalse(rv.confirm_in_flight)


class Keeper(unittest.TestCase):
    def _keeper(self, bot, p=None):
        k = B.BrowserKeeper(p or FakeP(), dict(CFG), ["a-1"])
        k.bot = bot
        return k

    def test_relaunch_when_dead_same_settings(self):
        bot = FakeBot(FakeCtx(pages=[]), [])
        bot.pages["ab1-abc123"] = FakePage(dead=True)
        bot.visited.add("ab1-abc123")
        k = self._keeper(bot)
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(B, "show_browser_windows"):
            self.assertTrue(k.relaunch("ab1-abc123"))
        self.assertIn("浏览器被关掉了，已自动重新打开", out.getvalue())
        self.assertEqual(bot.pages, {})
        self.assertEqual(bot.visited, set())
        udd, kw = k.p.chromium.calls[0]
        self.assertEqual(udd, os.path.join(HERE, "browser-profile"))
        self.assertEqual(kw, dict(headless=False, no_viewport=True, args=["--start-maximized"]))
        self.assertIsNotNone(bot.ctx)

    def test_only_tab_closed_does_not_relaunch_browser(self):
        ctx = FakeCtx()
        bot = FakeBot(ctx, [])
        bot.pages["ab1-abc123"] = FakePage(closed=True)
        bot.pages["ab2-abc124"] = FakePage()
        k = self._keeper(bot)
        with redirect_stdout(io.StringIO()):
            self.assertTrue(k.relaunch("ab1-abc123"))
        self.assertEqual(k.p.chromium.calls, [])
        self.assertIs(bot.ctx, ctx)
        self.assertNotIn("ab1-abc123", bot.pages)
        self.assertIn("ab2-abc124", bot.pages)

    def test_streak_alive_does_nothing(self):
        ctx = FakeCtx()
        bot = FakeBot(ctx, [])
        bot.pages["ab1-abc123"] = FakePage()
        k = self._keeper(bot)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertFalse(k.relaunch("ab1-abc123", quiet_alive=True))
        self.assertIn("ab1-abc123", bot.pages)
        self.assertEqual(out.getvalue(), "")

    def test_relaunch_retries_and_reports_failure(self):
        bot = FakeBot(FakeCtx(pages=[]), [])
        k = self._keeper(bot, FakeP(fail_times=99))
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(B.time, "sleep"):
            self.assertFalse(k.relaunch("ab1-abc123"))
        self.assertEqual(len(k.p.chromium.calls), B.RELAUNCH_ATTEMPTS)
        self.assertIn("自动重新打开失败", out.getvalue())

    def test_relaunch_second_attempt_ok(self):
        bot = FakeBot(FakeCtx(pages=[]), [])
        k = self._keeper(bot, FakeP(fail_times=1))
        with redirect_stdout(io.StringIO()), mock.patch.object(B.time, "sleep"), \
                mock.patch.object(B, "show_browser_windows"):
            self.assertTrue(k.relaunch("ab1-abc123"))


class Locks(unittest.TestCase):
    def test_stale_lock_removed(self):
        with tempfile.TemporaryDirectory() as d:
            os.symlink(f"{os.uname().nodename}-999999999", os.path.join(d, "SingletonLock"))
            self.assertEqual(B.remove_stale_profile_locks(d), ["SingletonLock"])

    def test_live_lock_kept(self):
        with tempfile.TemporaryDirectory() as d:
            os.symlink(f"{os.uname().nodename}-{os.getpid()}", os.path.join(d, "SingletonLock"))
            self.assertEqual(B.remove_stale_profile_locks(d), [])
            self.assertTrue(os.path.lexists(os.path.join(d, "SingletonLock")))


class Watch(unittest.TestCase):
    def test_streak(self):
        w = B.NoTableWatch(5)
        for _ in range(4):
            self.assertEqual(w.no_table(), "")
        self.assertEqual(w.no_table(), "relaunch")
        for _ in range(4):
            self.assertEqual(w.no_table(), "")
        self.assertEqual(w.no_table(), "warn")
        w.site_ok()
        for _ in range(4):
            self.assertEqual(w.no_table(), "")
        self.assertEqual(w.no_table(), "relaunch")


if __name__ == "__main__":
    unittest.main()
