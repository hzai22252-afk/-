# -*- coding: utf-8 -*-
"""2026-12-12 两条新规则（假页面，不开浏览器，Decimal）：
 A. 10 倍规则 ten_x_ban_rule：本次提现+提现后余额+总提现 >= 总充值x10 -> 先禁用再驳回 2.00（已禁用只驳回）。
 B. 净亏放行 net_loss_approve_rule：200 < 本次提现 <= 20000 且 总充值>0 且 本次提现+提现后余额+总提现 <= 总充值x1.3 -> 直接通过。"""
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A
import rules
from rules import LEAVE, PASS, REJECT, Row, judge_row, judge_site
from tests.test_kill_channel import BanDlg, BanFakePage, ban_reviewer, _guard_only, KCFG

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BAN = rules.ACTION_BAN_REJECT
TENX_ON = {"enabled": True, "multiple": 10}
NET_ON = {"enabled": True, "min_amount": 200, "max_amount": 20000, "max_multiple": 1.3}
SPLIT_OFF = {"enabled": False}


def R(uid="11111111111", **kw):
    """默认：总充值 1000，本次提现 300，余额 0，总提现 0 -> 合计 300（0.3 倍），干净单。提现 300 不在 350 以上。"""
    base = dict(uid=uid, order_no="o" + uid, acct_status="启用", user_type="老用户", amount=D(300), balance_after=D(0),
                deposit_today=D(20), deposit_count=D(1), bet_today=D(100), total_deposit=D(1000), total_withdraw=D(0),
                ip=D(1), device=D(1), cpf=D(1), status="待审核", channel="7")
    base.update(kw)
    return Row(**base)


def total(td, mult, amount, tw=0):
    """造一行：总充值 td，本次提现 amount，总提现 tw，余额补到 合计 = td x mult。"""
    td, amount, tw = D(str(td)), D(str(amount)), D(str(tw))
    return R(total_deposit=td, amount=amount, total_withdraw=tw, balance_after=td * D(str(mult)) - amount - tw)


