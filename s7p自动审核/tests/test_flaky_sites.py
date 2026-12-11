# -*- coding: utf-8 -*-
"""20261212c：对付网络抽风站。
1) 打开/加载超时默认 15 秒（page_goto_timeout_ms）；当圈卡住最多 F5 重来 1 次；
2) 连续 3 圈打开超时 -> 冷却跳过 2 圈；冷却后再失败 -> 再冷却 2 圈；成功 -> 清零；
3) 提交阶段仍然不重试、提交后等页面的时间不变。
全部用假页面，不连任何网站、没有任何账号密码。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import s7p_review as m  # noqa: E402
from rules import PASS  # noqa: E402


class FakeLogger:
    def __init__(self):
        self.lines = []

    def log(self, msg, echo=True):
        self.lines.append(msg)


class StuckPage:
    def __init__(self):
        self.reloads = 0

    def on(self, *a):
        pass

    def reload(self, **kw):
        self.reloads += 1


SITE = {"name": "t", "base_url": "https://admin.x.invalid", "withdraw_path": "/pay/withdraws",
        "login_path": "/session/new", "page_size": "100", "host": "admin.x.invalid"}


def reviewer(cfg=None, page=None):
    rv = m.SiteReviewer(dict(cfg or {}), SITE, page or StuckPage(), FakeLogger(), True, False, fast_ok=False)
    rv.res = m.SiteResult("t")
    return rv


class Timeouts(unittest.TestCase):
    def test_default_goto_timeout_15s(self):
        self.assertEqual(m.DEFAULT_CONFIG["page_goto_timeout_ms"], 15000)
        self.assertEqual(m.page_goto_timeout_ms({}), 15000)
        # 盒子 config 里旧的 page_timeout_s=30 不影响打开超时
        self.assertEqual(m.page_goto_timeout_ms({"page_timeout_s": 30}), 15000)
        self.assertEqual(reviewer({"page_timeout_s": 30}).timeout_ms, 15000)

    def test_goto_timeout_configurable(self):
        self.assertEqual(m.page_goto_timeout_ms({"page_goto_timeout_ms": 20000}), 20000)
        self.assertEqual(m.page_goto_timeout_ms({"page_goto_timeout_ms": 0}), 15000)
        self.assertEqual(m.page_goto_timeout_ms({"page_goto_timeout_ms": "abc"}), 15000)

    def test_submit_wait_unchanged_30s(self):
        self.assertEqual(reviewer({"page_timeout_s": 30}).submit_timeout_ms, 30000)
        src = open(os.path.join(HERE, "s7p_review.py"), encoding="utf-8").read()
        self.assertIn("with p.expect_navigation(timeout=self.submit_timeout_ms):", src)


class ReloadLimit(unittest.TestCase):
    def tearDown(self):
        m.end_site()

    def _run_always_timeout(self, cfg):
        pg = StuckPage()
        rv = reviewer(cfg, pg)
        calls = []

        def boom():
            calls.append(1)
            raise TimeoutError("Page.goto: Timeout 15000ms exceeded.")
        rv.setup = boom
        res = rv.review()
        return pg, calls, res

    def test_default_retry_once_then_skip(self):
        self.assertEqual(m.max_reload_retries({"max_reloads_per_round": 3}), 1)   # 旧项 3 不再生效
        pg, calls, res = self._run_always_timeout({"max_reloads_per_round": 3})
        self.assertEqual(pg.reloads, 1)         # 只 F5 重来 1 次
        self.assertEqual(len(calls), 2)         # 第一次 + 重来 1 次
        self.assertFalse(res.finished)
        self.assertTrue(res.open_failed)
        self.assertTrue(m.is_open_failure(res))

    def test_retry_limit_configurable(self):
        pg, calls, res = self._run_always_timeout({"max_reload_retries_per_round": 2})
        self.assertEqual(pg.reloads, 2)
        pg, calls, res = self._run_always_timeout({"max_reload_retries_per_round": 0})
        self.assertEqual(pg.reloads, 0)

    def test_submit_pending_never_retried(self):
        pg = StuckPage()
        rv = reviewer({}, pg)
        state = {"n": 0}

        def setup():
            state["n"] += 1
            raise m.SubmitPending("123")
        rv.setup = setup
        res = rv.review()
        self.assertEqual(state["n"], 1)
        self.assertEqual(pg.reloads, 0)
        self.assertFalse(m.is_open_failure(res))
        src = open(os.path.join(HERE, "s7p_review.py"), encoding="utf-8").read()
        i = src.index("except SubmitPending:")
        self.assertIn("不重试（避免重复提交）", src[i:i + 200])


class OpenFailureClassify(unittest.TestCase):
    def test_cannot_open_counts(self):
        r = m.SiteResult("v2", errors=["跳过这个站：打不开后台（net::ERR_CONNECTION_TIMED_OUT）"])
        self.assertTrue(m.is_open_failure(r))

    def test_normal_empty_not_counted(self):
        r = m.SiteResult("v2")
        r.finished = True
        self.assertFalse(m.is_open_failure(r))

    def test_login_skip_not_counted(self):
        r = m.SiteResult("v2", errors=["跳过这个站：登录不上"])
        self.assertFalse(m.is_open_failure(r))

    def test_after_submit_not_counted(self):
        r = m.SiteResult("v2", errors=["批量通过 已确认但页面一直没回来（提交很可能已发出，没有重试），请回后台核对：1"])
        self.assertFalse(m.is_open_failure(r))
        r2 = m.SiteResult("v2", errors=["多次卡住"])
        r2.open_failed = True
        r2.done[PASS].append(object())
        self.assertFalse(m.is_open_failure(r2))


class Cooldown(unittest.TestCase):
    def test_defaults(self):
        c = m.FlakyCooldown({})
        self.assertEqual((c.threshold, c.skip_rounds), (3, 2))
        self.assertTrue(c.enabled)

    def test_three_fails_then_skip_two_rounds(self):
        c = m.FlakyCooldown({})
        seq = []
        for _ in range(3):
            self.assertIsNone(c.skip_this_round("v2"))
            seq.append(c.record("v2", True))
        self.assertIsNone(seq[0])
        self.assertIsNone(seq[1])
        self.assertIn("进入冷却", seq[2])
        msg = c.skip_this_round("v2")
        self.assertEqual(msg, "[v2] 连续 3 圈打开超时，冷却跳过本圈（剩余 2 圈）")
        self.assertEqual(c.skip_this_round("v2"), "[v2] 连续 3 圈打开超时，冷却跳过本圈（剩余 1 圈）")
        # 冷却满 2 圈，下一圈重新尝试
        self.assertIsNone(c.skip_this_round("v2"))

    def test_success_after_cooldown_resets(self):
        c = m.FlakyCooldown({})
        for _ in range(3):
            c.record("v2", True)
        c.skip_this_round("v2")
        c.skip_this_round("v2")
        self.assertIsNone(c.skip_this_round("v2"))
        note = c.record("v2", False)
        self.assertIn("恢复每圈必看", note)
        self.assertNotIn("v2", c.fails)
        # 之后要重新连续 3 圈才冷却
        self.assertIsNone(c.record("v2", True))
        self.assertIsNone(c.record("v2", True))
        self.assertIsNone(c.skip_this_round("v2"))
        self.assertIn("进入冷却", c.record("v2", True))

    def test_fail_after_cooldown_recools(self):
        c = m.FlakyCooldown({})
        for _ in range(3):
            c.record("v2", True)
        c.skip_this_round("v2")
        c.skip_this_round("v2")
        self.assertIsNone(c.skip_this_round("v2"))
        self.assertIn("再次冷却", c.record("v2", True))
        self.assertIsNotNone(c.skip_this_round("v2"))
        self.assertIsNotNone(c.skip_this_round("v2"))
        self.assertIsNone(c.skip_this_round("v2"))

    def test_non_consecutive_resets(self):
        c = m.FlakyCooldown({})
        c.record("py7", True)
        c.record("py7", True)
        c.record("py7", False)
        self.assertIsNone(c.record("py7", True))
        self.assertIsNone(c.record("py7", True))
        self.assertIsNone(c.skip_this_round("py7"))

    def test_sites_independent(self):
        c = m.FlakyCooldown({})
        for _ in range(3):
            c.record("v2", True)
        self.assertIsNone(c.skip_this_round("n97"))
        self.assertIsNotNone(c.skip_this_round("v2"))

    def test_disabled(self):
        c = m.FlakyCooldown({"flaky_cooldown_fail_threshold": 0})
        for _ in range(5):
            c.record("v2", True)
        self.assertIsNone(c.skip_this_round("v2"))

    def test_main_loop_wired(self):
        src = open(os.path.join(HERE, "s7p_review.py"), encoding="utf-8").read()
        self.assertIn("flaky = FlakyCooldown(cfg)", src)
        self.assertIn("cool_msg = flaky.skip_this_round(s[\"name\"])", src)
        self.assertIn("flaky.record(s[\"name\"]", src)


if __name__ == "__main__":
    unittest.main()
