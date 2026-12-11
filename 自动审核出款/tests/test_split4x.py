# -*- coding: utf-8 -*-
"""2026-12-12 分笔提款4倍规则（split_withdraw_ban_rule）：30<=总充值<=200，总提现>0，
总提现+本次提现+提现后余额 >= 总充值x4 -> 先 批量禁用 再 批量拒绝 2.00（所有站点）。假页面，不开浏览器。"""
import copy
import json
import os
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
SPLIT_ON = {"enabled": True, "min_recharge": 30, "max_recharge": 200, "multiple": 4}
BAN = rules.ACTION_BAN_REJECT


def R(uid="11111111111", **kw):
    """默认：总充值 100、总提现 150、本次提现 100、提现后余额 150 = 400 = 100x4 正好触发。"""
    base = dict(uid=uid, order_no="o" + uid, acct_status="启用", user_type="老用户", amount=D(100), balance_after=D(150),
                deposit_today=D(20), deposit_count=D(1), bet_today=D(100), total_deposit=D(100), total_withdraw=D(150),
                ip=D(1), device=D(1), cpf=D(1), status="待审核", channel="7")
    base.update(kw)
    return Row(**base)


def tot(total_deposit, mult, total_withdraw=D(10), amount=D(10)):
    """造一个「总计」正好 = total_deposit x mult 的行（余额用来补差）。"""
    return R(total_deposit=D(total_deposit), total_withdraw=D(total_withdraw), amount=D(amount),
             balance_after=D(total_deposit) * D(mult) - D(total_withdraw) - D(amount))


