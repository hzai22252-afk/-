# -*- coding: utf-8 -*-
"""防抢焦点专项测试（20261211c）：默认配置下，切站、运行主循环、圈间重启 Chrome、浏览器被关掉重开，
都【不会】调用 bring_to_front() 或把窗口强行置顶/最大化；只有 config.json 里写 "bring_window_to_front": true 才会。
全部用假的浏览器 / 假的 playwright，不开真 Chrome，不点任何按钮，不写真日志。"""
import ast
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

SRC_PATH = os.path.join(HERE, "apex_ban.py")
EVENTS = []        # 记下所有「抢焦点」类调用：bring_to_front / 新建 CDP 会话 / setWindowBounds


class GuardPage:
    url = "about:blank"

    def bring_to_front(self):
        EVENTS.append("bring_to_front")


class GuardCDP:
    def send(self, method, params=None):
        EVENTS.append("cdp:" + method)
        return {"windowId": 1}


class FakeCtx:
    def __init__(self, idx=0, close_error=None):
        self.idx = idx
        self.pages = [GuardPage(), GuardPage()]
        self.close_error = close_error
        self.closed_called = 0

    def new_cdp_session(self, page):
        EVENTS.append("new_cdp_session")
        return GuardCDP()

    def close(self):
        self.closed_called += 1
        if self.close_error:
            raise self.close_error


class FakeChromium:
    def __init__(self):
        self.calls = []
        self.ctxs = []

    def launch_persistent_context(self, udd, **kwargs):
        self.calls.append((udd, kwargs))
        c = FakeCtx(len(self.ctxs))
        self.ctxs.append(c)
        return c


class FakeP:
    def __init__(self):
        self.chromium = FakeChromium()


class FakeBot:
    def __init__(self, ctx):
        self.ctx = ctx
        self.pages = {"s1": object()}
        self.visited = {"s1"}


def make_cfg(tmp, every="__missing__", **extra):
    cfg = dict(M.load_config(os.path.join(HERE, "config.json")))
    cfg["user_data_dir"] = os.path.join(tmp, "browser-profile")
    cfg["browser_zoom_percent"] = 100
    cfg["state_file"] = os.path.join(tmp, "state.json")
    cfg["round_delay_s"] = 0
    if not cfg.get("base_domain"):
        cfg["base_domain"] = "example.invalid"      # 只给假浏览器用，不会访问
    cfg.pop("browser_restart_every_rounds", None)
    cfg.pop("bring_window_to_front", None)
    if every != "__missing__":
        cfg["browser_restart_every_rounds"] = every
    cfg.update(extra)
    return cfg


class FocusSwitch(unittest.TestCase):
    def test_default_off_values(self):
        f = M.window_focus_enabled
        for cfg in (None, {}, {"bring_window_to_front": False}, {"bring_window_to_front": None},
                    {"bring_window_to_front": "false"}, {"bring_window_to_front": 0},
                    {"bring_window_to_front": "no"}, {"bring_window_to_front": "abc"}):
            self.assertFalse(f(cfg), cfg)

    def test_explicit_on_values(self):
        f = M.window_focus_enabled
        for v in (True, "true", "True", "yes", "1", "on"):
            self.assertTrue(f({"bring_window_to_front": v}), v)


class ShowBrowserWindows(unittest.TestCase):
    def setUp(self):
        del EVENTS[:]

    def test_default_does_nothing(self):
        for cfg in (None, {}, {"bring_window_to_front": False}):
            ctx = FakeCtx()
            M.show_browser_windows(ctx)  if cfg is None else M.show_browser_windows(ctx, cfg)
        self.assertEqual(EVENTS, [])

    def test_opt_in_still_works(self):
        ctx = FakeCtx()
        M.show_browser_windows(ctx, {"bring_window_to_front": True})
        self.assertEqual(EVENTS.count("bring_to_front"), 2)
        self.assertIn("cdp:Browser.setWindowBounds", EVENTS)


class OpenSite(unittest.TestCase):
    def setUp(self):
        del EVENTS[:]

    def _open(self, cfg):
        cls = getattr(M, "Reviewer", None) or getattr(M, "BanBot")
        page = mock.MagicMock()
        page.url = "https://a-1.example.invalid/?#/layout/payment/paymentWithdraw" + getattr(M, "IPDEVICE_PATH_PART", "")
        page.bring_to_front.side_effect = lambda: EVENTS.append("bring_to_front")
        page.locator.return_value.count.return_value = 1
        me = mock.MagicMock()
        me.cfg = cfg
        me.visited = {"a-1"}
        me.get_page.return_value = page
        me.extract.return_value = {}
        me._table_visible.return_value = True
        with mock.patch.object(M, "site_url", return_value="https://a-1.example.invalid/"), \
                mock.patch.object(M, "host_matches", return_value=True):
            return cls.open_site(me, "a-1"), page

    def test_switch_site_default_no_bring_to_front(self):
        got, page = self._open({})
        self.assertIs(got, page)
        self.assertEqual(EVENTS, [])
        page.bring_to_front.assert_not_called()

    def test_switch_site_explicit_false(self):
        self._open({"bring_window_to_front": False})
        self.assertEqual(EVENTS, [])

    def test_switch_site_opt_in(self):
        self._open({"bring_window_to_front": True})
        self.assertEqual(EVENTS, ["bring_to_front"])