# ------------------------------------------------------------------ A. 10 倍
class TestTenXJudge(unittest.TestCase):
    def test_exact_10x_bans_and_rejects(self):
        row = total(100, 10, 50, 20)                      # 合计 1000 = 100x10
        d = judge_row(row, site="gd7-000000")
        self.assertEqual((d.verdict, d.code, d.action), (REJECT, rules.TENX_CODE_BAN_REJECT, BAN))
        self.assertEqual(d.multiplier, D("2.00"))
        self.assertIn("10倍", d.reason)

    def test_just_under_10x_does_not_trigger(self):
        row = R(total_deposit=D(100), amount=D(50), total_withdraw=D(20), balance_after=D("929.99"))   # 999.99
        self.assertFalse(rules.is_tenx_ban_row(row))
        self.assertNotEqual(judge_row(row, site="gd7").code, rules.TENX_CODE_BAN_REJECT)

    def test_decimal_exact_no_float_error(self):
        hit = R(total_deposit=D("0.3"), amount=D("1.1"), total_withdraw=D("0.1"), balance_after=D("1.8"))   # 3.0 = 0.3x10
        self.assertEqual(judge_row(hit, site="x").code, rules.TENX_CODE_BAN_REJECT)
        miss = R(total_deposit=D("0.3"), amount=D("1.1"), total_withdraw=D("0.1"), balance_after=D("1.79"))
        self.assertFalse(rules.is_tenx_ban_row(miss))

    def test_any_amount_even_small_or_large(self):
        for amt, td in ((5, "0.5"), (20, "2"), (349, "34.9"), (350, "35"), (5000, "500"), (30000, "3000")):
            row = R(amount=D(amt), total_deposit=D(td), total_withdraw=D(0), balance_after=D(0))
            self.assertEqual(judge_row(row, site="x").code, rules.TENX_CODE_BAN_REJECT, (amt, td))

    def test_missing_field_does_not_trigger(self):
        for f in ("total_deposit", "total_withdraw", "amount", "balance_after"):
            row = R(**{f: None}, **({} if f == "total_deposit" else {"total_deposit": D(1)}))
            self.assertFalse(rules.is_tenx_ban_row(row), f)
            d = judge_row(row, site="x")
            self.assertNotIn(d.code, (rules.TENX_CODE_BAN_REJECT, rules.TENX_CODE_REJECT_DISABLED), f)
            self.assertNotEqual(d.action, BAN, f)

    def test_total_deposit_zero_or_negative_does_not_trigger(self):
        for td in (0, -5):
            row = R(total_deposit=D(td), amount=D(10), balance_after=D(0), total_withdraw=D(0))
            self.assertFalse(rules.is_tenx_ban_row(row), td)
            self.assertNotEqual(judge_row(row, site="x").code, rules.TENX_CODE_BAN_REJECT)

    def test_influencer_left_even_if_10x(self):
        for ut in ("网红", "老用户网红"):
            d = judge_row(R(user_type=ut, total_deposit=D(1), amount=D(500)), site="x")
            self.assertEqual((d.verdict, d.code, d.action), (LEAVE, "LEAVE_INFLUENCER", ""))
            self.assertFalse(rules.is_tenx_ban_row(R(user_type=ut, total_deposit=D(1), amount=D(500))))

    def test_already_disabled_only_reject_no_ban(self):
        d = judge_row(R(acct_status="禁用", total_deposit=D(10), amount=D(100)), site="x")
        self.assertEqual((d.verdict, d.code, d.action), (REJECT, rules.TENX_CODE_REJECT_DISABLED, ""))
        self.assertEqual(d.multiplier, D("2.00"))

    def test_kill_channel_still_first(self):
        row = R(channel="23858", total_deposit=D(10), amount=D(500))
        self.assertEqual(judge_row(row, site="og7-000000", kill_cfg=KCFG).code, rules.KILL_CODE_BAN_REJECT)
        self.assertEqual(rules.ban_kind(row, "og7-000000", KCFG), "kill")
        self.assertEqual(rules.ban_kind(row, "gd7-000000", KCFG), "tenx")

    def test_tenx_before_split_and_350(self):
        # 总充值 100、总提现 50、提现 400、余额 600 -> 1050 >= 1000：10 倍 + 分笔4倍 + >=350 全命中 -> 记成 10 倍
        row = R(total_deposit=D(100), total_withdraw=D(50), amount=D(400), balance_after=D(600))
        d = judge_row(row, site="x")
        self.assertEqual(d.code, rules.TENX_CODE_BAN_REJECT)
        self.assertEqual(rules.ban_kind(row, "x", None), "tenx")
        # 只有 4 倍没到 10 倍 -> 仍是分笔4倍
        row2 = R(total_deposit=D(100), total_withdraw=D(150), amount=D(100), balance_after=D(150))
        self.assertEqual(judge_row(row2, site="x").code, rules.SPLIT_CODE_BAN_REJECT)
        self.assertEqual(rules.ban_kind(row2, "x", None), "split")

    def test_works_on_non_blacklist_sites(self):
        for site in ("gd7-000000", "ck7", "9n-000000", "f12-000000", "r9-000000", "zx7-000000", ""):
            d = judge_row(R(total_deposit=D(10), amount=D(100)), site=site, kill_cfg=KCFG)
            self.assertEqual((d.code, d.action), (rules.TENX_CODE_BAN_REJECT, BAN), site)

    def test_switch_off_variants_and_default_on(self):
        row = R(total_deposit=D(10), amount=D(100))
        self.assertEqual(rules.tenx_rule_setting(None), D(10))
        self.assertEqual(rules.tenx_rule_setting({}), D(10))
        self.assertEqual(judge_row(row, site="x", tenx_cfg={}).code, rules.TENX_CODE_BAN_REJECT)
        for cfg in ({"enabled": False}, {"enabled": True, "multiple": 0}, {"enabled": True, "multiple": -10},
                    {"enabled": "yes"}, {"enabled": True, "multiple": "abc"}):
            self.assertIsNone(rules.tenx_rule_setting(cfg), cfg)
            d = judge_row(row, site="x", tenx_cfg=cfg)
            self.assertNotIn(d.code, (rules.TENX_CODE_BAN_REJECT, rules.TENX_CODE_REJECT_DISABLED), cfg)
            self.assertFalse(rules.is_ban_target(row, "x", None, SPLIT_OFF, cfg))

    def test_custom_multiple(self):
        cfg = {"enabled": True, "multiple": 5}
        self.assertEqual(judge_row(total(100, 5, 50), site="x", tenx_cfg=cfg, split_cfg=SPLIT_OFF).code, rules.TENX_CODE_BAN_REJECT)
        self.assertNotEqual(judge_row(total(100, "4.99", 50), site="x", tenx_cfg=cfg, split_cfg=SPLIT_OFF).code, rules.TENX_CODE_BAN_REJECT)

    def test_judge_site_passes_cfg(self):
        rows = [R("1", total_deposit=D(10), amount=D(100)), R("2")]
        ds = judge_site(rows, site="gd7-000000")
        self.assertEqual(ds[0].code, rules.TENX_CODE_BAN_REJECT)
        self.assertNotEqual(ds[1].code, rules.TENX_CODE_BAN_REJECT)
        off = judge_site(rows, site="gd7-000000", tenx_cfg={"enabled": False}, split_cfg=SPLIT_OFF)
        self.assertNotEqual(off[0].code, rules.TENX_CODE_BAN_REJECT)

    def test_ban_reject_codes_include_tenx(self):
        self.assertIn(rules.TENX_CODE_BAN_REJECT, rules.BAN_REJECT_CODES)
        self.assertNotIn(rules.TENX_CODE_REJECT_DISABLED, rules.BAN_REJECT_CODES)