class TestSplitRuleJudge(unittest.TestCase):
    def test_exact_4x_triggers_ban_reject(self):
        d = judge_row(R(), site="gd7-000000", kill_cfg=KCFG)
        self.assertEqual((d.verdict, d.code, d.action), (REJECT, rules.SPLIT_CODE_BAN_REJECT, BAN))
        self.assertEqual(d.multiplier, D("2.00"))
        self.assertIn("分笔提款4倍", d.reason)

    def test_default_config_none_means_on(self):
        self.assertEqual(judge_row(R(), site="gd7").code, rules.SPLIT_CODE_BAN_REJECT)
        self.assertEqual(judge_row(R(), site="gd7", split_cfg={}).code, rules.SPLIT_CODE_BAN_REJECT)
        self.assertEqual(rules.split_rule_setting(None), (D(30), D(200), D(4)))

    def test_boundaries_30_and_200_trigger(self):
        for td in (30, 200, 30.5, 199.99):
            d = judge_row(tot(str(td), 4), site="x", split_cfg=SPLIT_ON)
            self.assertEqual(d.code, rules.SPLIT_CODE_BAN_REJECT, td)
            self.assertEqual(d.action, BAN)

    def test_29_99_and_200_01_do_not_trigger(self):
        for td in ("29.99", "200.01", "0", "10", "500", "29"):
            row = tot(td, 5)
            self.assertFalse(rules.is_split_ban_row(row), td)
            d = judge_row(row, site="x", split_cfg=SPLIT_ON)
            self.assertNotIn(d.code, (rules.SPLIT_CODE_BAN_REJECT, rules.SPLIT_CODE_REJECT_DISABLED), td)
            self.assertEqual(d.action, "")

    def test_total_withdraw_zero_never_triggers(self):
        row = R(total_withdraw=D(0), amount=D(100), balance_after=D(300))      # 单笔首次提款，总计 400 = 4 倍
        self.assertFalse(rules.is_split_ban_row(row))
        d = judge_row(row, site="x")
        self.assertNotEqual(d.code, rules.SPLIT_CODE_BAN_REJECT)
        self.assertEqual(d.action, "")

    def test_exact_4x_triggers_and_0_01_short_does_not(self):
        hit = R(total_deposit=D("100"), total_withdraw=D("50.50"), amount=D("100.25"), balance_after=D("249.25"))   # = 400.00
        self.assertEqual(judge_row(hit, site="x").code, rules.SPLIT_CODE_BAN_REJECT)
        miss = R(total_deposit=D("100"), total_withdraw=D("50.50"), amount=D("100.25"), balance_after=D("249.24"))  # = 399.99
        self.assertFalse(rules.is_split_ban_row(miss))
        self.assertNotEqual(judge_row(miss, site="x").code, rules.SPLIT_CODE_BAN_REJECT)
        # 0.1+0.2 这类小数不出浮点误差
        hit2 = R(total_deposit=D("30"), total_withdraw=D("0.1"), amount=D("0.2"), balance_after=D("119.7"))
        self.assertEqual(judge_row(hit2, site="x").code, rules.SPLIT_CODE_BAN_REJECT)

    def test_missing_fields_do_not_trigger_and_fall_through(self):
        for f in ("total_deposit", "total_withdraw", "amount", "balance_after"):
            row = R(**{f: None})
            self.assertFalse(rules.is_split_ban_row(row), f)
            d = judge_row(row, site="x")
            self.assertNotEqual(d.action, BAN, f)
            self.assertNotIn(d.code, (rules.SPLIT_CODE_BAN_REJECT, rules.SPLIT_CODE_REJECT_DISABLED), f)
        # 缺 提现后余额：照原规则 -> MISSING_BALANCE 留
        self.assertEqual(judge_row(R(balance_after=None), site="x").code, "MISSING_BALANCE")

    def test_amount_ge_350_still_ban_reject(self):
        row = R(amount=D(400), total_withdraw=D(50), balance_after=D(0))          # 总计 450 >= 400，提现 400 >= 350
        d = judge_row(row, site="gd7-000000", kill_cfg=KCFG)
        self.assertEqual((d.verdict, d.code, d.action), (REJECT, rules.SPLIT_CODE_BAN_REJECT, BAN))
        # 对照：规则关掉 -> 回到「提现>=350 留」
        off = judge_row(row, site="gd7-000000", split_cfg={"enabled": False})
        self.assertEqual((off.verdict, off.code), (LEAVE, "LEAVE_AMOUNT_350"))

    def test_influencer_still_protected_and_left(self):
        for ut in ("网红", "老用户网红", "新网红"):
            row = R(user_type=ut)
            self.assertFalse(rules.is_split_ban_row(row))
            d = judge_row(row, site="x")
            self.assertEqual((d.verdict, d.code, d.action), (LEAVE, "LEAVE_INFLUENCER", ""))

    def test_already_disabled_reject_only_no_ban(self):
        d = judge_row(R(acct_status="禁用"), site="x")
        self.assertEqual((d.verdict, d.code, d.action), (REJECT, rules.SPLIT_CODE_REJECT_DISABLED, ""))
        self.assertEqual(d.multiplier, D("2.00"))

    def test_switch_off_variants(self):
        for cfg in ({"enabled": False}, dict(SPLIT_ON, enabled=False), dict(SPLIT_ON, max_recharge=0),
                    dict(SPLIT_ON, max_recharge=-1), dict(SPLIT_ON, multiple=0), dict(SPLIT_ON, multiple=-4),
                    dict(SPLIT_ON, enabled="yes"), dict(SPLIT_ON, multiple="abc")):
            self.assertIsNone(rules.split_rule_setting(cfg), cfg)
            d = judge_row(R(), site="x", split_cfg=cfg)
            self.assertNotEqual(d.code, rules.SPLIT_CODE_BAN_REJECT, cfg)
            self.assertEqual(d.action, "", cfg)
            self.assertFalse(rules.is_ban_target(R(), "x", KCFG, cfg))

    def test_custom_numbers(self):
        cfg = {"enabled": True, "min_recharge": 50, "max_recharge": 120, "multiple": 3}
        self.assertEqual(judge_row(tot(60, 3), site="x", split_cfg=cfg).code, rules.SPLIT_CODE_BAN_REJECT)
        self.assertNotEqual(judge_row(tot(40, 9), site="x", split_cfg=cfg).code, rules.SPLIT_CODE_BAN_REJECT)
        self.assertNotEqual(judge_row(tot(130, 9), site="x", split_cfg=cfg).code, rules.SPLIT_CODE_BAN_REJECT)

    def test_kill_channel_comes_first(self):
        d = judge_row(R(channel="23858"), site="og7-000000", kill_cfg=KCFG)
        self.assertEqual(d.code, rules.KILL_CODE_BAN_REJECT)
        self.assertEqual(rules.ban_kind(R(channel="23858"), "og7-000000", KCFG), "kill")
        self.assertEqual(rules.ban_kind(R(channel="7"), "og7-000000", KCFG), "split")
        self.assertEqual(rules.ban_kind(R(total_withdraw=D(0)), "og7-000000", KCFG), "")

    def test_works_on_every_site_including_non_blacklist(self):
        for site in ("gd7-000000", "ck7", "9n-000000", "f12-000000", "r9-000000", "betano7-000000", ""):
            d = judge_row(R(), site=site, kill_cfg=KCFG)
            self.assertEqual((d.code, d.action), (rules.SPLIT_CODE_BAN_REJECT, BAN), site)

    def test_r9_unreadable_channel_still_bans_by_split(self):
        d = judge_row(R(channel=None), site="r9-000000", kill_cfg={"enabled": False})
        self.assertEqual(d.code, rules.SPLIT_CODE_BAN_REJECT)

    def test_not_triggered_rows_unchanged_vs_rule_off(self):
        rows = [R(total_withdraw=D(0)), R(total_deposit=D(500)), R(total_deposit=D(10)), R(balance_after=D(1), amount=D(5), total_withdraw=D(5)),
                R(user_type="新用户", total_deposit=D(80), total_withdraw=D(0), amount=D(40), balance_after=D(10))]
        for r in rows:
            self.assertEqual(judge_row(r, site="gd7-000000"), judge_row(r, site="gd7-000000", split_cfg={"enabled": False}))

    def test_judge_site_passes_split_cfg(self):
        rows = [R("1"), R("2", total_withdraw=D(0))]
        ds = judge_site(rows, site="gd7-000000")
        self.assertEqual([d.code for d in ds][0], rules.SPLIT_CODE_BAN_REJECT)
        self.assertNotEqual(ds[1].code, rules.SPLIT_CODE_BAN_REJECT)
        off = judge_site(rows, site="gd7-000000", split_cfg={"enabled": False})
        self.assertNotEqual(off[0].code, rules.SPLIT_CODE_BAN_REJECT)

    def test_user_examples_from_screenshot(self):
        # 用户 12-12 截图：总充值 73，总提现 152，本次出款 + 余额 -> 总计 295.41 / 358.91（>= 292）
        a = R(total_deposit=D(73), total_withdraw=D(152), amount=D("65"), balance_after=D("78.41"))
        b = R(total_deposit=D(73), total_withdraw=D(152), amount=D("66"), balance_after=D("140.91"))
        for r in (a, b):
            self.assertEqual(judge_row(r, site="x").code, rules.SPLIT_CODE_BAN_REJECT)
        # 正常小额：充 50 已提 80 出 20 余额 0 -> 100 < 200
        self.assertFalse(rules.is_split_ban_row(R(total_deposit=D(50), total_withdraw=D(80), amount=D(20), balance_after=D(0))))


