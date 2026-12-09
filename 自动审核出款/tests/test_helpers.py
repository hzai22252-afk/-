# -*- coding: utf-8 -*-
import os
import sys
import unittest
from datetime import datetime
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A
from rules import Row, PASS


CFG = A.load_config(None)
CFG["base_domain"] = "example.invalid"   # 仓库里不放真实后台域名，测试用假域名
COLS = CFG["columns"]
HEAD = ["", "UID", "平台订单号", "状态", "账号状态", "用户类型", "提现金额", "提现后余额", "今日充值", "今日充值次数",
        "今日下注金额", "总充值", "总提现", "同IP数", "同设备数", "同CPF数", "操作"]


def cells(**kw):
    d = {"UID": "1234567890123", "平台订单号": "P1", "状态": "待审核", "账号状态": "正常", "用户类型": "新用户",
         "提现金额": "50.00", "提现后余额": "0.10", "今日充值": "20.00", "今日充值次数": "1", "今日下注金额": "60.00",
         "总充值": "1,000.00", "总提现": "0.00", "同IP数": "1", "同设备数": "2", "同CPF数": "3", "": "", "操作": "查看"}
    d.update(kw)
    return [d[h] for h in HEAD]


class TestParse(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(A.parse_number("1,234.50"), D("1234.50"))
        self.assertEqual(A.parse_number(" 7 "), D(7))
        self.assertEqual(A.parse_number("R$ 12.5"), D("12.5"))
        for bad in ("-", "--", "", None, "abc"):
            self.assertIsNone(A.parse_number(bad))
        self.assertEqual(A.parse_number("0"), D(0))   # 0 是 0，不是读不到

    def test_uid(self):
        self.assertEqual(A.parse_uid(" 1234 5678 9012 "), "123456789012")

    def test_parse_rows_by_header_name(self):
        rows = A.parse_rows(HEAD, [cells()], COLS)
        r = rows[0]
        self.assertEqual((r.ip, r.device, r.cpf), (D(1), D(2), D(3)))
        self.assertEqual(r.amount, D(50))
        self.assertEqual(r.total_withdraw, D(0))      # 没有把 提现金额 和 总提现 混
        self.assertEqual(r.total_deposit, D(1000))
        self.assertEqual(r.deposit_count, D(1))
        self.assertEqual(r.deposit_today, D(20))      # 没有把 今日充值 和 今日充值次数 混
        self.assertEqual(r.uid, "1234567890123")

    def test_columns_in_other_order(self):
        head2 = list(reversed(HEAD))
        row = list(reversed(cells(**{"同IP数": "7", "同设备数": "1"})))
        r = A.parse_rows(head2, [row], COLS)[0]
        self.assertEqual((r.ip, r.device), (D(7), D(1)))

    def test_dash_assoc_is_none(self):
        r = A.parse_rows(HEAD, [cells(**{"同IP数": "-"})], COLS)[0]
        self.assertIsNone(r.ip)

    def test_missing_header_errors(self):
        head = [h for h in HEAD if h != "同设备数"]
        row = [c for h, c in zip(HEAD, cells()) if h != "同设备数"]
        with self.assertRaises(A.HeaderError):
            A.parse_rows(head, [row], COLS)

    def test_duplicate_header_errors(self):
        head = HEAD + ["同IP数"]
        with self.assertRaises(A.HeaderError):
            A.parse_rows(head, [cells() + ["1"]], COLS)

    def test_header_whitespace_ignored(self):
        head = [h.replace("同IP数", " 同 IP 数 ") for h in HEAD]
        self.assertEqual(A.parse_rows(head, [cells()], COLS)[0].ip, D(1))

    def test_short_rows_skipped(self):
        self.assertEqual(A.parse_rows(HEAD, [["合计"]], COLS), [])

    def test_end_to_end_judge(self):
        from rules import judge_site
        rows = A.parse_rows(HEAD, [cells(**{"同CPF数": "1", "同设备数": "1"})], COLS)
        self.assertEqual(judge_site(rows)[0].verdict, PASS)


class TestSites(unittest.TestCase):
    def test_default_sites(self):
        self.assertEqual(CFG["sites"], ['ck7-000000', 'no7-000000', 'o77-000000', 'ku8-000000', 'po7-000000', 'bb7-000000', 'kk4-000000', 'sq7-000000', '9n-000000', 'td7-000000', 'f12-000000', '7x-000000', '88k-000000', 'gd7-000000', '777max-000000', '2257-000000', 'og7-000000', 'bj7-000000', 'n7-000000', 'm7-000000', '7r-000000', 'zx7-000000', 'x8-000000', 'qx7-000000', '767-000000', 'fx7-000000', 'u9-000000', 'r9-000000', 'fg7-000000', '87b-000000', 'bm9-000000', 'bxq-000000', 'mx9-000000', 'betano7-000000', 'l7-000000', 'lm7-000000', 't7c-000000', 'x7x-000000', 'bcz-000000'])
        self.assertEqual(A.site_url(CFG, "ck7-000000"), "https://ck7-000000.example.invalid/?#/layout/payment/paymentWithdraw")
        A.validate_site("m7-000000")  # 用户已加入，不再按 M7 前缀拒绝
        self.assertFalse(any(A.closed_site_code(s) in A.CLOSED_SITES for s in CFG["sites"]))  # 已关闭的平台（boss7）已跳过

    def test_forbidden(self):
        A.validate_site("ck7-000000")  # 用户已同意加入
        for bad in ("tadagana-a6jimu", "tadagana-a6jimu.saas-mx.com", "x8.evil.com/x", "A B"):
            with self.assertRaises(ValueError, msg=bad):
                A.validate_site(bad)

    def test_url(self):
        self.assertEqual(A.site_url(CFG, "gd7-000000"), "https://gd7-000000.example.invalid/?#/layout/payment/paymentWithdraw")

    def test_host_matches(self):
        self.assertTrue(A.host_matches("https://gd7-000000.example.invalid/?#/x", CFG, "gd7-000000"))
        self.assertFalse(A.host_matches("https://o77-000000.example.invalid/?#/x", CFG, "gd7-000000"))
        self.assertFalse(A.host_matches("https://gd7-000000.example.invalid.evil.com/", CFG, "gd7-000000"))

    def test_config_rejects_bad_site(self):
        import json, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump({"sites": ["gd7-000000", "tadagana-a6jimu"]}, f)
        try:
            with self.assertRaises(ValueError):
                A.load_config(f.name)
        finally:
            os.unlink(f.name)

    def test_config_rejects_non_checkbox(self):
        import json, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump({"selectors": {"row_checkbox": "td:nth-child(14)"}}, f)
        try:
            with self.assertRaises(ValueError):
                A.load_config(f.name)
        finally:
            os.unlink(f.name)


class TestRound(unittest.TestCase):
    def test_reset_daily(self):
        self.assertEqual(A.next_round_number({}, "2026-12-03"), 1)
        self.assertEqual(A.next_round_number({"date": "2026-12-03", "round": 68}, "2026-12-03"), 69)
        self.assertEqual(A.next_round_number({"date": "2026-12-02", "round": 90}, "2026-12-03"), 1)


class TestReport(unittest.TestCase):
    def test_format(self):
        rs = [
            A.SiteResult("gd7-000000"),
            A.SiteResult("o77-000000", approved=3, rejected=1, left=2, over350=1),
            A.SiteResult("fg7-000000", approved=1, rejected=0, left=0),
            A.SiteResult("fx7-000000"),
            A.SiteResult("bj7-000000", skipped="打不开 https://bj7-000000.example.invalid/"),
        ]
        out = A.format_report(69, datetime(2026, 12, 3, 4, 14), datetime(2026, 12, 3, 4, 22), rs, next_started=True)
        lines = out.split("\n")
        self.assertEqual(lines[0], "第69圈审完了（埃里温时间 04:14–04:22）：")
        self.assertEqual(lines[1], "- o77：通过 3，驳回 1，留了 2（其中 1 单超过 350）")
        self.assertEqual(lines[2], "- fg7：通过 1，驳回 0，留了 0")
        self.assertEqual(lines[3], "- gd7、fx7：都是 0")
        self.assertTrue(lines[4].startswith("合计通过 4，驳回 1，留了 2（其中 1 单超过 350）。"))
        self.assertIn("bj7 这圈跳过", lines[4])
        self.assertFalse(lines[4].endswith(" ck7 继续跳过。"))
        self.assertEqual(lines[5], "")
        self.assertEqual(lines[6], "第70圈已经开始了。")

    def test_no_anomaly_text(self):
        out = A.format_report(1, datetime(2026, 12, 3, 0, 1), datetime(2026, 12, 3, 0, 5), [A.SiteResult("gd7-000000", approved=1)])
        self.assertIn("合计通过 1，驳回 0，留了 0。这圈没有异常。", out)
        self.assertNotIn("ck7 继续跳过", out)
        self.assertNotIn("（其中", out)
        self.assertNotIn("已经开始了", out)  # 默认不写下一圈已开始

    def test_left_list_and_desktop_txt(self):
        import tempfile
        from decimal import Decimal as D
        from rules import Row, Decision, LEAVE, PASS
        leave350 = Decision(LEAVE, "LEAVE_AMOUNT_350", "提现 400.00 >= 350，留给用户")
        leave60 = Decision(LEAVE, "LEAVE_BALANCE_60", "提现后余额 72.74 > 60，留给用户")
        passed = Decision(PASS, "NEW_HIGH_BET", "新用户高下注")
        r1 = A.SiteResult("bj7-000000", left=1, over350=1, table=[
            (Row(uid="12107654500", order_no="o1", amount=D(400), user_type="新用户"), leave350),
        ])
        r2 = A.SiteResult("o77-000000", left=1, table=[
            (Row(uid="11522845400", order_no="o2", amount=D(20), user_type="老用户"), leave60),
        ])
        r3 = A.SiteResult("fx7-000000", approved=1, table=[
            (Row(uid="16715076200", order_no="o3", amount=D(40), user_type="新用户"), passed),
        ])
        text = A.format_left_list([r1, r2, r3])
        self.assertIn("≥350：", text)
        self.assertIn("bj7 1210…54500 提现 400", text)
        self.assertIn("其余：", text)
        self.assertIn("o77 1152…45400 提现 20", text)
        self.assertNotIn("1671", text)
        self.assertEqual(A.format_left_list([r3]), "留给你：无")
        d = tempfile.mkdtemp()
        path = os.path.join(d, "APEX审核报告.txt")
        report = A.format_report(6, datetime(2026, 12, 3, 6, 1), datetime(2026, 12, 3, 6, 3), [r1, r2], next_started=False)
        A.append_report_txt(path, report, text, 6)
        raw = open(path, "rb").read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), raw[:8])
        body = open(path, encoding="utf-8-sig").read()
        self.assertIn("亚美尼亚时间 06:01–06:03", body)
        self.assertNotIn("已经开始了", body)
        self.assertIn("留给你：", body)
        self.assertTrue(body.rstrip().endswith("-" * 40) or "-" * 40 in body)
        A.append_report_txt(path, report, "留给你：无", 7)
        body2 = open(path, encoding="utf-8-sig").read()
        self.assertEqual(body2.count("第6圈审完了"), 2)


    def test_empty_table_reread_wait(self):
        self.assertEqual(CFG["reread_wait_s"], 0)
        self.assertEqual(A.Reviewer.empty_table_reread_wait(0), 0.0)
        self.assertEqual(A.Reviewer.empty_table_reread_wait("0"), 0.0)
        self.assertEqual(A.Reviewer.empty_table_reread_wait(None), 0.0)
        self.assertEqual(A.Reviewer.empty_table_reread_wait(8), 8.0)
        self.assertEqual(A.Reviewer.empty_table_reread_wait("8"), 8.0)


