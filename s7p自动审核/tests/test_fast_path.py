# -*- coding: utf-8 -*-
"""20261211c：快速刷新（直接打开带参数的待提现网址）+ 核对不过自动退回完整流程 + 浏览器定期重启的判断。
全部用假页面，不连任何网站、没有任何账号密码。"""
import ast
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import s7p_review as m  # noqa: E402


class FakeResp:
    def __init__(self, status=200):
        self.status = status


class FakeLoc:
    def __init__(self, n=0):
        self.n = n

    def count(self):
        return self.n


class FakeLogger:
    def __init__(self):
        self.lines = []

    def log(self, msg, echo=True):
        self.lines.append(msg)


class FakePage:
    """goto 记下网址；evaluate 按传入的 JS 返回预设的 read 数据 / 筛选核对结果。"""
    def __init__(self, data=None, chk=None, status=200, url_path="/pay/withdraws", login=False, goto_error=None,
                 selector_error=False):
        self.data = data
        self.chk = chk if chk is not None else {"formCount": 1, "dirty": [], "hasStatus": True}
        self.status = status
        self.url_path = url_path
        self.login = login
        self.goto_error = goto_error
        self.selector_error = selector_error
        self.gotos = []
        self.url = "https://admin.x.invalid" + url_path
        self.waits = []

    def on(self, *a):
        pass

    def goto(self, url, **kw):
        self.gotos.append((url, kw.get("wait_until")))
        if self.goto_error:
            raise self.goto_error
        return FakeResp(self.status)

    def locator(self, sel):
        return FakeLoc(1 if self.login and "password" in sel or self.login and "email_address" in sel else 0)

    def wait_for_selector(self, sel, **kw):
        if self.selector_error:
            raise TimeoutError("no table")

    def wait_for_load_state(self, state, **kw):
        self.waits.append(state)

    def evaluate(self, js, arg=None):
        if js is m.FAST_CHECK_JS:
            return self.chk
        return self.data


def good_data(status="0", size="100"):
    return {"headers": ["UID"], "rows": [], "pageNo": 1, "pageTotal": 1, "statusValue": status, "sizeValue": size,
            "hasNext": False}


def make(page, fast_ok=True):
    site = {"name": "t", "base_url": "https://admin.x.invalid", "withdraw_path": "/pay/withdraws",
            "login_path": "/session/new", "page_size": "100", "host": "admin.x.invalid"}
    cfg = {"page_timeout_s": 5}
    rv = m.SiteReviewer(cfg, site, page, FakeLogger(), True, False, fast_ok=fast_ok)
    rv.res = m.SiteResult("t")
    return rv