# ---------------------------------------------------------------- review_site 接线（所有站点都走 禁用 -> 驳回）
class TestReviewSiteWiringSplit(unittest.TestCase):
    def run_site(self, site, rows, split=None, kill=KCFG, dry_run=False, ban_ok=None):
        cfg = A.load_config(None)
        cfg["kill_channel_rule"] = kill
        if split is not None:
            cfg["split_withdraw_ban_rule"] = split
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
                res.banned_split += len(ok)
                return ok
            rv.kill_channel_ban = fake_ban
            rv.ban_calibrate = lambda page, s, rs, res: None
            rv.submit_batch = lambda page, s, kind, rs, res: batches.append((kind, [r.uid for r in rs]))
            res = rv.review_site(site)
        return res, bans, batches

    def test_non_blacklist_site_bans_then_rejects(self):
        for site in ("gd7-000000", "zx7-000000", "f12-000000", "ck7-000000", "r9-000000", "9n-000000"):
            rows = [R("11111111111"), R("22222222222", total_withdraw=D(0), balance_after=D(0), amount=D(10), total_deposit=D(500))]
            res, bans, batches = self.run_site(site, rows)
            self.assertEqual(bans, [["11111111111"]], site)
            self.assertIn(("reject", ["11111111111"]), batches, site)
            self.assertNotIn("11111111111", sum((u for k, u in batches if k == "approve"), []), site)

    def test_over_350_still_banned_and_rejected(self):
        rows = [R("11111111111", amount=D(400), total_withdraw=D(50), balance_after=D(0))]
        res, bans, batches = self.run_site("gd7-000000", rows)
        self.assertEqual(bans, [["11111111111"]])
        self.assertEqual(batches, [("reject", ["11111111111"])])
        self.assertEqual(res.over350, 0)

    def test_influencer_stays_left_no_ban_no_submit(self):
        rows = [R("11111111111", user_type="网红")]
        res, bans, batches = self.run_site("gd7-000000", rows)
        self.assertEqual((bans, batches), ([], []))
        self.assertEqual(res.left, 1)

    def test_already_disabled_only_rejected(self):
        rows = [R("11111111111", acct_status="禁用")]
        res, bans, batches = self.run_site("gd7-000000", rows)
        self.assertEqual(bans, [])
        self.assertEqual(batches, [("reject", ["11111111111"])])

    def test_kill_and_split_mixed_one_ban_batch(self):
        rows = [R("11111111111", channel="23858"), R("22222222222")]
        res, bans, batches = self.run_site("og7-000000", rows)
        self.assertEqual(bans, [["11111111111", "22222222222"]])
        self.assertEqual(batches, [("reject", ["11111111111", "22222222222"])])

    def test_switch_off_no_ban(self):
        for sp in ({"enabled": False}, dict(SPLIT_ON, multiple=0), dict(SPLIT_ON, max_recharge=0)):
            res, bans, batches = self.run_site("gd7-000000", [R("11111111111")], split=sp)
            self.assertEqual(bans, [], sp)
            self.assertFalse(res.table[0][1].code.startswith("SPLIT4X"), sp)

    def test_no_config_key_means_on(self):
        res, bans, batches = self.run_site("gd7-000000", [R("11111111111")], split=None)
        self.assertEqual(bans, [["11111111111"]])

    def test_ban_failed_leaves_not_rejected_and_labels_split(self):
        rows = [R("11111111111"), R("22222222222")]
        res, bans, batches = self.run_site("gd7-000000", rows, ban_ok=["22222222222"])
        self.assertEqual(batches, [("reject", ["22222222222"])])
        d1 = dict((r.uid, d) for r, d in res.table)["11111111111"]
        self.assertEqual((d1.verdict, d1.code), (LEAVE, "SPLIT4X_BAN_NOT_DONE"))
        self.assertEqual(res.left, 1)
        self.assertEqual((res.banned, res.banned_split), (0, 1))

    def test_kill_failed_label_unchanged(self):
        rows = [R("11111111111", channel="23858", total_withdraw=D(0))]
        res, bans, batches = self.run_site("og7-000000", rows, ban_ok=[])
        d1 = res.table[0][1]
        self.assertEqual(d1.code, "KILL_CHANNEL_BAN_NOT_DONE")

    def test_dry_run_never_bans(self):
        res, bans, batches = self.run_site("gd7-000000", [R("11111111111")], dry_run=True)
        self.assertEqual((bans, batches), ([], []))
        self.assertEqual(res.rejected, 1)


