# -*- coding: utf-8 -*-
"""圈间自动重启浏览器释放内存（20261211b）的测试：全部用假的浏览器 / 假的 playwright，不开真 Chrome，不点任何按钮，不写真日志。"""
import io
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as M


class FakeCtx:
    def __init__(self, idx=0, close_error=None):
        self.idx = idx
        self.pages = []
        self.close_error = close_error
        self.closed_called = 0

    def close(self):
        self.closed_called += 1
        if self.close_error:
            raise self.close_error


class FakeChromium:
    def __init__(self, fail_times=0, close_error=None):
        self.fail_times = fail_times
        self.close_error = close_error
        self.calls = []
        self.ctxs = []

    def launch_persistent_context(self, udd, **kwargs):
        self.calls.append((udd, kwargs))
        if self.fail_times > 0:
            self.fail_times -= 1
            raise Exception("BrowserType.launch_persistent_context: Opening in existing browser session.")
        c = FakeCtx(len(self.ctxs), self.close_error)
        self.ctxs.append(c)
        return c


class FakeP:
    def __init__(self, fail_times=0, close_error=None):
        self.chromium = FakeChromium(fail_times, close_error)


class FakeBot:
    def __init__(self, ctx):
        self.ctx = ctx
        self.pages = {"s1": object()}
        self.visited = {"s1"}


def make_cfg(tmp, every="__missing__"):
    cfg = dict(M.load_config(os.path.join(HERE, "config.json")))
    cfg["user_data_dir"] = os.path.join(tmp, "browser-profile")
    cfg["browser_zoom_percent"] = 100
    cfg["state_file"] = os.path.join(tmp, "state.json")
    cfg["round_delay_s"] = 0
    if not cfg.get("base_domain"):
        cfg["base_domain"] = "example.invalid"      # 只给假浏览器用，不会访问
    cfg.pop("browser_restart_every_rounds", None)
    if every != "__missing__":
        cfg["browser_restart_every_rounds"] = every
    return cfg


class ConfigParse(unittest.TestCase):
    def test_default_is_5(self):
        self.assertEqual(M.RESTART_DEFAULT_EVERY_ROUNDS, 5)
        self.assertEqual(M.restart_every_rounds({}), 5)

    def test_values(self):
        self.assertEqual(M.restart_every_rounds({"browser_restart_every_rounds": 4}), 4)
        self.assertEqual(M.restart_every_rounds({"browser_restart_every_rounds": "3"}), 3)
        self.assertEqual(M.restart_every_rounds({"browser_restart_every_rounds": 0}), 0)       # 0 = 关闭
        self.assertEqual(M.restart_every_rounds({"browser_restart_every_rounds": -2}), 0)
        self.assertEqual(M.restart_every_rounds({"browser_restart_every_rounds": "abc"}), 5)   # 看不懂 = 默认
        self.assertEqual(M.restart_every_rounds({"browser_restart_every_rounds": None}), 5)
        self.assertEqual(M.restart_every_rounds({"browser_restart_every_rounds": True}), 5)

    def test_example_config_default(self):
        self.assertEqual(M.restart_every_rounds({}), 5)      # 这套 config.json 不随升级覆盖，默认值写在代码里


class Trigger(unittest.TestCase):
    def test_triggers_only_when_due_and_continuing(self):
        f = M.need_scheduled_restart
        self.assertFalse(f(4, 5, True))               # 还没到圈数
        self.assertTrue(f(5, 5, True))                # 到了、还要继续
        self.assertTrue(f(7, 5, True))
        self.assertFalse(f(5, 0, True))               # 0 = 关闭
        self.assertFalse(f(99, 0, True))
        self.assertFalse(f(5, 5, False))              # 最后一圈（不再继续）不重启
        self.assertFalse(f(5, 5, True, stop_now=True))  # 收到停止信号不重启
        self.assertFalse(f(0, 5, True))