# ------------------------------------------------------------------ B. 净亏放行（1.3 倍）
class TestNetLossJudge(unittest.TestCase):
    def j(self, row, **kw):
        kw.setdefault("site", "gd7-000000")
        return judge_row(row, **kw)

    def test_exact_1_3x_approves(self):
        row = R(total_deposit=D(1000), amount=D(500), total_withdraw=D(300), balance_after=D(500))   # 1300 = 1000x1.3
        d = self.j(row)
        self.assertEqual((d.verdict, d.code, d.action), (PASS, rules.NET_CODE_APPROVE, ""))

    def test_over_1_3x_does_not_approve_falls_back(self):
        row = R(total_deposit=D(1000), amount=D(500), total_withdraw=D(300), balance_after=D("500.01"))   # 1300.01
        self.assertFalse(rules.is_net_loss_row(row))
        d = self.j(row)
        self.assertEqual((d.verdict, d.code), (LEAVE, "LEAVE_AMOUNT_350"))          # >=350 留给你
        row2 = R(total_deposit=D(1000), amount=D(250), total_withdraw=D(300), balance_after=D("750.01"))  # <350，1300.01
        d2 = self.j(row2)
        self.assertNotEqual(d2.code, rules.NET_CODE_APPROVE)
        self.assertEqual((d2.verdict, d2.code), (LEAVE, "LEAVE_BALANCE_60"))         # 走原逻辑

    def test_below_1x_loss_user_approves(self):
        d = self.j(R(total_deposit=D(1000), amount=D(300), total_withdraw=D(100), balance_after=D(0)))
        self.assertEqual((d.verdict, d.code), (PASS, rules.NET_CODE_APPROVE))

    def test_big_over_350_and_balance_over_60_released(self):
        d = self.j(R(total_deposit=D(10000), amount=D(5000), total_withdraw=D(1000), balance_after=D(500)))
        self.assertEqual((d.verdict, d.code), (PASS, rules.NET_CODE_APPROVE))      # 提现>=350、余额>60 都不再留

    def test_amount_boundaries(self):
        base = dict(total_deposit=D(100000), total_withdraw=D(0), balance_after=D(0))
        self.assertNotEqual(self.j(R(amount=D(200), **base)).code, rules.NET_CODE_APPROVE)        # 正好 200 不放
        self.assertEqual(self.j(R(amount=D("200.01"), **base)).code, rules.NET_CODE_APPROVE)
        self.assertEqual(self.j(R(amount=D(20000), **base)).code, rules.NET_CODE_APPROVE)         # 正好 20000 放
        d = self.j(R(amount=D("20000.01"), **base))
        self.assertNotEqual(d.code, rules.NET_CODE_APPROVE)
        self.assertEqual((d.verdict, d.code), (LEAVE, "LEAVE_AMOUNT_350"))                        # >20000 留给你

    def test_over_20000_not_10x_stays_left_and_10x_bans(self):
        self.assertEqual(self.j(R(amount=D(30000), total_deposit=D(100000))).code, "LEAVE_AMOUNT_350")
        self.assertEqual(self.j(R(amount=D(30000), total_deposit=D(3000))).code, rules.TENX_CODE_BAN_REJECT)

    def test_total_deposit_zero_does_not_approve(self):
        row = R(total_deposit=D(0), amount=D(300), total_withdraw=D(0), balance_after=D(0))
        self.assertFalse(rules.is_net_loss_row(row))
        self.assertNotEqual(self.j(row).code, rules.NET_CODE_APPROVE)

    def test_missing_field_does_not_approve(self):
        for f in ("total_deposit", "total_withdraw", "amount", "balance_after"):
            row = R(**{f: None})
            self.assertFalse(rules.is_net_loss_row(row), f)
            self.assertNotEqual(self.j(row).code, rules.NET_CODE_APPROVE, f)

    def test_decimal_precision(self):
        hit = R(total_deposit=D("0.3") * 1000, amount=D("300.10"), total_withdraw=D("0.2"), balance_after=D("89.7"))   # 390 = 300x1.3
        self.assertEqual(self.j(hit).code, rules.NET_CODE_APPROVE)
        miss = R(total_deposit=D("300"), amount=D("300.10"), total_withdraw=D("0.2"), balance_after=D("89.71"))
        self.assertNotEqual(self.j(miss).code, rules.NET_CODE_APPROVE)

    def test_priority_after_blacklist_influencer_tenx_split_disabled(self):
        loser = dict(total_deposit=D(100000), amount=D(300), total_withdraw=D(0), balance_after=D(0))
        self.assertEqual(self.j(R(channel="23858", **loser), site="og7-000000", kill_cfg=KCFG).code, rules.KILL_CODE_BAN_REJECT)
        self.assertEqual(self.j(R(user_type="网红", **loser)).code, "LEAVE_INFLUENCER")
        self.assertEqual(self.j(R(total_deposit=D(10), amount=D(300), total_withdraw=D(0), balance_after=D(0))).code, rules.TENX_CODE_BAN_REJECT)
        split = dict(total_deposit=D(100), total_withdraw=D(150), amount=D(100), balance_after=D(150))
        self.assertEqual(self.j(R(**split)).code, rules.SPLIT_CODE_BAN_REJECT)                      # 100x4，不放行
        d = self.j(R(acct_status="禁用", **loser))
        self.assertEqual((d.verdict, d.code), (REJECT, "DISABLED"))                                  # 已禁用：驳回，不放行

    def test_disabled_over_350_unchanged(self):
        d = self.j(R(acct_status="禁用", total_deposit=D(100000), amount=D(500)))
        self.assertEqual((d.verdict, d.code), (LEAVE, "LEAVE_AMOUNT_350"))        # 和原来一样

    def test_r9_14993_when_kill_rule_off_still_not_approved(self):
        d = self.j(R(channel="14993", total_deposit=D(100000), amount=D(300)), site=getattr(rules, "R9_SITE", "r9-000000"), kill_cfg={"enabled": False})
        self.assertEqual(d.code, "R9_CH_14993_PENDING_BAN")

    def test_safety_guards_fall_through(self):
        loser = dict(total_deposit=D(100000), amount=D(300), total_withdraw=D(0), balance_after=D(0))
        self.assertNotEqual(self.j(R(**loser), held=True).code, rules.NET_CODE_APPROVE)            # 扣住组不放
        for kw in (dict(ip=D(4)), dict(device=D(3)), dict(cpf=D(3)), dict(ip=None), dict(device=None), dict(cpf=None), dict(ip=D(9))):
            d = self.j(R(**loser, **kw))
            self.assertNotEqual(d.code, rules.NET_CODE_APPROVE, kw)
        for dep, cnt in ((70, 2), (110, 2), (70, None), (110, None)):
            d = self.j(R(deposit_today=D(dep), deposit_count=None if cnt is None else D(cnt), **loser))
            self.assertNotEqual(d.code, rules.NET_CODE_APPROVE, (dep, cnt))
        self.assertNotEqual(self.j(R(deposit_today=None, **loser)).code, rules.NET_CODE_APPROVE)
        # 今日充值 70 但次数 1 -> 照放
        self.assertEqual(self.j(R(deposit_today=D(70), deposit_count=D(1), **loser)).code, rules.NET_CODE_APPROVE)

    def test_works_on_non_blacklist_sites(self):
        for site in ("gd7-000000", "zx7-000000", "9n-000000", "f12-000000", "r9-000000", "ck7", ""):
            d = judge_row(R(total_deposit=D(100000)), site=site, kill_cfg=KCFG)
            self.assertEqual((d.verdict, d.code), (PASS, rules.NET_CODE_APPROVE), site)

    def test_switch_off_and_default_on(self):
        row = R(total_deposit=D(100000))
        self.assertEqual(rules.net_loss_setting(None), (D(200), D(20000), D("1.3")))
        self.assertEqual(rules.net_loss_setting({}), (D(200), D(20000), D("1.3")))
        self.assertEqual(judge_row(row, site="x", net_cfg={}).code, rules.NET_CODE_APPROVE)
        for cfg in ({"enabled": False}, dict(NET_ON, enabled=False), dict(NET_ON, max_multiple=0), dict(NET_ON, max_multiple=-1),
                    dict(NET_ON, max_amount=0), dict(NET_ON, max_multiple="abc"), {"enabled": "yes"}):
            self.assertIsNone(rules.net_loss_setting(cfg), cfg)
            d = judge_row(row, site="x", net_cfg=cfg)
            self.assertNotEqual(d.code, rules.NET_CODE_APPROVE, cfg)

    def test_custom_max_multiple_and_amounts(self):
        row = R(total_deposit=D(1000), amount=D(300), total_withdraw=D(0), balance_after=D(0))
        self.assertEqual(judge_row(row, site="x", net_cfg=dict(NET_ON, max_multiple=0.3)).code, rules.NET_CODE_APPROVE)
        self.assertNotEqual(judge_row(row, site="x", net_cfg=dict(NET_ON, max_multiple=0.29)).code, rules.NET_CODE_APPROVE)
        self.assertNotEqual(judge_row(row, site="x", net_cfg=dict(NET_ON, max_amount=299)).code, rules.NET_CODE_APPROVE)
        self.assertNotEqual(judge_row(row, site="x", net_cfg=dict(NET_ON, min_amount=300)).code, rules.NET_CODE_APPROVE)

    def test_unrelated_rows_unchanged_vs_rule_off(self):
        off = dict(NET_ON, enabled=False)
        rows = [R(amount=D(100)), R(amount=D(150), total_deposit=D(5000)), R(amount=D(5000), total_deposit=D(100000), ip=D(5)),
                R(user_type="网红"), R(acct_status="禁用")]
        for r in rows:
            self.assertEqual(judge_row(r, site="gd7-000000"), judge_row(r, site="gd7-000000", net_cfg=off))