# ---------------------------------------------------------------- 批量禁用 的守卫 + 弹窗流程
class TestSplitBanGuardAndDialog(unittest.TestCase):
    def rv(self, split=None, kill=KCFG):
        cfg = A.load_config(None)
        cfg["kill_channel_rule"] = kill
        if split is not None:
            cfg["split_withdraw_ban_rule"] = split
        return A.Reviewer(cfg, None, False)

    def test_guard_allows_split_rows_on_any_site(self):
        for site in ("gd7-000000", "zx7-000000", "f12-000000", "9n-000000", "og7-000000"):
            _guard_only(self.rv(), site, [R("1")])
            _guard_only(self.rv(), site, [R("1"), R("2", channel="23858")] if site == "og7-000000" else [R("1"), R("2")])

    def test_guard_refuses_non_hits_disabled_and_switch_off(self):
        rv = self.rv()
        for rows in ([R("1"), R("2", total_withdraw=D(0))], [R("1", acct_status="禁用")], [R("1", total_deposit=D(300))],
                     [R("1", user_type="网红")], []):
            with self.assertRaises(A.FatalStop):
                _guard_only(rv, "gd7-000000", rows)
        with self.assertRaises(A.FatalStop):
            _guard_only(self.rv(split={"enabled": False}), "gd7-000000", [R("1")])

    def test_ban_button_text_still_only_批量禁用(self):
        for t in A.FORBIDDEN_BUTTON_WORDS + ("批量禁用", "确认禁用", "批量没收", "封号", "解封"):
            with self.assertRaises(A.FatalStop):
                self.rv().click_button(None, "", t)

    def test_happy_path_counts_split_not_kill(self):
        rows = [R("1152...46875")]
        log = []
        dlg = BanDlg(log)
        after = [Row(uid=r.uid, order_no=r.order_no, amount=r.amount, acct_status="禁用") for r in rows]
        with tempfile.TemporaryDirectory() as tmp:
            rv = ban_reviewer(tmp, log, after, rows)
            rv.cfg["split_withdraw_ban_rule"] = dict(SPLIT_ON)
            res = A.SiteResult("gd7-000000")
            ok = rv.kill_channel_ban(BanFakePage(dlg, 1), "gd7-000000", rows, res)
        self.assertEqual(ok, {"1152...46875"})
        self.assertEqual((res.banned, res.banned_split), (0, 1))
        self.assertLess(log.index("click:批量禁用"), log.index("click:确认禁用"))
        self.assertFalse(any(w in x for x in log for w in ("没收", "封号", "通过", "重置", "解封", "启用")))

    def test_mixed_counts_each_kind(self):
        rows = [R("11111111111", channel="23858"), R("22222222222")]
        log = []
        dlg = BanDlg(log, uids="11111111111\n22222222222", count=2)
        after = [Row(uid=r.uid, order_no=r.order_no, amount=r.amount, acct_status="禁用") for r in rows]
        with tempfile.TemporaryDirectory() as tmp:
            rv = ban_reviewer(tmp, log, after, rows)
            rv.cfg["split_withdraw_ban_rule"] = dict(SPLIT_ON)
            res = A.SiteResult("og7-000000")
            rv.kill_channel_ban(BanFakePage(dlg, 1), "og7-000000", rows, res)
        self.assertEqual((res.banned, res.banned_split), (1, 1))

    def test_non_hit_rows_never_ticked(self):
        rows = [R("33333333333", total_withdraw=D(0)), R("44444444444", acct_status="禁用")]
        log = []
        dlg = BanDlg(log)
        with tempfile.TemporaryDirectory() as tmp:
            rv = ban_reviewer(tmp, log, [], rows)
            res = A.SiteResult("gd7-000000")
            ok = rv.kill_channel_ban(BanFakePage(dlg, 1), "gd7-000000", rows, res)
        self.assertEqual(ok, set())
        self.assertFalse([x for x in log if x.startswith("tick:")])
        self.assertNotIn("click:批量禁用", log)