class KeeperNoFocus(unittest.TestCase):
    def setUp(self):
        del EVENTS[:]
        self.tmp = tempfile.mkdtemp()
        sl = mock.patch.object(M.time, "sleep", lambda s: None)
        sl.start()
        self.addCleanup(sl.stop)

    def _keeper(self, p, **extra):
        k = M.BrowserKeeper(p, make_cfg(self.tmp, **extra), ["a-1"])
        return k

    def test_launch_restart_relaunch_default_never_focus(self):
        p = FakeP()
        k = self._keeper(p)
        old = k.launch()
        bot = FakeBot(old)
        k.bot = bot
        with redirect_stdout(io.StringIO()):
            self.assertTrue(k.scheduled_restart(5))           # 圈间重启 Chrome
            bot.ctx.closed_called = 0
            with mock.patch.object(M, "browser_alive", return_value=False):
                self.assertTrue(k.relaunch())                  # 浏览器被关掉后自动重开
        self.assertEqual(len(p.chromium.ctxs), 3)
        self.assertEqual(EVENTS, [])

    def test_launch_args_keep_maximized_window_unchanged(self):
        p = FakeP()
        k = self._keeper(p)
        k.launch()
        kw = p.chromium.calls[0][1]
        self.assertIn("--start-maximized", kw["args"])
        self.assertFalse(kw["headless"])
        self.assertTrue(kw["no_viewport"])

    def test_opt_in_restart_focuses(self):
        p = FakeP()
        k = self._keeper(p, bring_window_to_front=True)
        bot = FakeBot(k.launch())
        k.bot = bot
        with redirect_stdout(io.StringIO()):
            self.assertTrue(k.scheduled_restart(5))
        self.assertIn("bring_to_front", EVENTS)


class LoopNoFocus(unittest.TestCase):
    """跑真的主循环（假 playwright、假的审核一站）：默认配置下整个运行 + 圈间重启 Chrome 都不抢焦点。"""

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

    def setUp(self):
        del EVENTS[:]

    def test_default_run_with_restarts_never_focus(self):
        rc, p, out = self._run(2, 5)
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("浏览器重启完成，继续下一圈。"), 2)       # 圈间重启确实发生了
        self.assertEqual(len(p.chromium.ctxs), 3)
        self.assertEqual(EVENTS, [])


class SourceGuard(unittest.TestCase):
    """读源码：bring_to_front / setWindowBounds 只允许出现在 open_site 和 show_browser_windows 里，且都在开关后面。"""

    def test_only_guarded_calls(self):
        with open(SRC_PATH, encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src)
        found = []

        class V(ast.NodeVisitor):
            def __init__(self):
                self.fn = []
                self.guards = []

            def visit_FunctionDef(self, node):
                self.fn.append(node.name)
                self.generic_visit(node)
                self.fn.pop()

            def visit_If(self, node):
                g = "window_focus_enabled" in ast.dump(node.test)
                if g:
                    self.guards.append(node)
                for b in node.body:
                    self.visit(b)
                if g:
                    self.guards.pop()
                for b in node.orelse:
                    self.visit(b)

            def visit_Attribute(self, node):
                if node.attr == "bring_to_front":
                    found.append((self.fn[-1] if self.fn else "", bool(self.guards), node.lineno))
                self.generic_visit(node)

        V().visit(tree)
        self.assertTrue(found)
        for fn, guarded, line in found:
            self.assertIn(fn, ("open_site", "show_browser_windows"), f"第 {line} 行 bring_to_front 出现在 {fn}")
            if fn == "open_site":
                self.assertTrue(guarded, f"第 {line} 行 open_site 里的 bring_to_front 没有开关保护")
        # show_browser_windows 一开头必须先判开关再返回
        fn = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "show_browser_windows"][0]
        body = [b for b in fn.body if not (isinstance(b, ast.Expr) and isinstance(getattr(b, "value", None), ast.Constant))]
        self.assertIsInstance(body[0], ast.If)
        self.assertIn("window_focus_enabled", ast.dump(body[0].test))
        self.assertIsInstance(body[0].body[0], ast.Return)
        # setWindowBounds 只能在 show_browser_windows 里
        for i, line in enumerate(src.splitlines(), 1):
            if "setWindowBounds" in line:
                self.assertTrue(fn.lineno <= i <= fn.end_lineno, f"第 {i} 行 setWindowBounds 不在 show_browser_windows 里")


if __name__ == "__main__":
    unittest.main()
