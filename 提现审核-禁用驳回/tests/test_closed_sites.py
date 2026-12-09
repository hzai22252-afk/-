# -*- coding: utf-8 -*-
"""已关闭平台（CLOSED_SITES，例如 boss7）在读站点列表时自动跳过。站点名都用占位写法 -000000。"""
import contextlib, io, os, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as M


class ClosedSites(unittest.TestCase):
    def setUp(self):
        M._CLOSED_SITE_LOGGED.clear()

    def _quiet(self, fn, *a):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            r = fn(*a)
        return r, buf.getvalue()

    def test_constant(self):
        self.assertIn("boss7", M.CLOSED_SITES)

    def test_code(self):
        for s in ("boss7-000000", "BOSS7-000000", "https://BOSS7-000000.example.invalid/?#/x",
                  "boss7-000000.example.invalid", "boss7"):
            self.assertEqual(M.closed_site_code(s), "boss7", s)
        self.assertEqual(M.closed_site_code("boss70-000000"), "boss70")
        self.assertEqual(M.closed_site_code("9n-000000"), "9n")

    def test_skip_and_log_once(self):
        src = ["ck7-000000", "boss7-000000", "https://BOSS7-000000.example.invalid/", "boss70-000000", "po7-000000"]
        (kept, out1) = self._quiet(M.drop_closed_sites, src)
        self.assertEqual(kept, ["ck7-000000", "boss70-000000", "po7-000000"])
        self.assertEqual(out1.count("boss7 平台已关闭，跳过"), 1)
        (_, out2) = self._quiet(M.drop_closed_sites, src)
        self.assertEqual(out2, "")          # 每圈重读也不重复提示


    def test_sites_loader_skips_closed(self):
        text = "# c\nck7-000000\nboss7-000000\nhttps://boss7-000000.example.invalid/?#/layout\npo7-000000\n"
        ((sites, bad), out) = self._quiet(M.parse_sites_text, text, "example.invalid")
        self.assertEqual(sites, ["ck7-000000", "po7-000000"])
        self.assertEqual(bad, [])
        self.assertIn("boss7 平台已关闭，跳过", out)

if __name__ == "__main__":
    unittest.main()
