# -*- coding: utf-8 -*-
"""卡住后同一圈重试一次：不重复提交、不重复计数（不开浏览器）。"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A


class PWTimeout(Exception):
    pass
PWTimeout.__module__ = "playwright._impl._errors"


class TestRetry(unittest.TestCase):
    def setUp(self):
        self.rv = A.Reviewer(A.load_config(None), None, False)
        self.stuck = []
        self.rv.on_stuck = lambda site, e: self.stuck.append(site)
        self.prepared = []
        self.rv.prepare_retry = lambda site: self.prepared.append(site)

    def run_seq(self, seq):
        calls = []

        def fake(site):
            step = seq[len(calls)]
            calls.append(site)
            res = A.SiteResult(site)
            self.rv.cur = res
            res.approved, res.rejected, res.left = step.get("approved", 0), step.get("rejected", 0), step.get("left", 0)
            if step.get("confirm_stuck"):
                self.rv.confirm_in_flight = True
            if "raise" in step:
                raise step["raise"]
            return res
        self.rv.review_site = fake
        buf = io.StringIO()
        err = None
        with redirect_stdout(buf):
            try:
                res = self.rv.review_site_with_retry("9n-000000")
            except Exception as e:
                err, res = e, None
        return res, err, len(calls), buf.getvalue()

    def test_no_error_no_retry(self):
        res, err, n, out = self.run_seq([{"approved": 1}])
        self.assertIsNone(err)
        self.assertEqual((n, res.approved), (1, 1))
        self.assertEqual(self.stuck, [])

    def test_retry_success_adds_first_submitted_counts(self):
        res, err, n, out = self.run_seq([{"rejected": 2, "left": 5, "raise": PWTimeout("t")},
                                         {"approved": 1, "left": 3}])
        self.assertIsNone(err)
        self.assertEqual(n, 2)
        self.assertEqual((res.approved, res.rejected, res.left), (1, 2, 3))   # 留 用重试时重新读到的
        self.assertEqual(self.prepared, ["9n-000000"])
        self.assertIn("[重试] 9n 卡住，刷新后重试一次", out)
        self.assertIn("[重试] 9n 重试成功", out)

    def test_retry_fails_again_carries_first_counts(self):
        res, err, n, out = self.run_seq([{"approved": 1, "raise": PWTimeout("t1")},
                                         {"rejected": 0, "raise": PWTimeout("t2")}])
        self.assertIsInstance(err, A.RetryFailed)
        self.assertEqual(n, 2)
        self.assertEqual(err.partial.approved, 1)
        self.assertEqual(len(self.stuck), 2)
        self.assertIn("[重试] 9n 重试仍失败，跳过", out)

    def test_stuck_on_confirm_click_does_not_retry(self):
        res, err, n, out = self.run_seq([{"confirm_stuck": True, "raise": PWTimeout("confirm")}])
        self.assertIsInstance(err, PWTimeout)
        self.assertEqual(n, 1)
        self.assertEqual(self.prepared, [])
        self.assertFalse(self.rv.confirm_in_flight)

    def test_siteskip_not_retried(self):
        res, err, n, out = self.run_seq([{"raise": A.SiteSkip("需要登录")}])
        self.assertIsInstance(err, A.SiteSkip)
        self.assertEqual(n, 1)

    def test_non_playwright_error_not_retried(self):
        res, err, n, out = self.run_seq([{"raise": ValueError("x")}])
        self.assertIsInstance(err, ValueError)
        self.assertEqual(n, 1)


if __name__ == "__main__":
    unittest.main()
