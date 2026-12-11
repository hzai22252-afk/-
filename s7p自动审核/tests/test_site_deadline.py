# -*- coding: utf-8 -*-
"""一个站卡住 5 分钟 → 只关这个站的标签页、去下一个站（不重启）；整个浏览器真死了才退出。"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import s7p_review as m  # noqa: E402


class FakeDebug(BaseHTTPRequestHandler):
    closed = []
    tabs = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/json/list":
            body = json.dumps(FakeDebug.tabs).encode()
        elif self.path.startswith("/json/close/"):
            FakeDebug.closed.append(self.path.rsplit("/", 1)[-1])
            body = b"Target is closing"
        else:
            body = b"{}"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)


class SiteDeadline(unittest.TestCase):
    def tearDown(self):
        m.end_site()

    def test_not_over_while_progress(self):
        m.begin_site("x", "h", None, stuck_s=300, max_s=1200)
        self.assertEqual(m.site_over(), "")
        m.site_check()                                   # 不抛
        m._SITE["last"] -= 301                           # 5 分钟没进展
        self.assertIn("5分钟", m.site_over())
        with self.assertRaises(m.SiteDeadline):
            m.site_check()

    def test_progress_resets_timer(self):
        m.begin_site("x", "h", None, stuck_s=300, max_s=1200)
        m._SITE["last"] -= 299
        m.touch_progress()
        self.assertEqual(m.site_over(), "")

    def test_max_per_site(self):
        m.begin_site("x", "h", None, stuck_s=300, max_s=1200)
        m._SITE["t0"] -= 1201
        self.assertIn("20", m.site_over())

    def test_not_a_normal_exception(self):
        """SiteDeadline 不能被中途的 except Exception 吞掉。"""
        self.assertFalse(issubclass(m.SiteDeadline, Exception))

    def test_fired_is_not_browser_dead(self):
        err = Exception("Page.evaluate: Target page, context or browser has been closed")
        m.begin_site("x", "h", None)
        self.assertTrue(m.is_browser_dead(err))          # 没关标签页时，这句话才代表浏览器死了
        m._SITE["fired"] = True
        self.assertFalse(m.is_browser_dead(err))         # 我们自己关的标签页，不是浏览器死了
        with self.assertRaises(m.SiteDeadline):
            m.raise_if_fired()

    def test_close_only_this_tab_and_never_the_last(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeDebug)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            FakeDebug.closed = []
            FakeDebug.tabs = [{"id": "T1", "type": "page", "url": "https://a.example/x"},
                              {"id": "T2", "type": "page", "url": "https://b.example/y"},
                              {"id": "S1", "type": "service_worker", "url": "https://b.example/sw"}]
            self.assertIn("1", m.close_tab_http(port, "T2", "b.example"))
            self.assertEqual(FakeDebug.closed, ["T2"])                      # 只关 T2
            FakeDebug.closed = []
            m.close_tab_http(port, None, "a.example")                       # 没有 id 就按域名找
            self.assertEqual(FakeDebug.closed, ["T1"])
            FakeDebug.closed = []
            FakeDebug.tabs = [{"id": "T9", "type": "page", "url": "https://a.example/x"}]
            self.assertIn("不关", m.close_tab_http(port, "T9", "a.example"))   # 最后一个标签页不关
            self.assertEqual(FakeDebug.closed, [])
        finally:
            srv.shutdown()
        self.assertIn("没有调试端口", m.close_tab_http(0, "T1", "a"))

    def test_guard_fires_once_and_closes(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeDebug)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        FakeDebug.closed = []
        FakeDebug.tabs = [{"id": "A", "type": "page", "url": "https://a.example/"}, {"id": "B", "type": "page", "url": "https://b.example/"}]
        m._DEBUG["port"] = srv.server_address[1]

        class L:
            lines = []

            def log(self, msg, echo=True):
                L.lines.append(msg)
        try:
            m.start_site_guard(L)
            m.begin_site("B站", "b.example", "B", stuck_s=1, max_s=1200)
            m._SITE["last"] -= 5
            for _ in range(40):
                if FakeDebug.closed:
                    break
                time.sleep(0.25)
            time.sleep(2.5)                                                  # 再等一轮，确认不会重复关
            self.assertEqual(FakeDebug.closed, ["B"])
            self.assertTrue(m.site_fired())
        finally:
            srv.shutdown()
            m._DEBUG["port"] = 0


class Watchdog(unittest.TestCase):
    def test_hard_watchdog_min_15_minutes_and_marks_stuck_site_done(self):
        tmp = tempfile.mkdtemp()
        old_here, old_exit = m.HERE, m.os._exit
        exited = threading.Event()
        codes = []

        def fake_exit(c):
            codes.append(c)
            exited.set()
            raise SystemExit

        class L:
            def log(self, msg, echo=True):
                pass
        try:
            m.HERE = tmp
            m.os._exit = fake_exit
            m._RUN.update(done=["a", "b"], started="00:13:40")
            m.begin_site("卡的站", "h", None)
            m._PROGRESS["t"] = time.time() - 400           # 400 秒没进展：配置写 300 也不该退出（最少 900 秒）
            m.start_watchdog(300, L())
            self.assertFalse(exited.wait(7))
            m._PROGRESS["t"] = time.time() - 901           # 15 分钟没进展：退出，并把卡住的站记成已审
            self.assertTrue(exited.wait(8))
            self.assertEqual(codes, [m.EXIT_STALLED])
            with open(os.path.join(tmp, "resume.json"), encoding="utf-8") as f:
                d = json.load(f)
            self.assertEqual(d["done"], ["a", "b", "卡的站"])
        finally:
            m.HERE, m.os._exit = old_here, old_exit
            m.end_site()
            m._RUN.update(done=None)
            m._PROGRESS["t"] = time.time() + 10 ** 6       # 让遗留线程不再触发


if __name__ == "__main__":
    unittest.main()