class KeeperRestart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.sleep = mock.patch.object(M.time, "sleep", lambda s: None)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def _keeper(self, p, bot=None):
        k = M.BrowserKeeper(p, make_cfg(self.tmp), ["a-1"])
        k.bot = bot
        return k

    def test_restart_closes_old_and_reuses_same_profile(self):
        p = FakeP()
        k = self._keeper(p)
        old = k.launch()
        bot = FakeBot(old)
        k.bot = bot
        buf = io.StringIO()
        with redirect_stdout(buf):
            ok = k.scheduled_restart(5)
        self.assertTrue(ok)
        self.assertEqual(old.closed_called, 1)
        self.assertIsNot(bot.ctx, old)
        self.assertEqual(len(p.chromium.calls), 2)
        self.assertEqual(p.chromium.calls[0][0], p.chromium.calls[1][0])          # 同一个 browser-profile
        self.assertEqual(p.chromium.calls[0][1], p.chromium.calls[1][1])          # 同样的启动参数
        self.assertEqual(bot.pages, {})
        self.assertEqual(bot.visited, set())
        self.assertEqual(k.restarts, 1)
        out = buf.getvalue()
        self.assertIn("已完成第 5 圈，按设置自动重启浏览器释放内存...", out)
        self.assertIn("浏览器重启完成，继续下一圈。", out)

    def test_close_error_is_swallowed_and_still_relaunches(self):
        p = FakeP(close_error=RuntimeError("boom"))
        k = self._keeper(p)
        old = k.launch()
        bot = FakeBot(old)
        k.bot = bot
        with redirect_stdout(io.StringIO()) as buf:
            ok = k.scheduled_restart(3)
        self.assertTrue(ok)
        self.assertIsNot(bot.ctx, old)
        self.assertIn("关闭旧浏览器时出错", buf.getvalue())

    def test_launch_fails_once_then_ok_and_cleans_stale_lock(self):
        p = FakeP()
        k = self._keeper(p)
        old = k.launch()
        bot = FakeBot(old)
        k.bot = bot
        p.chromium.fail_times = 1
        with mock.patch.object(M, "remove_stale_profile_locks", return_value=["SingletonLock"]) as rm, \
                redirect_stdout(io.StringIO()) as buf:
            ok = k.scheduled_restart(2)
        self.assertTrue(ok)
        rm.assert_called_once()
        self.assertIn("清掉了没人用的旧锁", buf.getvalue())
        self.assertIsNot(bot.ctx, old)

    def test_launch_always_fails_no_crash_and_falls_back(self):
        p = FakeP()
        k = self._keeper(p)
        old = k.launch()
        bot = FakeBot(old)
        k.bot = bot
        p.chromium.fail_times = 99
        with mock.patch.object(M, "remove_stale_profile_locks", return_value=[]), redirect_stdout(io.StringIO()) as buf:
            ok = k.scheduled_restart(2)
        self.assertFalse(ok)                          # 不抛异常
        self.assertIs(bot.ctx, old)                   # 还指着已关的旧浏览器 → 下一圈走「浏览器被关掉」自动重开
        self.assertFalse(M.browser_alive(old) and bool(old.pages))   # 旧的已关（假对象没页面 = 视为死了）
        self.assertIn("浏览器重启失败", buf.getvalue())
        self.assertEqual(len(p.chromium.calls), 1 + M.RELAUNCH_ATTEMPTS)
        # 紧接着下一圈开头的自动恢复（原有机制）能把它重开
        p.chromium.fail_times = 0
        with redirect_stdout(io.StringIO()):
            self.assertTrue(k.relaunch())
        self.assertIsNot(bot.ctx, old)


