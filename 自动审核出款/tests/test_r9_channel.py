# -*- coding: utf-8 -*-
"""2026-12-04 r9 渠道 14993 规则（第 1 阶段：只留不动）+ 渠道列读取 + 只读诊断。"""
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A
import rules
from rules import LEAVE, PASS, REJECT, Row, judge_row, judge_site

R9 = "r9-000000"


def R(**kw):
    base = dict(uid="1111111111", order_no="o1", acct_status="正常", user_type="新用户",
                amount=D(50), balance_after=D(0), deposit_today=D(20), deposit_count=D(1),
                bet_today=D(60), total_deposit=D(100), total_withdraw=D(0),
                ip=D(1), device=D(1), cpf=D(1), status="待审核", channel="7")
    base.update({k: (D(str(v)) if isinstance(v, (int, float)) else v) for k, v in kw.items()})
    return Row(**base)


class TestR9Rule(unittest.TestCase):
    def test_enabled_gives_ban_reject_regardless_of_amount(self):
        for extra in (dict(), dict(amount=500), dict(amount=350), dict(balance_after=99),
                      dict(acct_status="禁用"), dict(deposit_today=70, deposit_count=2), dict(ip=20)):
            d = judge_row(R(channel="14993", **extra), site=R9, ban_reject_enabled=True)
            self.assertEqual((d.verdict, d.code, d.action), (REJECT, "R9_CH_14993_BAN_REJECT", "ban_reject"), extra)
            self.assertEqual(d.multiplier, D("2.00"))

    def test_disabled_by_default_leaves_with_reason(self):
        for extra in (dict(), dict(amount=500), dict(acct_status="禁用")):
            d = judge_row(R(channel="14993", **extra), site=R9)
            self.assertEqual((d.verdict, d.code, d.action), (LEAVE, "R9_CH_14993_PENDING_BAN", ""), extra)
            self.assertEqual(d.reason, "r9 渠道 14993 待禁用（脚本还没校准）")
            self.assertIsNone(d.multiplier)

    def test_influencer_goes_first(self):
        d = judge_row(R(channel="14993", user_type="网红"), site=R9, ban_reject_enabled=True)
        self.assertEqual(d.code, "LEAVE_INFLUENCER")

    def test_other_channels_and_other_sites_unaffected(self):
        self.assertEqual(judge_row(R(channel="7"), site=R9).verdict, PASS)
        self.assertEqual(judge_row(R(channel=""), site=R9).verdict, PASS)           # 列在，格子空：照常审
        self.assertEqual(judge_row(R(channel="149931"), site=R9).verdict, PASS)     # 不是独立的 14993
        self.assertEqual(judge_row(R(channel="214993"), site=R9).verdict, PASS)
        full = {"r9_channel_rule": {"mode": "full", "site": R9}}   # 和发出去的 config.json 一样：只认这一个完整站名
        for site in ("", "m7-000000", "r9-other", "x8-000000"):
            d = judge_row(R(channel="14993"), site=site, ban_reject_enabled=True, r9_cfg=full)
            self.assertEqual(d.verdict, PASS, site)
        # config 里没写 r9_channel_rule 时按站点代码 r9 认：r9-other 也算 r9（配置里的站只有一个 r9 开头的站）
        d = judge_row(R(channel="14993"), site="r9-other", ban_reject_enabled=True)
        self.assertEqual(d.code, "R9_CH_14993_BAN_REJECT")
        self.assertEqual(judge_row(R(channel="14993", acct_status="禁用"), site="m7-000000").code, "DISABLED")

    def test_channel_matching_forms(self):
        for ch in ("14993", " 14993 ", "14993-PIX", "PIX(14993)", "渠道14993"):
            self.assertEqual(judge_row(R(channel=ch), site=R9).code, "R9_CH_14993_PENDING_BAN", ch)

    def test_r9_without_channel_column_leaves(self):
        d = judge_row(R(channel=None), site=R9)
        self.assertEqual((d.verdict, d.code), (LEAVE, "R9_CHANNEL_UNREADABLE"))
        self.assertEqual(judge_row(R(channel=None), site="m7-000000").verdict, PASS)   # 其他站不受影响

    def test_judge_site_passes_site_and_flag(self):
        rows = [R(uid="1", channel="14993"), R(uid="2", channel="7")]
        ds = judge_site(rows, site=R9)
        self.assertEqual([d.code for d in ds][0], "R9_CH_14993_PENDING_BAN")
        self.assertEqual(ds[1].verdict, PASS)
        ds2 = judge_site(rows, site=R9, ban_reject_enabled=True)
        self.assertEqual(ds2[0].action, "ban_reject")
        self.assertEqual(judge_site(rows)[0].verdict, PASS)       # 不传站名 = 不是 r9


class TestChannelColumn(unittest.TestCase):
    COLS = {"uid": ["UID"], "status": ["状态"], "acct_status": ["账号状态"], "user_type": ["用户类型"],
            "amount": ["提现金额"], "balance_after": ["提现后余额"], "deposit_today": ["今日充值"],
            "deposit_count": ["今日充值次数"], "bet_today": ["今日下注"], "total_deposit": ["总充值"],
            "total_withdraw": ["总提现"], "ip": ["同IP数"], "device": ["同设备数"], "cpf": ["同CPF数"]}
    BASE = ["UID", "状态", "账号状态", "用户类型", "提现金额", "提现后余额", "今日充值", "今日充值次数",
            "今日下注", "总充值", "总提现", "同IP数", "同设备数", "同CPF数"]

    def _row(self, n):
        return ["1234567890", "待审核", "正常", "新用户", "50", "0", "20", "1", "60", "100", "0", "1", "1", "1"][:n]

    def test_old_config_without_channel_alias_still_finds_it(self):
        headers = self.BASE + ["渠道"]
        rows = A.parse_rows(headers, [self._row(14) + ["14993"]], self.COLS)
        self.assertEqual(rows[0].channel, "14993")

    def test_no_channel_column_is_none_not_error(self):
        rows = A.parse_rows(self.BASE, [self._row(14)], self.COLS)
        self.assertIsNone(rows[0].channel)

    def test_duplicate_channel_header_does_not_skip_site(self):
        headers = self.BASE + ["渠道", "渠道"]
        rows = A.parse_rows(headers, [self._row(14) + ["1", "2"]], self.COLS)
        self.assertIsNone(rows[0].channel)

    def test_blank_channel_cell_is_empty_string(self):
        rows = A.parse_rows(self.BASE + ["渠道"], [self._row(14) + [""]], self.COLS)
        self.assertEqual(rows[0].channel, "")