class TestReportAndConfig(unittest.TestCase):
    def test_report_separates_split_from_kill(self):
        out = A.format_report(1, datetime(2026, 12, 12, 3, 0), datetime(2026, 12, 12, 3, 5),
                              [A.SiteResult("gd7-000000", rejected=2, banned_split=2),
                               A.SiteResult("og7-000000", rejected=1, banned=1)])
        self.assertIn("gd7", out)
        self.assertIn("分笔4倍禁用 2 个号", out)
        self.assertIn("渠道黑名单禁用 1 个号", out)
        self.assertIn("，渠道黑名单禁用 1 个号，分笔4倍禁用 2 个号", out)       # 合计行：两类分开写
        out0 = A.format_report(1, datetime(2026, 12, 12, 3, 0), datetime(2026, 12, 12, 3, 5), [A.SiteResult("gd7-000000", rejected=2)])
        self.assertNotIn("分笔4倍", out0)
        self.assertFalse(A.SiteResult("x", banned_split=1).is_zero())

    def test_merge_first_carries_banned_split(self):
        first, second = A.SiteResult("gd7-000000", rejected=1, banned_split=2), A.SiteResult("gd7-000000")
        A.Reviewer._merge_first(first, second)
        self.assertEqual(second.banned_split, 2)
        self.assertIn("分笔4倍禁用 2 个号", second.notes[0])

    def test_example_config_has_rule_with_spec_values(self):
        with open(os.path.join(HERE, "config.example.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        s = cfg["split_withdraw_ban_rule"]
        self.assertEqual((s["enabled"], s["min_recharge"], s["max_recharge"], s["multiple"]), (True, 30, 200, 4))
        self.assertEqual(rules.split_rule_setting(s), (D(30), D(200), D(4)))
        merged = A.load_config(None)
        self.assertEqual(rules.split_rule_setting(merged.get("split_withdraw_ban_rule")), (D(30), D(200), D(4)))

    def test_old_config_without_key_still_on(self):
        self.assertEqual(rules.split_rule_setting({}), (D(30), D(200), D(4)))
        self.assertEqual(A.Reviewer(dict(A.load_config(None), **{}), None, True).split_cfg().get("enabled"), True)

    def test_docs_and_version(self):
        if not os.path.exists(os.path.join(HERE, "version.txt")):
            self.skipTest("盒子版目录没有 version.txt / 使用说明.txt（只有一键升级版才有）")
        with open(os.path.join(HERE, "version.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "20261212b")   # 20261212b：黑名单扩到 8 站 18 渠道（20261212a 规则不变）
        with open(os.path.join(HERE, "使用说明.txt"), encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("split_withdraw_ban_rule", txt)
        self.assertIn("20261212a", txt)

    def test_no_forbidden_buttons_added(self):
        with open(os.path.join(HERE, "apex_review.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(A.BAN_BUTTON_TEXT, "批量禁用")
        self.assertEqual(A.BAN_CONFIRM_BUTTON_TEXT, "确认禁用")
        for w in ("批量没收", "批量解封", "批量重置", "批量启用", "确认没收", "确认封号"):
            self.assertNotIn(f'"{w}"', src)


if __name__ == "__main__":
    unittest.main()