class LoopRestart(unittest.TestCase):
    """跑真的 run() 主循环（假 playwright、假的审核一站），数重启发生在第几圈。"""

    def _run(self, every, max_rounds, stop_after_round=None):
        tmp = tempfile.mkdtemp()
        cfg = make_cfg(tmp, every)
        p = FakeP()
        fake_mod = types.ModuleType("playwright.sync_api")

        class _CM:
            def __enter__(self_):
                return p

            def __exit__(self_, *a):
                return False

        fake_mod.sync_playwright = lambda: _CM()
        pkg = types.ModuleType("playwright")
        sites = ["s1-aaaaaa", "s2-bbbbbb"]
        rounds = {"n": 0}
        stop_file = os.path.join(tmp, "stop.txt")

        def fake_site(bot, site):
            rounds["n"] += 1
            if stop_after_round and rounds["n"] == stop_after_round * len(sites):
                open(stop_file, "w").close()
            return M.SiteBan(site), None, "ok"

        args = types.SimpleNamespace(config=None, once=False, loop=True, readonly=False, calibrate_ban=False,
                                     max_rounds=max_rounds, sites="", check_config=False)
        buf = io.StringIO()
        with mock.patch.dict(sys.modules, {"playwright": pkg, "playwright.sync_api": fake_mod}), \
                mock.patch.object(M, "HERE", tmp), \
                mock.patch.object(M, "STOP_FILE", stop_file), \
                mock.patch.object(M, "load_config", return_value=cfg), \
                mock.patch.object(M, "load_sites", return_value=(list(sites), [])), \
                mock.patch.object(M, "run_one_site", fake_site), \
                mock.patch.object(M, "write_round_log", return_value="x.log"), \
                mock.patch.object(M, "append_report_txt", return_value="x.txt"), \
                mock.patch.object(M, "resolve_report_txt_path", return_value="x.txt"), \
                mock.patch.object(M, "ask", return_value=""), \
                mock.patch.object(M.time, "sleep", lambda s: None), \
                redirect_stdout(buf):
            rc = M.run(args)
        return rc, p, buf.getvalue()

    def test_every_2_over_5_rounds_restarts_after_round_2_and_4_only(self):
        rc, p, out = self._run(2, 5)
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("按设置自动重启浏览器释放内存"), 2)
        self.assertIn("已完成第 2 圈，按设置自动重启浏览器释放内存", out)
        self.assertIn("已完成第 4 圈，按设置自动重启浏览器释放内存", out)
        self.assertNotIn("已完成第 5 圈，按设置自动重启", out)       # 最后一圈不重启
        self.assertEqual(out.count("浏览器重启完成，继续下一圈。"), 2)
        self.assertEqual(len(p.chromium.ctxs), 3)                     # 1 次启动 + 2 次重启
        self.assertEqual([c.closed_called for c in p.chromium.ctxs], [1, 1, 0])
        self.assertEqual(len({call[0] for call in p.chromium.calls}), 1)   # 一直是同一个 profile 目录

    def test_zero_never_restarts(self):
        rc, p, out = self._run(0, 6)
        self.assertEqual(rc, 0)
        self.assertNotIn("自动重启浏览器", out)
        self.assertEqual(len(p.chromium.ctxs), 1)
        self.assertEqual(p.chromium.ctxs[0].closed_called, 0)

    def test_default_is_every_5(self):
        rc, p, out = self._run("__missing__", 7)
        self.assertEqual(out.count("按设置自动重启浏览器释放内存"), 1)
        self.assertIn("已完成第 5 圈", out)

    def test_last_round_equal_to_interval_no_restart(self):
        rc, p, out = self._run(3, 3)
        self.assertNotIn("自动重启浏览器", out)
        self.assertEqual(len(p.chromium.ctxs), 1)

    def test_stop_signal_no_restart(self):
        rc, p, out = self._run(2, 9, stop_after_round=2)
        self.assertNotIn("自动重启浏览器", out)                          # 第 2 圈结束时已收到 stop.txt
        self.assertEqual(len(p.chromium.ctxs), 1)


if __name__ == "__main__":
    unittest.main()