# ------------------------------------------------------------------ review_site 接线
class TestWiring(unittest.TestCase):
    def run_site(self, site, rows, tenx=None, net=None, ban_ok=None, dry_run=False):
        cfg = A.load_config(None)
        cfg["kill_channel_rule"] = KCFG
        if tenx is not None:
            cfg["ten_x_ban_rule"] = tenx
        if net is not None:
            cfg["net_loss_approve_rule"] = net
        with tempfile.TemporaryDirectory() as tmp:
            cfg["log_dir"] = tmp
            with open(os.path.join(tmp, "r9-ban-calib-20261208-000000.json"), "w") as f:
                f.write("{}")
            rv = A.Reviewer(cfg, None, dry_run)
            rv.read_site = lambda s: (None, rows, len(rows))
            bans, batches = [], []

            def fake_ban(page, s, rs, res):
                bans.append([r.uid for r in rs])
                ok = {r.uid for r in rs} if ban_ok is None else set(ban_ok)
                res.banned_tenx += sum(1 for r in rs if r.uid in ok and rules.ban_kind(r, s, rv.kill_cfg(), rv.split_cfg(), rv.tenx_cfg()) == "tenx")
                return ok
            rv.kill_channel_ban = fake_ban
            rv.ban_calibrate = lambda page, s, rs, res: None
            rv.submit_batch = lambda page, s, kind, rs, res: batches.append((kind, [r.uid for r in rs]))
            res = rv.review_site(site)
        return res, bans, batches

    def test_tenx_on_non_blacklist_site_bans_then_rejects(self):
        for site in ("gd7-000000", "zx7-000000", "f12-000000", "9n-000000", "r9-000000"):
            rows = [R("11111111111", total_deposit=D(10), amount=D(100)), R("22222222222")]
            res, bans, batches = self.run_site(site, rows)
            self.assertEqual(bans, [["11111111111"]], site)
            self.assertIn(("reject", ["11111111111"]), batches, site)
            self.assertNotIn("11111111111", sum((u for k, u in batches if k == "approve"), []), site)
            self.assertEqual(res.banned_tenx, 1, site)

    def test_tenx_already_disabled_only_rejected(self):
        rows = [R("11111111111", total_deposit=D(10), amount=D(100), acct_status="禁用")]
        res, bans, batches = self.run_site("gd7-000000", rows)
        self.assertEqual(bans, [])
        self.assertEqual(batches, [("reject", ["11111111111"])])

    def test_tenx_influencer_left_untouched(self):
        rows = [R("11111111111", total_deposit=D(10), amount=D(100), user_type="网红")]
        res, bans, batches = self.run_site("gd7-000000", rows)
        self.assertEqual((bans, batches, res.left), ([], [], 1))

    def test_tenx_ban_failed_leaves_and_labels_tenx(self):
        rows = [R("11111111111", total_deposit=D(10), amount=D(100)), R("22222222222", total_deposit=D(10), amount=D(100))]
        res, bans, batches = self.run_site("gd7-000000", rows, ban_ok=["22222222222"])
        self.assertEqual(batches, [("reject", ["22222222222"])])
        d1 = dict((r.uid, d) for r, d in res.table)["11111111111"]
        self.assertEqual((d1.verdict, d1.code), (LEAVE, "TENX_BAN_NOT_DONE"))
        self.assertEqual((res.left, res.banned, res.banned_split, res.banned_tenx), (1, 0, 0, 1))

    def test_mixed_kill_tenx_split_one_ban_batch(self):
        rows = [R("11111111111", channel="23858"), R("22222222222", total_deposit=D(10), amount=D(100)),
                R("33333333333", total_deposit=D(100), total_withdraw=D(150), amount=D(100), balance_after=D(150))]
        res, bans, batches = self.run_site("og7-000000", rows)
        self.assertEqual(bans, [["11111111111", "22222222222", "33333333333"]])
        self.assertEqual(batches, [("reject", ["11111111111", "22222222222", "33333333333"])])

    def test_tenx_switch_off_no_ban(self):
        for cfg in ({"enabled": False}, {"enabled": True, "multiple": 0}):
            res, bans, batches = self.run_site("gd7-000000", [R("11111111111", total_deposit=D(10), amount=D(100))], tenx=cfg,
                                               net=dict(NET_ON, enabled=False))
            self.assertEqual(bans, [], cfg)
            self.assertFalse(res.table[0][1].code.startswith("TENX"), cfg)

    def test_net_loss_goes_to_approve_batch(self):
        rows = [R("11111111111", total_deposit=D(10000), amount=D(2000), total_withdraw=D(500), balance_after=D(100)),
                R("22222222222", total_deposit=D(1000), amount=D(2000), total_withdraw=D(500), balance_after=D(100))]
        res, bans, batches = self.run_site("gd7-000000", rows)
        self.assertEqual(bans, [])
        self.assertEqual(batches, [("approve", ["11111111111"])])
        self.assertEqual(res.over350, 1)          # 第二单 >=350 且不是净亏 -> 留（或 10 倍禁用？2600/1000=2.6 倍，留）
        self.assertEqual(res.left, 1)

    def test_net_loss_dry_run_counts_approve(self):
        rows = [R("11111111111", total_deposit=D(10000), amount=D(2000))]
        res, bans, batches = self.run_site("gd7-000000", rows, dry_run=True)
        self.assertEqual((res.approved, res.left, batches), (1, 0, []))

    def test_net_loss_off_is_left(self):
        rows = [R("11111111111", total_deposit=D(10000), amount=D(2000))]
        res, bans, batches = self.run_site("gd7-000000", rows, net={"enabled": False})
        self.assertEqual(batches, [])
        self.assertEqual(res.left, 1)