class FakePage:
    def __init__(self):
        self.calls = 0
        self.clicked = False

    def evaluate(self, js, arg=None):
        self.calls += 1
        return {"tables": [], "toolbar_matches": [], "marker": "fake"}

    def click(self, *a, **k):
        self.clicked = True
        raise AssertionError("诊断不许点任何东西")


class TestProbe(unittest.TestCase):
    def _reviewer(self, tmp):
        cfg = A.load_config(None)
        cfg["log_dir"] = tmp
        r = A.Reviewer.__new__(A.Reviewer)
        r.cfg, r.sel = cfg, cfg["selectors"]
        return r

    def _raw(self, with_channel=True):
        h = ["UID", "状态", "账号状态"] + (["渠道"] if with_channel else []) + ["操作"]
        mk = lambda uid, ch: [uid, "待审核", "正常"] + ([ch] if with_channel else []) + [""]
        return {"table_index": 2, "headers": h, "rows": [
            {"dom_index": 0, "cells": mk("11111111111", "14993"), "checked": False},
            {"dom_index": 1, "cells": mk("22222222222", "7"), "checked": False},
            {"dom_index": 2, "cells": mk("33333333333", "14993"), "checked": False}]}

    def test_r9_probe_writes_files_and_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._reviewer(tmp)
            page = FakePage()
            r.channel_probe(page, R9, self._raw())
            logs = os.path.join(A.HERE, tmp) if not os.path.isabs(tmp) else tmp
            names = os.listdir(logs)
            self.assertTrue(any(n.startswith("r9-probe-") for n in names), names)
            self.assertIn("channel-scan.json", names)
            pf = [n for n in names if n.startswith("r9-probe-")][0]
            data = json.load(open(os.path.join(logs, pf), encoding="utf-8"))
            self.assertTrue(data["channel_summary"]["has_channel_col"])
            self.assertEqual(data["channel_summary"]["rows_with_14993"], 2)
            self.assertEqual([x["channel"] for x in data["rows"]], ["14993", "7", "14993"])
            self.assertEqual(data["dom"]["marker"], "fake")
            self.assertEqual(page.calls, 1)
            self.assertFalse(page.clicked)

    def test_other_site_only_scan_no_dom(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._reviewer(tmp)
            page = FakePage()
            r.channel_probe(page, "m7-000000", self._raw(with_channel=False))
            names = os.listdir(tmp)
            self.assertEqual(names, ["channel-scan.json"])
            scan = json.load(open(os.path.join(tmp, "channel-scan.json"), encoding="utf-8"))
            self.assertFalse(scan["m7-000000"]["has_channel_col"])
            self.assertEqual(page.calls, 0)
            r.channel_probe(page, "x8-000000", self._raw(with_channel=True))
            scan = json.load(open(os.path.join(tmp, "channel-scan.json"), encoding="utf-8"))
            self.assertEqual(sorted(scan), ["m7-000000", "x8-000000"])
            self.assertEqual(scan["x8-000000"]["channel_value_counts"], {"14993": 2, "7": 1})

    def test_probe_errors_never_raise(self):
        class Boom(FakePage):
            def evaluate(self, js, arg=None):
                raise RuntimeError("boom")
        with tempfile.TemporaryDirectory() as tmp:
            r = self._reviewer(tmp)
            r.channel_probe(Boom(), R9, self._raw())     # 不抛


class TestLiveFlowStaysDisabled(unittest.TestCase):
    def test_apex_review_never_enables_ban_reject(self):
        src = open(os.path.join(A.HERE, "apex_review.py"), encoding="utf-8").read()
        self.assertNotIn("ban_reject_enabled=True", src)
        self.assertIn("ban_reject_enabled=False", src)


class TestReviewSiteIntegration(unittest.TestCase):
    def test_review_site_r9_14993_is_left_not_rejected(self):
        cfg = A.load_config(None)
        cfg["kill_channel_rule"] = {"enabled": False}   # 这里测的是旧 r9 14993 规则（只留）；渠道黑名单开着时 r9 14993 走黑名单
        r = A.Reviewer.__new__(A.Reviewer)
        r.cfg, r.sel, r.dry_run, r.cur, r.last_note = cfg, cfg["selectors"], True, None, ""
        rows = [R(uid="1", channel="14993", amount=500), R(uid="2", channel="14993", acct_status="禁用"), R(uid="3", channel="7")]
        r.read_site = lambda site: (None, rows, len(rows))
        res = r.review_site(R9)
        self.assertEqual([d.verdict for _, d in res.table], [LEAVE, LEAVE, PASS])
        self.assertEqual(res.table[0][1].reason, "r9 渠道 14993 待禁用（脚本还没校准）")
        self.assertEqual((res.approved, res.rejected, res.left), (1, 0, 2))


if __name__ == "__main__":
    unittest.main()