class TestGuards(unittest.TestCase):
    def test_vis_selector(self):
        rv = A.Reviewer(CFG, None, True)
        self.assertEqual(rv.vis(".a, .b"), ".a:visible, .b:visible")

    def test_forbidden_button(self):
        rv = A.Reviewer(CFG, None, True)
        for t in ("批量没收", "批量禁用", "封号"):
            with self.assertRaises(A.FatalStop):
                rv.click_button(object(), "", t)

    def test_fatal_words(self):
        class P:
            pass
        rv = A.Reviewer(CFG, None, True)
        rv.visible_texts = lambda page, sel: ["身份认证失败，请重新登录"]
        with self.assertRaises(A.FatalStop):
            rv.check_fatal(P())
        rv.visible_texts = lambda page, sel: ["操作成功"]
        rv.check_fatal(P())      # 正常提示不停
        rv.problems.append("页面脚本错误: x")
        with self.assertRaises(A.FatalStop):
            rv.check_fatal(P())

    def test_unknown_dialog_stops(self):
        rv = A.Reviewer(CFG, None, True)
        rv.visible_texts = lambda page, sel: []
        rv.assert_no_dialog(object())
        rv.visible_texts = lambda page, sel: ["确定要批量没收吗？"] if "dialog" in sel else []
        with self.assertRaises(A.FatalStop):
            rv.assert_no_dialog(object())


if __name__ == "__main__":
    unittest.main()