class FastSetup(unittest.TestCase):
    def tearDown(self):
        m.end_site()

    def test_fast_ok_one_goto_domcontentloaded_with_params(self):
        pg = FakePage(data=good_data())
        rv = make(pg)
        rv.full_setup = lambda: self.fail("核对都对，不该退回完整流程")
        d = rv.setup()
        self.assertEqual(d["statusValue"], "0")
        self.assertEqual(pg.gotos, [("https://admin.x.invalid/pay/withdraws?status=0&size=100", "domcontentloaded")])
        self.assertEqual(rv.res.fast_used, 1)
        self.assertEqual(rv.res.fast_fallbacks, 0)
        self.assertTrue(rv.fast_ok)

    def _expect_fallback(self, pg, why=""):
        rv = make(pg)
        called = []
        rv.full_setup = lambda: called.append(1) or {"full": True}
        d = rv.setup()
        self.assertEqual(d, {"full": True}, why)
        self.assertEqual(called, [1], why)
        self.assertFalse(rv.fast_ok, why)
        self.assertEqual(rv.res.fast_fallbacks, 1, why)
        self.assertEqual(rv.res.fast_used, 0, why)
        self.assertTrue(any("退回完整流程" in x for x in rv.L.lines), why)

    def test_fallback_wrong_status(self):
        self._expect_fallback(FakePage(data=good_data(status="")), "状态不对")

    def test_fallback_wrong_size(self):
        self._expect_fallback(FakePage(data=good_data(size="20")), "条数不对")

    def test_fallback_login_page(self):
        self._expect_fallback(FakePage(data=good_data(), login=True), "登录页")

    def test_fallback_redirected_elsewhere(self):
        self._expect_fallback(FakePage(data=good_data(), url_path="/session/new"), "跳走了")

    def test_fallback_http_error(self):
        self._expect_fallback(FakePage(data=good_data(), status=502), "HTTP 502")

    def test_fallback_goto_timeout(self):
        self._expect_fallback(FakePage(data=good_data(), goto_error=TimeoutError("Timeout 5000ms exceeded")), "超时")

    def test_fallback_table_missing(self):
        self._expect_fallback(FakePage(data=good_data(), selector_error=True), "表格没出来")

    def test_fallback_read_error(self):
        self._expect_fallback(FakePage(data={"error": "table_count_0"}), "读不到表")

    def test_fallback_dirty_filter(self):
        self._expect_fallback(FakePage(data=good_data(), chk={"formCount": 1, "dirty": ["agent_id"], "hasStatus": True}), "筛选没清")

    def test_fallback_form_missing(self):
        self._expect_fallback(FakePage(data=good_data(), chk={"formCount": 0, "dirty": [], "hasStatus": False}), "没筛选区")

    def test_not_fast_goes_straight_to_full(self):
        pg = FakePage(data=good_data())
        rv = make(pg, fast_ok=False)
        rv.full_setup = lambda: {"full": True}
        self.assertEqual(rv.setup(), {"full": True})
        self.assertEqual(pg.gotos, [])           # 一次网址都没打开
        self.assertEqual(rv.res.fast_fallbacks, 0)

    def test_browser_dead_is_not_swallowed(self):
        pg = FakePage(data=good_data(), goto_error=RuntimeError("Target page, context or browser has been closed"))
        rv = make(pg)
        rv.full_setup = lambda: {"full": True}
        with self.assertRaises(m.BrowserDead):
            rv.setup()

    def test_settle_waits_for_load_before_batch(self):
        pg = FakePage(data=good_data())
        rv = make(pg)
        rv.settle()
        self.assertEqual(pg.waits, ["load"])


class RestartJudgement(unittest.TestCase):
    def test_by_rounds(self):
        self.assertEqual(m.need_browser_restart(4, 5, None, 3000), "")
        self.assertIn("5", m.need_browser_restart(5, 5, None, 3000))
        self.assertEqual(m.need_browser_restart(99, 0, None, 0), "")        # 0 = 不重启

    def test_by_memory(self):
        self.assertEqual(m.need_browser_restart(1, 5, 2999, 3000), "")
        self.assertIn("3500", m.need_browser_restart(1, 5, 3500, 3000))
        self.assertEqual(m.need_browser_restart(1, 5, None, 3000), "")      # 读不到内存就不按内存重启
        self.assertEqual(m.need_browser_restart(1, 5, 9999, 0), "")         # 内存阈值 0 = 不看

    def test_rss_unknown_dir_is_none(self):
        self.assertIsNone(m.browser_rss_mb("/nonexistent/profile-dir-xyz"))


class CodeStaysSafe(unittest.TestCase):
    """新增的代码不能多出任何要点的东西。"""
    def test_defaults(self):
        self.assertTrue(m.DEFAULT_CONFIG["fast_path"])
        self.assertEqual(m.DEFAULT_CONFIG["browser_restart_every_rounds"], 5)
        self.assertEqual(m.DEFAULT_CONFIG["full_reset_every_rounds"], 10)

    def test_allowed_batch_unchanged(self):
        self.assertEqual(sorted(v["label"] for v in m.ALLOWED_BATCH.values()), ["批量没收", "批量通过", "批量锁定"])
        self.assertEqual(set(m.ALLOWED_BATCH), {m.CONFISCATE, m.LOCK, m.PASS})

    def test_only_allowed_clicks(self):
        src = open(os.path.join(HERE, "s7p_review.py"), encoding="utf-8").read()
        tree = ast.parse(src)
        clicks = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                  and n.func.attr in ("click", "dblclick", "check", "uncheck", "tap", "press", "dispatch_event")]
        got = sorted(ast.unparse(c.func.value) for c in clicks)
        self.assertEqual(got, sorted(["btn", "btn", "btn", "cb", "cb", "nxt"]),
                         "点击的对象变了：" + str(got))      # 登录按钮/搜索按钮/批量按钮、勾选框、下一页
        fast = src[src.index("def fast_setup"):src.index("def setup(self)")]
        for bad in (".click(", ".fill(", ".select_option(", ".check(", ".press("):
            self.assertNotIn(bad, fast, "快速刷新里不能有操作")


if __name__ == "__main__":
    unittest.main()
