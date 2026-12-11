# -*- coding: utf-8 -*-
"""20261211d：留单首次发现时间记录 + 超时未处理红标提醒。全部用假数据 + 假时钟，不连任何网站、没有任何账号密码。"""
import ast
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import left_overdue as LO  # noqa: E402
import s7p_review as m  # noqa: E402
import rules  # noqa: E402
from rules import Row, Decision, LEAVE  # noqa: E402

ANSI = re.compile(r"\x1b\[")


def read_text(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write_text(p, t):
    with open(p, "w", encoding="utf-8") as f:
        f.write(t)


def load_json(p):
    return json.loads(read_text(p))


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def adv(self, minutes):
        self.t += minutes * 60


def item(wid, uid="1001", amount="300", reason="原因甲"):
    return {"key": wid, "uid": uid, "order_no": wid, "amount": amount, "reason": reason}


class ConfigMinutes(unittest.TestCase):
    def test_default_10(self):
        self.assertEqual(LO.overdue_minutes({}), 10.0)
        self.assertEqual(LO.overdue_minutes(None), 10.0)
        self.assertEqual(LO.overdue_minutes({"left_overdue_minutes": None}), 10.0)

    def test_values(self):
        self.assertEqual(LO.overdue_minutes({"left_overdue_minutes": 5}), 5.0)
        self.assertEqual(LO.overdue_minutes({"left_overdue_minutes": 2.5}), 2.5)
        self.assertEqual(LO.overdue_minutes({"left_overdue_minutes": "7"}), 7.0)

    def test_off(self):
        self.assertEqual(LO.overdue_minutes({"left_overdue_minutes": 0}), 0.0)
        self.assertEqual(LO.overdue_minutes({"left_overdue_minutes": -3}), 0.0)

    def test_garbage_falls_back_to_default(self):
        for bad in ("abc", True, [], {}, float("nan")):
            self.assertEqual(LO.overdue_minutes({"left_overdue_minutes": bad}), 10.0, bad)

    def test_default_in_script_config(self):
        self.assertEqual(m.DEFAULT_CONFIG["left_overdue_minutes"], 10)


class Tracker(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.path = os.path.join(self.d, "left_seen.json")
        self.clk = Clock()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def tr(self, minutes=10):
        return LO.LeftTracker(self.path, minutes, now_fn=self.clk)

    def test_first_seen_recorded_and_kept(self):
        t = self.tr()
        a = t.observe_site("s1", [item("w1")], True)
        self.assertAlmostEqual(a["w1"].waited_min, 0)
        self.assertFalse(a["w1"].overdue)
        t0 = a["w1"].first_seen
        self.clk.adv(4)
        b = t.observe_site("s1", [item("w1")], True)
        self.assertEqual(b["w1"].first_seen, t0)
        self.assertAlmostEqual(b["w1"].waited_min, 4)
        self.assertFalse(b["w1"].overdue)

    def test_overdue_threshold(self):
        t = self.tr(10)
        t.observe_site("s1", [item("w1")], True)
        self.clk.adv(9.9)
        self.assertFalse(t.observe_site("s1", [item("w1")], True)["w1"].overdue)
        self.clk.adv(0.1)
        i = t.observe_site("s1", [item("w1")], True)["w1"]
        self.assertTrue(i.overdue)
        self.assertEqual(i.tag(), "[超时 10 分钟]")

    def test_custom_threshold(self):
        t = self.tr(2)
        t.observe_site("s1", [item("w1")], True)
        self.clk.adv(2)
        self.assertTrue(t.observe_site("s1", [item("w1")], True)["w1"].overdue)

    def test_persists_across_restart(self):
        self.tr().observe_site("s1", [item("w1")], True)
        self.clk.adv(12)
        i = self.tr().observe_site("s1", [item("w1")], True)["w1"]      # 新 tracker = 脚本重启
        self.assertTrue(i.overdue)
        self.assertAlmostEqual(i.waited_min, 12)

    def test_vanished_order_cleaned_when_site_clean(self):
        t = self.tr()
        t.observe_site("s1", [item("w1"), item("w2")], True)
        self.clk.adv(3)
        t.observe_site("s1", [item("w2")], True)
        data = load_json(self.path)
        self.assertEqual(sorted(data), ["s1|w2"])
        # w1 再次出现 = 全新的计时
        self.clk.adv(20)
        i = t.observe_site("s1", [item("w1"), item("w2")], True)
        self.assertAlmostEqual(i["w1"].waited_min, 0)
        self.assertTrue(i["w2"].overdue)

    def test_not_clean_site_keeps_old_timers(self):
        t = self.tr()
        t.observe_site("s1", [item("w1"), item("w2")], True)
        self.clk.adv(15)
        out = t.observe_site("s1", [], False)          # 这一圈跳过/出错：什么都没读到
        self.assertEqual(out, {})
        data = load_json(self.path)
        self.assertEqual(sorted(data), ["s1|w1", "s1|w2"])
        i = t.observe_site("s1", [item("w1")], True)["w1"]
        self.assertAlmostEqual(i.waited_min, 15)       # 没清零
        self.assertTrue(i.overdue)

    def test_not_clean_with_partial_list_keeps_missing(self):
        t = self.tr()
        t.observe_site("s1", [item("w1"), item("w2")], True)
        self.clk.adv(11)
        t.observe_site("s1", [item("w1")], False)
        self.assertIn("s1|w2", load_json(self.path))

    def test_other_sites_untouched_by_clean(self):
        t = self.tr()
        t.observe_site("s1", [item("w1")], True)
        t.observe_site("s2", [item("w9")], True)
        t.observe_site("s1", [], True)
        self.assertEqual(sorted(load_json(self.path)), ["s2|w9"])

    def test_same_wid_different_sites_separate(self):
        t = self.tr()
        t.observe_site("s1", [item("5")], True)
        self.clk.adv(11)
        t.observe_site("s2", [item("5")], True)
        a = t.observe_site("s1", [item("5")], True)["5"]
        b = t.observe_site("s2", [item("5")], True)["5"]
        self.assertTrue(a.overdue)
        self.assertFalse(b.overdue)

    def test_disabled_does_no_io(self):
        t = self.tr(0)
        self.assertEqual(t.observe_site("s1", [item("w1")], True), {})
        self.assertFalse(os.path.exists(self.path))
        t.prune_unknown_sites([])
        self.assertFalse(os.path.exists(self.path))

    def test_negative_minutes_disabled(self):
        self.assertFalse(self.tr(LO.overdue_minutes({"left_overdue_minutes": -1})).enabled)

    def test_corrupt_file_is_ignored(self):
        write_text(self.path, "{not json")
        i = self.tr().observe_site("s1", [item("w1")], True)["w1"]
        self.assertAlmostEqual(i.waited_min, 0)
        load_json(self.path)       # 之后写出来的是好文件

    def test_wrong_shape_entries_dropped(self):
        write_text(self.path, json.dumps({"s1|w1": "x", "s1|w2": {"t": "bad"}, "s1|w3": {"t": self.clk() - 1200}}))
        out = self.tr().observe_site("s1", [item("w1"), item("w3")], True)
        self.assertFalse(out["w1"].overdue)
        self.assertTrue(out["w3"].overdue)

    def test_unwritable_path_does_not_raise(self):
        t = LO.LeftTracker(os.path.join(self.d, "no", "such", "dir", "x.json"), 10, now_fn=self.clk)
        out = t.observe_site("s1", [item("w1")], True)
        self.assertIn("w1", out)

    def test_prune_unknown_sites_only_old(self):
        t = self.tr()
        t.observe_site("gone", [item("w1")], True)
        t.observe_site("live", [item("w2")], True)
        self.clk.adv(60 * 24 * 3)
        t.prune_unknown_sites(["live"])
        self.assertIn("gone|w1", load_json(self.path))     # 才 3 天，不清
        self.clk.adv(60 * 24 * 5)
        t.prune_unknown_sites(["live"])
        data = load_json(self.path)
        self.assertNotIn("gone|w1", data)
        self.assertIn("live|w2", data)

    def test_no_network_or_sleep_in_module(self):
        src = read_text(os.path.join(HERE, "left_overdue.py"))
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for bad in ("sleep", "urlopen", "socket", "requests", "playwright", "click", "goto", "page"):
            self.assertNotIn(bad, names)


class Format(unittest.TestCase):
    def info(self, **kw):
        base = dict(site="s1", key="w1", uid="1001", order_no="w1", amount="300", reason="原因甲",
                    first_seen=1_800_000_000.0, waited_min=12.7, overdue=True, tz=LO.timezone.utc)
        base.update(kw)
        return LO.LeftInfo(**base)

    def test_line_content(self):
        ln = self.info().line()
        for part in ("【超时 12 分钟】", "[s1]", "UID 1001", "订单 w1", "金额 300", "首次发现 ", "原因：原因甲"):
            self.assertIn(part, ln)
        self.assertRegex(ln, r"首次发现 \d\d:\d\d")
        self.assertFalse(ANSI.search(ln))

    def test_line_without_order_no(self):
        self.assertNotIn("订单", self.info(order_no="").line())

    def test_first_seen_uses_given_timezone(self):
        tz4 = LO.timezone(LO.timedelta(hours=4))
        base = 1_800_000_000.0
        self.assertNotEqual(LO.fmt_hm(base, LO.timezone.utc), LO.fmt_hm(base, tz4))
        self.assertEqual(self.info(tz=tz4).first_seen_hm, LO.fmt_hm(base, tz4))

    def test_block(self):
        b = LO.overdue_block([self.info(), self.info(key="w2", order_no="w2", overdue=False, waited_min=1)], 10)
        self.assertTrue(b.startswith("🔴 超时未处理（≥10分钟，共 1 单）："))
        self.assertEqual(len(b.splitlines()), 2)
        self.assertFalse(ANSI.search(b))

    def test_block_empty_when_none_or_disabled(self):
        self.assertEqual(LO.overdue_block([self.info(overdue=False)], 10), "")
        self.assertEqual(LO.overdue_block([self.info()], 0), "")

    def test_block_oldest_first(self):
        b = LO.overdue_block([self.info(key="a", uid="AAA", first_seen=2000.0),
                              self.info(key="b", uid="BBB", first_seen=1000.0)], 10)
        self.assertLess(b.index("BBB"), b.index("AAA"))

    def test_colorize(self):
        red = LO.colorize_overdue("普通行\n【超时 12 分钟】[s1] UID 1\n    UID 2  原因：x  [超时 11 分钟]\n🔴 超时未处理（≥10分钟，共 2 单）：", True)
        lines = red.split("\n")
        self.assertNotIn("\x1b", lines[0])
        for ln in lines[1:]:
            self.assertTrue(ln.startswith("\x1b[1;41;97m") and ln.endswith("\x1b[0m"), ln)
        self.assertEqual(LO.strip_ansi(red), "普通行\n【超时 12 分钟】[s1] UID 1\n    UID 2  原因：x  [超时 11 分钟]\n🔴 超时未处理（≥10分钟，共 2 单）：")

    def test_colorize_off_is_identity(self):
        t = "【超时 12 分钟】x\n别的"
        self.assertEqual(LO.colorize_overdue(t, False), t)

    def test_color_never_enabled_when_not_tty(self):
        class S:
            def isatty(self):
                return False
        LO._COLOR_STATE["on"] = None
        try:
            self.assertFalse(LO.console_color_enabled(S()))
        finally:
            LO._COLOR_STATE["on"] = None

    def test_vt_failure_is_silent(self):
        # 非 Windows 没有 ctypes.windll → 返回 False，不抛
        self.assertIn(LO.enable_windows_vt(), (True, False))


def mk_row(wid, uid="1001", payout="300"):
    return Row(wid=wid, uid=uid, payout=Decimal(payout))


def mk_res(site="s1", wids=("w1",), finished=True, errors=()):
    r = m.SiteResult(site)
    for w in wids:
        r.left.append((mk_row(w, uid="U" + w), Decision(LEAVE, "R0", "原因甲")))
    r.finished = finished
    r.errors = list(errors)
    return r


class SasiWiring(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.clk = Clock()
        self.tr = LO.LeftTracker(os.path.join(self.d, "left_seen.json"), 10, now_fn=self.clk, tz=LO.timezone.utc)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_clean_rules(self):
        ok = mk_res()
        self.assertTrue(m.site_review_clean(ok, False, False, None))
        self.assertFalse(m.site_review_clean(mk_res(finished=False), False, False, None))
        self.assertFalse(m.site_review_clean(mk_res(errors=["跳过这个站：x"]), False, False, None))
        self.assertFalse(m.site_review_clean(ok, True, False, None))
        self.assertFalse(m.site_review_clean(ok, False, True, None))
        self.assertFalse(m.site_review_clean(ok, False, False, "停下"))

    def test_round_flow_summary_tags_and_block(self):
        r1 = mk_res(wids=("w1", "w2"))
        r1.left_info = m.track_left(self.tr, "s1", r1, False, False, None)
        self.assertNotIn("超时", m.summary_text(r1, False))
        self.clk.adv(11)
        r2 = mk_res(wids=("w1",))
        r2.left_info = m.track_left(self.tr, "s1", r2, False, False, None)
        txt = m.summary_text(r2, False)
        self.assertIn("UID Uw1", txt)
        self.assertIn("[超时 11 分钟]", txt)
        self.assertEqual(txt.count("[超时"), 1)
        blk = m.overdue_text([r2], 10)
        self.assertIn("🔴 超时未处理（≥10分钟，共 1 单）：", blk)
        self.assertIn("订单 w1", blk)
        self.assertIn("UID Uw1", blk)
        self.assertNotIn("Uw2", blk)           # w2 已经没了（站点干净审完 → 清掉）

    def test_skipped_site_does_not_reset(self):
        r1 = mk_res(wids=("w1",))
        m.track_left(self.tr, "s1", r1, False, False, None)
        self.clk.adv(30)
        skipped = m.SiteResult("s1", errors=["跳过这个站：登录失败"])
        self.assertEqual(m.track_left(self.tr, "s1", skipped, False, False, None), {})
        r3 = mk_res(wids=("w1",))
        info = m.track_left(self.tr, "s1", r3, False, False, None)["w1"]
        self.assertTrue(info.overdue)
        self.assertAlmostEqual(info.waited_min, 30)

    def test_deadline_site_keeps_timer(self):
        r1 = mk_res()
        m.track_left(self.tr, "s1", r1, False, False, None)
        self.clk.adv(15)
        partial = mk_res(wids=(), finished=False)
        m.track_left(self.tr, "s1", partial, True, True, None)
        self.assertIn("s1|w1", load_json(self.tr.path))

    def test_disabled_no_tags_no_block_no_file(self):
        tr = LO.LeftTracker(os.path.join(self.d, "x.json"), 0, now_fn=self.clk)
        r = mk_res()
        r.left_info = m.track_left(tr, "s1", r, False, False, None)
        self.clk.adv(60)
        r.left_info = m.track_left(tr, "s1", r, False, False, None)
        self.assertNotIn("超时", m.summary_text(r, False))
        self.assertEqual(m.overdue_text([r], 0), "")
        self.assertFalse(os.path.exists(os.path.join(self.d, "x.json")))

    def test_summary_text_unchanged_without_info(self):
        r = mk_res()
        self.assertEqual(m.summary_text(r, False).count("超时"), 0)
        self.assertIn("留给你 1 单", m.summary_text(r, False))

    def test_track_left_never_raises(self):
        class Boom:
            def observe_site(self, *a, **k):
                raise RuntimeError("boom")
        self.assertEqual(m.track_left(Boom(), "s1", mk_res(), False, False, None), {})

    def test_logger_file_has_no_ansi_but_console_is_red(self):
        import io
        import contextlib
        cfg = dict(m.DEFAULT_CONFIG)
        cfg["log_dir"] = self.d
        L = m.Logger(cfg)
        L.log("【超时 12 分钟】[s1] UID 1\n    UID 2  [超时 11 分钟]")
        L.log("普通一行")
        txt = read_text(L.path())
        self.assertFalse(ANSI.search(txt))
        self.assertIn("【超时 12 分钟】", txt)
        # 控制台是 tty 的情形
        old = LO._COLOR_STATE["on"]
        LO._COLOR_STATE["on"] = True
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                L.log("【超时 12 分钟】[s1] UID 1")
                L.log("普通一行")
        finally:
            LO._COLOR_STATE["on"] = old
        out = buf.getvalue()
        self.assertIn("\x1b[1;41;97m", out)
        self.assertEqual(out.count("\x1b[1;41;97m"), 1)
        txt2 = read_text(L.path())
        self.assertFalse(ANSI.search(txt2))

    def test_logger_plain_when_not_console(self):
        import io
        import contextlib
        cfg = dict(m.DEFAULT_CONFIG)
        cfg["log_dir"] = self.d
        L = m.Logger(cfg)
        old = LO._COLOR_STATE["on"]
        LO._COLOR_STATE["on"] = False
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                L.log("【超时 12 分钟】[s1] UID 1")
        finally:
            LO._COLOR_STATE["on"] = old
        self.assertNotIn("\x1b", buf.getvalue())

    def test_logger_strips_ansi_from_file_even_if_message_has_it(self):
        cfg = dict(m.DEFAULT_CONFIG)
        cfg["log_dir"] = self.d
        L = m.Logger(cfg)
        L.log("\x1b[31m红\x1b[0m", echo=False)
        self.assertNotIn("\x1b", read_text(L.path()))

    def test_no_new_clicks_in_script(self):
        """红线：新功能不新增任何点击；脚本里点按钮的地方不能多于改之前。"""
        src = read_text(os.path.join(HERE, "s7p_review.py"))
        i = src.index("def track_left")
        j = src.index("def decision_line")
        seg = src[i:j]
        for bad in (".click(", "goto(", "evaluate(", "sleep(", "urlopen"):
            self.assertNotIn(bad, seg)

    def test_run_wires_tracker_and_block(self):
        src = read_text(os.path.join(HERE, "s7p_review.py"))
        for needle in ("LO.LeftTracker(", "track_left(tracker", "overdue_text(all_res, overdue_min)", "tracker.prune_unknown_sites"):
            self.assertIn(needle, src)
        # 先记录、后汇总：track_left 必须在这个站的 summary_text 之前
        self.assertLess(src.index("track_left(tracker"), src.index('L.log("\\n" + summary_text(res, dry_run))'))
        # 区块在本圈合计之后
        self.assertLess(src.index('L.log("\\n" + round_total_text(all_res, dry_run))'), src.index("overdue_text(all_res, overdue_min)"))

    def test_version(self):
        self.assertEqual(read_text(os.path.join(HERE, "version.txt")).strip(), "20261212c")


if __name__ == "__main__":
    unittest.main()