# ------------------------------------------------------------------ 批量禁用守卫 / 弹窗 / 汇报 / 配置 / 红线
class TestGuardReportConfig(unittest.TestCase):
    def rv(self, tenx=None):
        cfg = A.load_config(None)
        cfg["kill_channel_rule"] = KCFG
        if tenx is not None:
            cfg["ten_x_ban_rule"] = tenx
        return A.Reviewer(cfg, None, False)

    def test_guard_allows_tenx_rows_and_refuses_others(self):
        hit = R("1", total_deposit=D(10), amount=D(100))
        for site in ("gd7-000000", "zx7-000000", "9n-000000", "og7-000000"):
            _guard_only(self.rv(), site, [hit])
        for rows in ([hit, R("2")], [R("1", total_deposit=D(10), amount=D(100), acct_status="禁用")],
                     [R("1", total_deposit=D(10), amount=D(100), user_type="网红")], []):
            with self.assertRaises(A.FatalStop):
                _guard_only(self.rv(), "gd7-000000", rows)
        # 开关关掉 + 也不是分笔4倍 -> 守卫拒绝
        with self.assertRaises(A.FatalStop):
            _guard_only(self.rv(tenx={"enabled": False}), "gd7-000000", [R("1", total_deposit=D(1000), amount=D(100))])

    def test_net_loss_row_is_not_a_ban_target(self):
        row = R("1", total_deposit=D(100000))
        self.assertFalse(rules.is_ban_target(row, "gd7-000000", KCFG, None, None))
        with self.assertRaises(A.FatalStop):
            _guard_only(self.rv(), "gd7-000000", [row])

    def test_happy_path_counts_tenx_only(self):
        rows = [R("1152...46875", total_deposit=D(10), amount=D(100))]
        log = []
        dlg = BanDlg(log)
        after = [Row(uid=r.uid, order_no=r.order_no, amount=r.amount, acct_status="禁用") for r in rows]
        with tempfile.TemporaryDirectory() as tmp:
            rv = ban_reviewer(tmp, log, after, rows)
            res = A.SiteResult("gd7-000000")
            ok = rv.kill_channel_ban(BanFakePage(dlg, 1), "gd7-000000", rows, res)
        self.assertEqual(ok, {"1152...46875"})
        self.assertEqual((res.banned, res.banned_split, res.banned_tenx), (0, 0, 1))
        self.assertLess(log.index("click:批量禁用"), log.index("click:确认禁用"))
        self.assertFalse(any(w in x for x in log for w in ("没收", "封号", "通过", "重置", "解封", "启用")))

    def test_mixed_counts_each_kind(self):
        rows = [R("11111111111", channel="23858"), R("22222222222", total_deposit=D(10), amount=D(100)),
                R("33333333333", total_deposit=D(100), total_withdraw=D(150), amount=D(100), balance_after=D(150))]
        log = []
        dlg = BanDlg(log, uids="11111111111\n22222222222\n33333333333", count=3)
        after = [Row(uid=r.uid, order_no=r.order_no, amount=r.amount, acct_status="禁用") for r in rows]
        with tempfile.TemporaryDirectory() as tmp:
            rv = ban_reviewer(tmp, log, after, rows)
            res = A.SiteResult("og7-000000")
            rv.kill_channel_ban(BanFakePage(dlg, 1), "og7-000000", rows, res)
        self.assertEqual((res.banned, res.banned_tenx, res.banned_split), (1, 1, 1))

    def test_ban_button_text_still_only_批量禁用(self):
        for t in A.FORBIDDEN_BUTTON_WORDS + ("批量禁用", "确认禁用", "批量没收", "封号", "解封"):
            with self.assertRaises(A.FatalStop):
                self.rv().click_button(None, "", t)

    def test_report_separates_tenx_from_kill_and_split(self):
        out = A.format_report(1, datetime(2026, 12, 12, 3, 0), datetime(2026, 12, 12, 3, 5),
                              [A.SiteResult("gd7-000000", rejected=3, banned_tenx=2, banned_split=1),
                               A.SiteResult("og7-000000", rejected=1, banned=1)])
        self.assertIn("10倍禁用 2 个号", out)
        self.assertIn("分笔4倍禁用 1 个号", out)
        self.assertIn("渠道黑名单禁用 1 个号", out)
        total_line = [l for l in out.splitlines() if l.startswith("合计")][0]
        self.assertIn("10倍禁用 2 个号", total_line)
        self.assertEqual(total_line.count("渠道黑名单禁用 1 个号"), 1)
        only = A.format_report(1, datetime(2026, 12, 12, 3, 0), datetime(2026, 12, 12, 3, 5), [A.SiteResult("ck7-000000", banned_tenx=1)])
        self.assertNotIn("都是 0", only.splitlines()[1])        # 只有10倍禁用 -> 不算 0
        self.assertFalse(A.SiteResult("x", banned_tenx=1).is_zero())

    def test_merge_first_carries_tenx(self):
        first, second = A.SiteResult("gd7-000000", banned_tenx=2), A.SiteResult("gd7-000000")
        A.Reviewer._merge_first(first, second)
        self.assertEqual(second.banned_tenx, 2)
        self.assertTrue(any("10倍禁用 2 个号" in n for n in second.notes))

    def test_config_example_has_both_rules(self):
        cfg = json.load(open(os.path.join(HERE, "config.example.json"), encoding="utf-8"))
        t, n = cfg["ten_x_ban_rule"], cfg["net_loss_approve_rule"]
        self.assertEqual((t["enabled"], t["multiple"]), (True, 10))
        self.assertEqual((n["enabled"], n["min_amount"], n["max_amount"], n["max_multiple"]), (True, 200, 20000, 1.3))
        self.assertEqual(rules.tenx_rule_setting(t), D(10))
        self.assertEqual(rules.net_loss_setting(n), (D(200), D(20000), D("1.3")))
        merged = A.load_config(None)
        self.assertEqual(rules.tenx_rule_setting(merged.get("ten_x_ban_rule")), D(10))

    def test_no_new_forbidden_buttons_in_source(self):
        src = open(os.path.join(HERE, "apex_review.py"), encoding="utf-8").read()
        # 点击按钮的文字集合没有被新规则扩大：仍只有 批量禁用 / 确认禁用 / 批量通过 / 批量拒绝 等；没收/封号/解封/重置/启用 仍在禁止名单
        self.assertEqual(A.BAN_BUTTON_TEXT, "批量禁用")
        for w in ("没收", "封号", "解封"):
            self.assertIn(w, A.BAN_DIALOG_FORBIDDEN_WORDS)
        for w in ("没收", "封号", "解封", "禁用"):
            self.assertIn(w, A.FORBIDDEN_BUTTON_WORDS)
        rules_src = open(os.path.join(HERE, "rules.py"), encoding="utf-8").read()
        new_block = rules_src[rules_src.index("def tenx_rule_setting"):rules_src.index("def is_new_user")]
        for w in ("click", "没收", "封号", "解封", "重置", "启用"):
            self.assertNotIn(w, new_block, w)


if __name__ == "__main__":
    unittest.main()
