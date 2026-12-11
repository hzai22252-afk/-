# -*- coding: utf-8 -*-
"""20261211d：留单首次发现时间记录 + 超时未处理红标提醒（APEX 自动审核出款）。
全部用假数据 + 假时钟，不连任何网站、没有任何账号密码。"""
import contextlib
import io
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
import apex_review as A  # noqa: E402
import left_overdue as LO  # noqa: E402
from rules import LEAVE, PASS, REJECT, Decision, Row  # noqa: E402

ANSI = re.compile(r"\x1b\[")


def read_text(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def load_json(p):
    return json.loads(read_text(p))


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def adv(self, minutes):
        self.t += minutes * 60


def row(uid="1111222233334444", order_no="O1", amount="300"):
    return Row(uid=uid, order_no=order_no, amount=Decimal(amount))


def result(site="ck7-1234ab", leaves=(), others=0, skipped=None, notes=()):
    r = A.SiteResult(site, skipped=skipped, notes=list(notes))
    for rw in leaves:
        r.table.append((rw, Decision(LEAVE, "X", "留给用户")))
    for i in range(others):
        r.table.append((row(uid=f"9{i}", order_no=f"P{i}"), Decision(PASS, "OK", "通过")))
    r.left = len(leaves)
    return r


class KeyAndClean(unittest.TestCase):
    def test_key_prefers_order_no(self):
        self.assertEqual(A.left_order_key(row(order_no="O9")), "O9")

    def test_key_without_order_no_uses_uid_and_amount(self):
        self.assertEqual(A.left_order_key(row(uid="77", order_no="", amount="30.50")), "77|30.50")

    def test_clean_rules(self):
        self.assertTrue(A.site_review_clean(result()))
        self.assertFalse(A.site_review_clean(result(skipped="没有看到提现订单表格")))
        self.assertFalse(A.site_review_clean(result(), is_fatal_site=True))
        for note in ("卡住后重试仍失败，这一站剩下的这圈没审完：x。", "确认后弹窗没关，已跳过，下一圈再审。",
                     "这圈没审完：页面操作出错", "出错后整个脚本停下：boom。"):
            self.assertFalse(A.site_review_clean(result(notes=[note])), note)
        self.assertTrue(A.site_review_clean(result(notes=["超过一页（共读到 120 条），--submit 只处理第 1 页的 100 条，其余留到下一圈。"])))

    def test_left_items_only_leave(self):
        r = result(leaves=[row()], others=2)
        its = A.left_items(r)
        self.assertEqual(len(its), 1)
        self.assertEqual(its[0]["key"], "O1")
        self.assertEqual(its[0]["amount"], "300")
        r2 = result(others=1)
        r2.table.append((row(order_no="R1"), Decision(REJECT, "Y", "驳回")))
        self.assertEqual(A.left_items(r2), [])


class Flow(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.clk = Clock()
        self.path = os.path.join(self.d, "left_seen.json")
        self.tr = LO.LeftTracker(self.path, 10, now_fn=self.clk, tz=LO.timezone.utc)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_overdue_after_threshold_in_left_list_and_block(self):
        r = result(leaves=[row(order_no="O1"), row(uid="2222", order_no="O2", amount="800")])
        r.left_info = A.track_left(self.tr, r)
        self.assertNotIn("超时", A.format_left_list([r]))
        self.assertEqual(A.format_overdue_block([r], 10), "")
        self.clk.adv(12)
        r2 = result(leaves=[row(order_no="O1")])
        r2.left_info = A.track_left(self.tr, r2)
        lst = A.format_left_list([r2])
        self.assertIn("[超时 12 分钟]", lst)
        blk = A.format_overdue_block([r2], 10)
        self.assertIn("🔴 超时未处理（≥10分钟，共 1 单）：", blk)
        self.assertIn("【超时 12 分钟】", blk)
        self.assertIn("1111222233334444", blk)      # 完整 UID（方便去后台搜）
        self.assertIn("订单 O1", blk)
        self.assertIn("金额 300", blk)
        self.assertIn("留给用户", blk)
        self.assertIn("[ck7]", blk)                 # 显示短站名
        self.assertRegex(blk, r"首次发现 \d\d:\d\d")
        self.assertNotIn("O2", blk)                 # 已消失的单被清掉
        self.assertFalse(ANSI.search(blk) or ANSI.search(lst))

    def test_skipped_site_keeps_timer(self):
        r = result(leaves=[row()])
        A.track_left(self.tr, r)
        self.clk.adv(30)
        sk = result(skipped="没有看到提现订单表格")
        self.assertEqual(A.track_left(self.tr, sk), {})
        self.assertIn("ck7-1234ab|O1", load_json(self.path))
        r3 = result(leaves=[row()])
        self.assertTrue(A.track_left(self.tr, r3)["O1"].overdue)

    def test_fatal_site_keeps_timer(self):
        A.track_left(self.tr, result(leaves=[row()]))
        self.clk.adv(30)
        A.track_left(self.tr, result(), is_fatal_site=True)
        self.assertIn("ck7-1234ab|O1", load_json(self.path))

    def test_incomplete_notes_keep_timer(self):
        A.track_left(self.tr, result(leaves=[row()]))
        self.clk.adv(30)
        A.track_left(self.tr, result(notes=["确认后弹窗没关，已跳过，下一圈再审。"]))
        self.assertIn("ck7-1234ab|O1", load_json(self.path))

    def test_vanish_clean_site_clears(self):
        A.track_left(self.tr, result(leaves=[row()]))
        self.clk.adv(3)
        A.track_left(self.tr, result())
        self.assertEqual(load_json(self.path), {})

    def test_no_order_no_stable_key_across_rounds(self):
        rw = row(uid="77", order_no="", amount="410")
        A.track_left(self.tr, result(leaves=[rw]))
        self.clk.adv(11)
        info = A.track_left(self.tr, result(leaves=[row(uid="77", order_no="", amount="410")]))
        self.assertTrue(info["77|410"].overdue)

    def test_two_sites_same_order_no_independent(self):
        A.track_left(self.tr, result(site="ck7-1", leaves=[row(order_no="5")]))
        self.clk.adv(11)
        a = A.track_left(self.tr, result(site="ck7-1", leaves=[row(order_no="5")]))["5"]
        b = A.track_left(self.tr, result(site="no7-2", leaves=[row(order_no="5")]))["5"]
        self.assertTrue(a.overdue)
        self.assertFalse(b.overdue)

    def test_persist_across_restart(self):
        A.track_left(self.tr, result(leaves=[row()]))
        self.clk.adv(15)
        tr2 = LO.LeftTracker(self.path, 10, now_fn=self.clk)
        self.assertTrue(A.track_left(tr2, result(leaves=[row()]))["O1"].overdue)

    def test_off_is_inert(self):
        tr = LO.LeftTracker(os.path.join(self.d, "off.json"), LO.overdue_minutes({"left_overdue_minutes": 0}), now_fn=self.clk)
        r = result(leaves=[row()])
        r.left_info = A.track_left(tr, r)
        self.clk.adv(100)
        r.left_info = A.track_left(tr, r)
        self.assertEqual(r.left_info, {})
        self.assertNotIn("超时", A.format_left_list([r]))
        self.assertEqual(A.format_overdue_block([r], 0), "")
        self.assertFalse(os.path.exists(os.path.join(self.d, "off.json")))

    def test_track_never_raises(self):
        class Boom:
            def observe_site(self, *a, **k):
                raise RuntimeError("boom")
        self.assertEqual(A.track_left(Boom(), result(leaves=[row()])), {})

    def test_left_list_unchanged_without_info(self):
        r = result(leaves=[row()])
        self.assertEqual(A.format_left_list([r]), "留给你：\n- ck7 1111…34444 提现 300，留给用户".replace("1111…34444", A.fmt_uid("1111222233334444")))

    def test_report_format_unchanged(self):
        r = result(leaves=[row()])
        import datetime as dt
        t = dt.datetime(2026, 12, 11, 12, 0)
        self.assertNotIn("超时", A.format_report(1, t, t, [r]))


class Color(unittest.TestCase):
    def test_overdue_line_red_background(self):
        txt = "普通\n【超时 12 分钟】[ck7] UID 1\n- ck7 1111…4444 提现 300，留给用户  [超时 12 分钟]\n🔴 超时未处理（≥10分钟，共 2 单）："
        red = A.colorize(txt, True)
        lines = red.split("\n")
        self.assertNotIn("\x1b[1;41;97m", lines[0])
        for ln in lines[1:]:
            self.assertTrue(ln.startswith("\x1b[1;41;97m") and ln.endswith("\x1b[0m"), ln)
        self.assertEqual(LO.strip_ansi(red), txt)

    def test_not_console_is_plain(self):
        txt = "【超时 12 分钟】[ck7] UID 1"
        self.assertEqual(A.colorize(txt, False), txt)
        buf = io.StringIO()
        A._COLOR_STATE["on"] = None
        with contextlib.redirect_stdout(buf):
            A.print(txt)
        A._COLOR_STATE["on"] = None
        self.assertEqual(buf.getvalue(), txt + "\n")

    def test_print_survives_gbk_console(self):
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="gbk", errors="strict")
        A._COLOR_STATE["on"] = None
        with contextlib.redirect_stdout(out):
            A.print("🔴 超时未处理（≥10分钟，共 1 单）：")
        out.flush()
        self.assertIn("超时未处理".encode("gbk"), raw.getvalue())
        A._COLOR_STATE["on"] = None

    def test_log_md_and_report_txt_have_no_ansi(self):
        d = tempfile.mkdtemp()
        try:
            clk = Clock()
            tr = LO.LeftTracker(os.path.join(d, "s.json"), 10, now_fn=clk, tz=LO.timezone.utc)
            r = result(leaves=[row()])
            A.track_left(tr, r)
            clk.adv(20)
            r.left_info = A.track_left(tr, r)
            blk = A.format_overdue_block([r], 10)
            left = A.format_left_list([r]).rstrip() + "\n\n" + blk
            p = A.append_report_txt(os.path.join(d, "rep.txt"), "第1圈审完了", left, 1)
            txt = read_text(p)
            self.assertIn("🔴 超时未处理", txt)
            self.assertFalse(ANSI.search(txt))
            cfg = {"log_dir": d}
            md = A.write_log(cfg, "2026-12-11", 1, [r], "报告\n\n" + blk, True)
            self.assertFalse(ANSI.search(read_text(md)))
            self.assertIn("🔴 超时未处理", read_text(md))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Wiring(unittest.TestCase):
    def src(self):
        return read_text(os.path.join(HERE, "apex_review.py"))

    def test_tracker_created_before_loop_and_block_printed(self):
        s = self.src()
        for needle in ("LO.LeftTracker(", ".left_info = track_left(tracker", "format_overdue_block(results, overdue_min)", "tracker.prune_unknown_sites"):
            self.assertIn(needle, s)
        self.assertLess(s.index("LO.LeftTracker("), s.index(".left_info = track_left(tracker"))
        self.assertLess(s.index("format_overdue_block(results, overdue_min)"), s.index("append_report_txt(txt_path, report, left_list"))

    def test_no_new_clicks(self):
        """红线：新增代码里没有点击/导航/等待/网络。"""
        s = self.src()
        i = s.index("INCOMPLETE_NOTE_WORDS")
        j = s.index("def format_left_list")
        seg = s[i:j]
        for bad in (".click(", "goto(", "evaluate(", "sleep(", "urlopen", "wait_for", "page."):
            self.assertNotIn(bad, seg)
        lo = read_text(os.path.join(HERE, "left_overdue.py"))
        for bad in (".click(", "goto(", "sleep(", "urlopen", "socket", "playwright"):
            self.assertNotIn(bad, lo)

    def test_forbidden_buttons_still_forbidden(self):
        s = self.src()
        self.assertIn('FORBIDDEN_BUTTON_WORDS = ("没收", "禁用", "封号", "解封")', s)

    def test_example_config_default(self):
        cfg = json.loads(read_text(os.path.join(HERE, "config.example.json")))
        self.assertEqual(cfg["left_overdue_minutes"], 10)
        self.assertEqual(LO.overdue_minutes(cfg), 10.0)

    def test_version(self):
        p = os.path.join(HERE, "version.txt")
        if os.path.exists(p):
            self.assertGreaterEqual(read_text(p).strip(), "20261211d")      # 20261211d 起带这个功能；之后的版本（如 20261212a）也要有


if __name__ == "__main__":
    unittest.main()
