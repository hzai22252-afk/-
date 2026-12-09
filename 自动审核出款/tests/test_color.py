# -*- coding: utf-8 -*-
"""控制台颜色：只改显示，文字内容逐字不变；不是控制台（日志文件）时一个颜色代码都不加。"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A

SAMPLE = "\n".join([
    "===== 第5圈开始 03:00:06（埃里温时间）=====",
    "-- no7 ...",
    "  [no7] 批量通过 已确认 1 笔（记 1）",
    "  [bb7] 批量拒绝 已确认 2 笔（记 2）",
    "  [9n] 批量通过 没提交：计划的单在勾选时已经不在列表里",
    "[no7] 读到 3 单",
    "  6341…89497     提现   20.00  新用户  → 通过  新用户，今日下注 >= 2.5 x 今日充值",
    "  1152…82948     提现   27.00  新用户  → 驳回  新用户低下注",
    "  1498…45847     提现   30.00  新用户  → 留  今日充值 110.00，留给用户",
    "  [重试] 9n 卡住，刷新后重试一次",
    "  跳过：没有看到提现订单表格",
    "  [卡住诊断] 已记录 x.png/.json",
    "",
    "第5圈审完了（埃里温时间 03:00–03:01）：",
    "- no7：通过 1，驳回 0，留了 0",
    "合计通过 1，驳回 0，留了 0。9n：批量通过（计划 2 笔）没有提交。",
    "",
    "第6圈已经开始了。",
    "日志： /tmp/x.md",
    "留给你：",
    "- bb7 1498…45847 提现 30.00，留给用户",
])


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def color_of(line):
    for name, code in A._ANSI.items():
        if line.startswith(code):
            return name
    return None


class TestColor(unittest.TestCase):
    def setUp(self):
        A._COLOR_STATE["on"] = None

    def tearDown(self):
        A._COLOR_STATE["on"] = None

    def test_colors_when_enabled(self):
        out = A.colorize(SAMPLE, True).split("\n")
        exp = ["bold_white", "cyan", "bright_green", "bright_red", "magenta", None,
               "green", "red", "yellow", "magenta", "magenta", "magenta", None,
               "bold_white", "bold_white", "bold_white", None, "bold_white", None, None, None]
        self.assertEqual([color_of(l) for l in out], exp)

    def test_text_unchanged_after_stripping_codes(self):
        self.assertEqual(A._RE_ANSI.sub("", A.colorize(SAMPLE, True)), SAMPLE)

    def test_disabled_returns_plain(self):
        self.assertEqual(A.colorize(SAMPLE, False), SAMPLE)
        self.assertEqual(A.colorize(SAMPLE), SAMPLE)          # 测试进程 stdout 不是控制台

    def test_print_plain_when_redirected(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            A.print(SAMPLE)
        self.assertEqual(buf.getvalue(), SAMPLE + "\n")

    def test_print_colored_on_tty(self):
        tty = FakeTTY()
        with mock.patch.object(sys, "stdout", tty), mock.patch.object(A, "_enable_windows_vt", return_value=True):
            A.print("-- no7 ...", flush=True)
            A.print("日志：", "x")
        got = tty.getvalue()
        self.assertEqual(got, A._ANSI["cyan"] + "-- no7 ..." + A._ANSI_RESET + "\n日志： x\n")

    def test_windows_vt_failure_means_no_color(self):
        tty = FakeTTY()
        with mock.patch.object(sys, "stdout", tty), mock.patch.object(os, "name", "nt"), \
                mock.patch.object(A, "_enable_windows_vt", return_value=False):
            self.assertFalse(A.color_enabled())
            A.print("-- no7 ...")
        self.assertEqual(tty.getvalue(), "-- no7 ...\n")

    def test_windows_vt_exception_means_no_color(self):
        with mock.patch.object(os, "name", "nt"):
            self.assertFalse(A._enable_windows_vt())   # Linux 上没有 ctypes.windll → 异常 → False


if __name__ == "__main__":
    unittest.main()
