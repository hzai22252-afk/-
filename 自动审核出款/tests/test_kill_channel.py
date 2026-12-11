# -*- coding: utf-8 -*-
"""2026-12-09 站点+渠道黑名单（kill_channel_rule）：立即 批量禁用 + 批量拒绝 2.00（假页面，不开浏览器）。"""
import copy
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import apex_review as A
import rules
from rules import LEAVE, PASS, REJECT, Decision, Row, judge_row, judge_site

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KCFG = {"enabled": True, "channels": {"og7": ["23858", "15795"], "n7": ["11722"], "m7": ["7850"], "r9": ["14993"]},
        "reject_multiplier": 2.0}
SITES = {"og7": "og7-000000", "n7": "n7-000000", "m7": "m7-000000", "r9": "r9-000000"}
HITS = [("og7", "23858"), ("og7", "15795"), ("n7", "11722"), ("m7", "7850"), ("r9", "14993")]


def R(uid="11111111111", channel="7", **kw):
    base = dict(uid=uid, order_no="o" + uid, acct_status="启用", user_type="老用户", amount=D(50), balance_after=D(0),
                deposit_today=D(20), deposit_count=D(1), bet_today=D(100), total_deposit=D(500), total_withdraw=D(0),
                ip=D(1), device=D(1), cpf=D(1), status="待审核", channel=channel)
    base.update(kw)
    return Row(**base)


class TestConfigFile(unittest.TestCase):
    def test_config_json_has_rule_and_keeps_switches(self):
        cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
        k = cfg["kill_channel_rule"]
        self.assertIs(k["enabled"], True)
        self.assertEqual(k["reject_multiplier"], 2.0)
        self.assertEqual(rules.kill_channel_map(k), FULL)   # 内置名单（20261212b：8 站 18 渠道），和本地 config.json 取并集
        self.assertIn("_说明", k)
        merged = A.load_config(os.path.join(HERE, "config.json"))      # 和 example 合并后也认得
        self.assertTrue(rules.kill_channel_map(merged["kill_channel_rule"]))


class TestKillRule(unittest.TestCase):
    def test_each_site_channel_hit_gives_ban_reject(self):
        for code, ch in HITS:
            for site in (SITES[code], code, SITES[code].upper()):
                d = judge_row(R(channel=ch), site=site, kill_cfg=KCFG)
                self.assertEqual((d.verdict, d.code, d.action), (REJECT, rules.KILL_CODE_BAN_REJECT, rules.ACTION_BAN_REJECT), (site, ch))
                self.assertEqual(d.multiplier, D("2.00"))

    def test_ignores_amount_user_type_ratio_assoc(self):
        # 2026-12-12 网红最高优先级：网红即使在黑名单渠道也一律留（见 TestInfluencerTopPriority）
        for extra in (dict(amount=D(5000)), dict(user_type="?"), dict(balance_after=D(999)),
                      dict(deposit_today=D(70), deposit_count=D(2)), dict(ip=D(30), device=D(9)), dict(amount=None),
                      dict(total_withdraw=D(99999)), dict(bet_today=None)):
            d = judge_row(R(channel="11722", **extra), site="n7-000000", kill_cfg=KCFG)
            self.assertEqual(d.code, rules.KILL_CODE_BAN_REJECT, extra)

    def test_not_in_list_untouched(self):
        cases = [("og7-000000", "7850"), ("n7-000000", "23858"), ("m7-000000", "78500"), ("m7-000000", "785"),
                 ("gd7-000000", "23858"), ("og7-000000", ""), ("og7-000000", "-"), ("og7-000000", "23858 x")]
        for site, ch in cases:
            row = R(channel=ch)
            self.assertEqual(judge_row(row, site=site, kill_cfg=KCFG), judge_row(row, site=site), (site, ch))
            self.assertFalse(rules.is_kill_channel(row, site, KCFG))
            self.assertNotEqual(judge_row(row, site=site, kill_cfg=KCFG).action, rules.ACTION_BAN_REJECT)

    def test_spaces_match(self):
        for ch in (" 23858", "23858 ", "\t23858\n", "\u00a023858\u3000"):
            d = judge_row(R(channel=ch), site="og7-000000", kill_cfg=KCFG)
            self.assertEqual(d.code, rules.KILL_CODE_BAN_REJECT, repr(ch))
        cfg = copy.deepcopy(KCFG)
        cfg["channels"]["og7"] = [" 23858 "]
        cfg["channels"]["OG7 "] = cfg["channels"].pop("og7")
        self.assertEqual(judge_row(R(channel="23858"), site="og7-000000", kill_cfg=cfg).code, rules.KILL_CODE_BAN_REJECT)

    def test_already_disabled_reject_only(self):
        d = judge_row(R(channel="7850", acct_status="禁用"), site="m7-000000", kill_cfg=KCFG)
        self.assertEqual((d.verdict, d.code, d.action), (REJECT, rules.KILL_CODE_REJECT_DISABLED, ""))
        self.assertEqual(d.multiplier, D("2.00"))

    def test_disabled_switch_off(self):
        for cfg in (dict(KCFG, enabled=False), dict(KCFG, enabled="true"), {k: v for k, v in KCFG.items() if k != "enabled"}, {}, None):
            for code, ch in HITS:
                d = judge_row(R(channel=ch), site=SITES[code], kill_cfg=cfg)
                self.assertNotEqual(d.action, rules.ACTION_BAN_REJECT, (cfg, code))
                self.assertFalse(d.code.startswith("KILL_"))
        # 关掉后 r9 14993 回到旧规则：只留不动
        d = judge_row(R(channel="14993"), site="r9-000000", kill_cfg=dict(KCFG, enabled=False))
        self.assertEqual((d.verdict, d.code), (LEAVE, "R9_CH_14993_PENDING_BAN"))

    def test_channel_column_missing_on_kill_site_leaves(self):
        d = judge_row(R(channel=None), site="og7-000000", kill_cfg=KCFG)
        self.assertEqual((d.verdict, d.code), (LEAVE, rules.KILL_CODE_UNREADABLE))
        d2 = judge_row(R(channel=None), site="gd7-000000", kill_cfg=KCFG)        # 不在名单的站：照旧
        self.assertEqual(d2, judge_row(R(channel=None), site="gd7-000000"))

    def test_judge_site_passes_cfg(self):
        ds = judge_site([R("1", "23858"), R("2", "1")], site="og7-000000", kill_cfg=KCFG)
        self.assertEqual([d.code for d in ds][0], rules.KILL_CODE_BAN_REJECT)
        self.assertFalse(ds[1].code.startswith("KILL_"))


# ---------------------------------------------------------------- review_site 接线
class TestReviewSiteWiring(unittest.TestCase):
    def run_site(self, site, rows, kcfg=KCFG, dry_run=False, ban_ok=None):
        cfg = A.load_config(None)
        if kcfg is not None:
            cfg["kill_channel_rule"] = kcfg
        with tempfile.TemporaryDirectory() as tmp:
            cfg["log_dir"] = tmp
            with open(os.path.join(tmp, "r9-ban-calib-20261208-000000.json"), "w") as f:
                f.write("{}")
            rv = A.Reviewer(cfg, None, dry_run)
            rv.read_site = lambda s: (None, rows, len(rows))
            bans, batches, calib = [], [], []

            def fake_ban(page, s, rs, res):
                bans.append([r.uid for r in rs])
                ok = {r.uid for r in rs} if ban_ok is None else set(ban_ok)
                res.banned += len(ok)
                return ok
            rv.kill_channel_ban = fake_ban
            rv.ban_calibrate = lambda page, s, rs, res: calib.append(1)
            rv.submit_batch = lambda page, s, kind, rs, res: batches.append((kind, [r.uid for r in rs]))
            res = rv.review_site(site)
        return res, bans, batches, calib

    def test_hits_go_to_ban_then_reject(self):
        for code, ch in HITS:
            rows = [R("11111111111", ch), R("22222222222", "7")]
            res, bans, batches, calib = self.run_site(SITES[code], rows)
            self.assertEqual(bans, [["11111111111"]], code)
            self.assertIn(("reject", ["11111111111"]), batches, code)
            self.assertNotIn("11111111111", sum((u for k, u in batches if k == "approve"), []))
            self.assertEqual(calib, [])

    def test_order_ban_before_reject(self):
        rows = [R("11111111111", "23858"), R("33333333333", "7", acct_status="禁用")]
        res, bans, batches, _ = self.run_site("og7-000000", rows)
        self.assertEqual(batches[0], ("reject", ["11111111111", "33333333333"]))   # 一次批量拒绝里一起驳

    def test_uid_dedup(self):
        rows = [R("11111111111", "23858", order_no="a1"), R("11111111111", "15795", order_no="a2", amount=D(30)),
                R("22222222222", "23858")]
        res, bans, batches, _ = self.run_site("og7-000000", rows)
        self.assertEqual(bans, [["11111111111", "11111111111", "22222222222"]])   # 接线把单都交过去，去重在 kill_channel_ban
        self.assertEqual(batches[0], ("reject", ["11111111111", "11111111111", "22222222222"]))  # 两单都驳

    def test_disabled_account_only_rejected(self):
        rows = [R("11111111111", "7850", acct_status="禁用")]
        res, bans, batches, _ = self.run_site("m7-000000", rows)
        self.assertEqual(bans, [])
        self.assertEqual(batches, [("reject", ["11111111111"])])

    def test_not_listed_untouched(self):
        rows = [R("11111111111", "23858")]
        res, bans, batches, _ = self.run_site("n7-000000", rows)
        self.assertEqual(bans, [])
        self.assertEqual(res.table[0][1].code, judge_row(rows[0], site="n7-000000").code)

    def test_switch_off_no_ban(self):
        rows = [R("11111111111", "23858")]
        for k in (dict(KCFG, enabled=False), {"enabled": False}):
            # 2026-12-10：config.example.json 现在也带 kill_channel_rule（enabled=true），load_config(None) 不再等于「没配」；
            # 要关整条规则必须明确写 enabled=false
            res, bans, batches, _ = self.run_site("og7-000000", rows, kcfg=k)
            self.assertEqual(bans, [])
            self.assertFalse(res.table[0][1].code.startswith("KILL_"))

    def test_ban_failed_leaves_not_rejected(self):
        rows = [R("11111111111", "23858"), R("22222222222", "23858")]
        res, bans, batches, _ = self.run_site("og7-000000", rows, ban_ok=["22222222222"])
        self.assertEqual(batches, [("reject", ["22222222222"])])
        d1 = dict((r.uid, d) for r, d in res.table)["11111111111"]
        self.assertEqual((d1.verdict, d1.code), (LEAVE, "KILL_CHANNEL_BAN_NOT_DONE"))
        self.assertEqual(res.left, 1)
        self.assertEqual(res.banned, 1)

    def test_dry_run_never_bans(self):
        rows = [R("11111111111", "23858")]
        res, bans, batches, _ = self.run_site("og7-000000", rows, dry_run=True)
        self.assertEqual((bans, batches), ([], []))
        self.assertEqual(res.rejected, 1)


# ---------------------------------------------------------------- kill_channel_ban 弹窗核对（假页面）
class Loc:
    def __init__(self, texts=None, n=1, log=None, name="", value=""):
        self.texts, self.n, self.log, self.name, self.value = texts or [], n, log, name, value
    def count(self): return self.n
    @property
    def first(self): return self
    def nth(self, i): return self
    def wait_for(self, **kw): pass
    def all_inner_texts(self): return self.texts
    def input_value(self): return self.value
    def locator(self, sel): return self
    def click(self, **kw): self.log.append("click:" + self.name)


class BanDlg:
    def __init__(self, log, title="批量禁用", count=1, uids="11529215046087946875", remark="", buttons=("取消", "确认禁用"), body_extra=""):
        self.log, self.title, self.count_, self.uids, self.remark, self.buttons, self.body_extra = log, title, count, uids, remark, buttons, body_extra
    def wait_for(self, **kw): pass
    def locator(self, sel, has_text=None):
        if "title" in sel:
            return Loc([self.title, self.title])
        if "body" in sel:
            return Loc([f"UID\n用户数量：{self.count_}\n备注\n0 / 500{self.body_extra}"])
        if has_text == "UID":
            return Loc(value=self.uids)
        if has_text == "备注":
            return Loc(value=self.remark)
        raise AssertionError(sel)
    def get_by_role(self, role, name, exact):
        return Loc(n=1 if name in self.buttons else 0, log=self.log, name=name)


class DlgLoc(Loc):
    def __init__(self, dlg, n=1): super().__init__(n=n); self.dlg = dlg
    @property
    def first(self): return self.dlg
    def nth(self, i): return self.dlg


class BanFakePage:
    def __init__(self, dlg, n=1): self.dlg, self.n = dlg, n
    def locator(self, sel): return DlgLoc(self.dlg, self.n)


def ban_reviewer(tmp, log, after_rows, site_rows):
    cfg = A.load_config(None)
    cfg["log_dir"] = tmp
    cfg["kill_channel_rule"] = KCFG
    rv = A.Reviewer(cfg, None, False)
    st = {"ticked": []}
    rv.assert_no_dialog = lambda page: None
    rv.check_fatal = lambda page: None
    rv.uncheck_all = lambda page: (log.append("uncheck"), st.__setitem__("ticked", []))
    rv.check_row = lambda page, key: (log.append("tick:" + key), st["ticked"].append(key)) and True or True
    rv.checked_keys = lambda page: list(st["ticked"])
    rv._click_ban_button = lambda page, site, rs: (A.Reviewer._click_ban_guard_only(rv, site, rs), log.append("click:批量禁用"))
    rv._cancel_ban_dialog = lambda page: (log.append("CANCEL"), "取消")[1]
    rv._dialog_open = lambda page: False
    rv.query = lambda page: log.append("query")
    rv.read_page_rows = lambda page: ([], after_rows, {})
    return rv


def _guard_only(self, site, rows_):
    """只跑 _click_ban_button 里的规则核对（不碰页面）。"""
    class _P:
        def locator(self, sel):
            class _L:
                def filter(self, has_text=None): return self
                def count(self): return 1
                @property
                def first(self): return self
                def inner_text(self): return "批量禁用"
                def is_disabled(self): return False
                def click(self, **kw): pass
            return _L()
    A.Reviewer._click_ban_button(self, _P(), site, rows_)


A.Reviewer._click_ban_guard_only = _guard_only


class TestKillBanDialog(unittest.TestCase):
    def go(self, dlg_kw=None, rows=None, after_status="禁用", n_dialogs=1, site="r9-000000"):
        rows = rows or [R("1152...46875", "14993")]
        log = []
        dlg = BanDlg(log, **(dlg_kw or {}))
        after = [Row(uid=r.uid, order_no=r.order_no, amount=r.amount, acct_status=after_status) for r in rows]
        with tempfile.TemporaryDirectory() as tmp:
            rv = ban_reviewer(tmp, log, after, rows)
            res = A.SiteResult(site)
            err, ok = None, None
            try:
                ok = rv.kill_channel_ban(BanFakePage(dlg, n_dialogs), site, rows, res)
            except A.FatalStop as e:
                err = e
            files = os.listdir(tmp)
        return ok, res, log, err, files

    def test_happy_path_abbreviated_uid(self):
        ok, res, log, err, files = self.go()
        self.assertIsNone(err)
        self.assertEqual(ok, {"1152...46875"})
        self.assertEqual(res.banned, 1)
        self.assertIn("click:确认禁用", log)
        self.assertNotIn("CANCEL", log)
        self.assertLess(log.index("click:批量禁用"), log.index("click:确认禁用"))
        self.assertLess(log.index("click:确认禁用"), log.index("query"))
        self.assertTrue(any(f.startswith("killch-ban-2") for f in files))
        self.assertFalse(any(w in x for x in log for w in ("没收", "封号", "通过", "重置", "解封")))

    def test_dedup_by_uid_ticks_once(self):
        rows = [R("22222222222", "23858", order_no="a1"), R("22222222222", "15795", order_no="a2"), R("33333333333", "23858")]
        ok, res, log, err, _ = self.go(dict(count=2, uids="22222222222\n33333333333"), rows=rows, site="og7-000000")
        self.assertIsNone(err)
        self.assertEqual([x for x in log if x.startswith("tick:")], ["tick:" + rows[0].key, "tick:" + rows[2].key])
        self.assertEqual(ok, {"22222222222", "33333333333"})

    def test_count_mismatch_cancels(self):
        ok, res, log, err, files = self.go(dict(count=2))
        self.assertEqual(ok, set())
        self.assertIn("CANCEL", log)
        self.assertNotIn("click:确认禁用", log)
        self.assertTrue(res.notes and any(f.startswith("killch-ban-skip-") for f in files))

    def test_uid_box_mismatch_cancels(self):
        for uids in ("11529215046087900000", "", "11529215046087946875,99999999999"):
            ok, res, log, err, _ = self.go(dict(uids=uids))
            self.assertEqual(ok, set(), uids)
            self.assertNotIn("click:确认禁用", log)

    def test_wrong_title_stops(self):
        for t in ("批量没收", "封号", "批量通过"):
            ok, res, log, err, _ = self.go(dict(title=t))
            self.assertIsInstance(err, A.FatalStop, t)
            self.assertIn("CANCEL", log)
            self.assertNotIn("click:确认禁用", log)

    def test_forbidden_words_in_body_stop(self):
        ok, res, log, err, _ = self.go(dict(body_extra="\n同时没收余额"))
        self.assertIsInstance(err, A.FatalStop)
        self.assertNotIn("click:确认禁用", log)

    def test_two_dialogs_stop(self):
        ok, res, log, err, _ = self.go(n_dialogs=2)
        self.assertIsInstance(err, A.FatalStop)
        self.assertNotIn("click:确认禁用", log)

    def test_remark_not_empty_cancels(self):
        ok, res, log, err, _ = self.go(dict(remark="x"))
        self.assertEqual(ok, set())
        self.assertNotIn("click:确认禁用", log)

    def test_no_unique_confirm_button_cancels(self):
        ok, res, log, err, _ = self.go(dict(buttons=("取消", "确定")))
        self.assertEqual(ok, set())
        self.assertNotIn("click:确定", log)

    def test_status_not_disabled_after_is_reported(self):
        ok, res, log, err, _ = self.go(after_status="启用")
        self.assertEqual(ok, set())
        self.assertEqual(res.banned, 0)
        self.assertIn("click:确认禁用", log)
        self.assertTrue(any("还不是禁用" in n for n in res.notes))

    def test_already_disabled_rows_never_ticked(self):
        rows = [R("44444444444", "7850", acct_status="禁用")]
        ok, res, log, err, _ = self.go(rows=rows, site="m7-000000")
        self.assertEqual(ok, set())
        self.assertNotIn("click:批量禁用", log)


class TestBanGuardAndHelpers(unittest.TestCase):
    def rv(self, kcfg=KCFG):
        cfg = A.load_config(None)
        if kcfg is not None:
            cfg["kill_channel_rule"] = kcfg
        return A.Reviewer(cfg, None, False)

    def test_guard_allows_kill_rows_on_any_listed_site(self):
        for code, ch in HITS:
            _guard_only(self.rv(), SITES[code], [R("1", ch)])

    def test_guard_refuses_others(self):
        with self.assertRaises(A.FatalStop):
            _guard_only(self.rv(), "og7-000000", [R("1", "23858"), R("2", "7")])
        with self.assertRaises(A.FatalStop):
            _guard_only(self.rv(), "og7-000000", [R("1", "23858", acct_status="禁用")])
        with self.assertRaises(A.FatalStop):
            _guard_only(self.rv(dict(KCFG, enabled=False)), "og7-000000", [R("1", "23858")])
        with self.assertRaises(A.FatalStop):
            _guard_only(self.rv(), "gd7-000000", [R("1", "23858")])
        with self.assertRaises(A.FatalStop):
            _guard_only(self.rv(), "og7-000000", [])

    def test_general_click_button_still_forbids_ban(self):
        for t in ("批量禁用", "确认禁用", "批量没收", "封号"):
            with self.assertRaises(A.FatalStop):
                self.rv().click_button(None, "", t)

    def test_uid_matches_shown(self):
        f = "11529215046087946875"
        self.assertTrue(A.uid_matches_shown(f, "1152...46875"))
        self.assertTrue(A.uid_matches_shown(f, "1152…46875"))
        self.assertTrue(A.uid_matches_shown(f, f))
        self.assertFalse(A.uid_matches_shown(f, "1152...46876"))
        self.assertFalse(A.uid_matches_shown(f, "11529215046087946876"))
        self.assertFalse(A.uid_matches_shown("", "1152...46875"))

    def test_report_shows_banned(self):
        from datetime import datetime
        out = A.format_report(1, datetime(2026, 12, 9, 3, 0), datetime(2026, 12, 9, 3, 5),
                              [A.SiteResult("og7-000000", rejected=2, banned=1)])
        self.assertIn("渠道黑名单禁用 1 个号", out)
        out0 = A.format_report(1, datetime(2026, 12, 9, 3, 0), datetime(2026, 12, 9, 3, 5), [A.SiteResult("og7-000000", rejected=2)])
        self.assertNotIn("黑名单", out0)


# ---------------------------------------------------------------- 2026-12-10：9n 渠道 26331 内置名单
OLD_CFG = {"enabled": True, "channels": {"og7": ["23858", "15795"], "n7": ["11722"], "m7": ["7850"], "r9": ["14993"]}}
FULL = {"og7": ("23858", "15795", "21302", "25058", "21281"), "n7": ("11722", "8692"),
        "m7": ("7850", "4075", "11509"), "r9": ("14993",), "87b": ("176", "9"),
        "u9": ("6256", "688", "2038"), "td7": ("2377",), "9n": ("26331",)}   # 20261212b：8 站 18 渠道


class TestBuiltin9n26331(unittest.TestCase):
    def test_builtin_list(self):
        self.assertEqual(rules.BUILTIN_KILL_CHANNELS, FULL)

    def test_old_config_without_9n_still_hits_9n(self):
        # 一键升级不覆盖用户的 config.json：老配置里没有 9n，代码里的内置名单补上
        self.assertEqual(rules.kill_channel_map(OLD_CFG), FULL)
        d = judge_row(R(channel="26331"), site="9n-3hn2k", kill_cfg=OLD_CFG)
        self.assertEqual((d.verdict, d.code, d.action, d.multiplier), (REJECT, rules.KILL_CODE_BAN_REJECT, rules.ACTION_BAN_REJECT, D("2.00")))

    def test_example_config_turns_rule_on_for_config_without_key(self):
        ex = json.load(open(os.path.join(HERE, "config.example.json"), encoding="utf-8"))
        self.assertIs(ex["kill_channel_rule"]["enabled"], True)
        self.assertEqual(ex["kill_channel_rule"]["channels"]["9n"], ["26331"])
        merged = A.load_config(None)                      # 只有 example
        self.assertEqual(rules.kill_channel_map(merged.get("kill_channel_rule")), FULL)
        with tempfile.TemporaryDirectory() as tmp:        # 用户 config.json 完全没有 kill_channel_rule
            p = os.path.join(tmp, "config.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"dry_run": True}, f)
            self.assertEqual(rules.kill_channel_map(A.load_config(p).get("kill_channel_rule")), FULL)
            with open(p, "w", encoding="utf-8") as f:     # 用户老配置：开着，但没有 9n
                json.dump({"kill_channel_rule": OLD_CFG}, f)
            self.assertEqual(rules.kill_channel_map(A.load_config(p).get("kill_channel_rule")), FULL)
            with open(p, "w", encoding="utf-8") as f:     # 用户明确关掉
                json.dump({"kill_channel_rule": {"enabled": False}}, f)
            self.assertEqual(rules.kill_channel_map(A.load_config(p).get("kill_channel_rule")), {})

    def test_9n_26331_disabled_account_reject_only(self):
        d = judge_row(R(channel="26331", acct_status="禁用"), site="9n-3hn2k", kill_cfg=OLD_CFG)
        self.assertEqual((d.verdict, d.code), (REJECT, rules.KILL_CODE_REJECT_DISABLED))
        self.assertNotEqual(d.action, rules.ACTION_BAN_REJECT)

    def test_9n_exact_match_only(self):
        for site, ch in (("9n-3hn2k", "2633"), ("9n-3hn2k", "263310"), ("9n-3hn2k", "23858"), ("9nn-000000", "26331"),
                         ("og7-000000", "26331"), ("x7-000000", "26331")):
            d = judge_row(R(channel=ch), site=site, kill_cfg=OLD_CFG)
            self.assertFalse(d.code.startswith("KILL_"), (site, ch))
        for site in ("9N-3HN2K", "9n"):
            self.assertEqual(judge_row(R(channel=" 26331 "), site=site, kill_cfg=OLD_CFG).code, rules.KILL_CODE_BAN_REJECT, site)

    def test_extra_channels_in_config_kept(self):
        cfg = {"enabled": True, "channels": {"9n": ["26331", "55555"], "zz7": ["1"]}}
        m = rules.kill_channel_map(cfg)
        self.assertEqual(m["9n"], ("26331", "55555"))
        self.assertEqual(m["zz7"], ("1",))
        self.assertEqual(m["og7"], ("23858", "15795", "21302", "25058", "21281"))   # 20261212b 内置名单

    def test_enabled_false_turns_builtin_off(self):
        for cfg in (dict(OLD_CFG, enabled=False), {"enabled": False}):
            self.assertEqual(rules.kill_channel_map(cfg), {})
            self.assertFalse(judge_row(R(channel="26331"), site="9n-3hn2k", kill_cfg=cfg).code.startswith("KILL_"))

    def test_review_site_9n_26331_bans_then_rejects(self):
        w = TestReviewSiteWiring()
        rows = [R("11111111111", "26331"), R("22222222222", "7")]
        res, bans, batches, _ = w.run_site("9n-3hn2k", rows, kcfg=OLD_CFG)
        self.assertEqual(bans, [["11111111111"]])
        self.assertIn(("reject", ["11111111111"]), batches)
        self.assertIn(("approve", ["22222222222"]), batches)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- 20261212b：站点+渠道黑名单扩到 8 站 18 渠道
ALL18_20261212B = [(s_, c) for s_, cs in FULL.items() for c in cs]
SITES_20261212B = {"og7": "og7-000000", "n7": "n7-000000", "m7": "m7-000000", "r9": "r9-000000", "87b": "87b-37636e",
                   "u9": "u9-000000", "td7": "td7-000000", "9n": "9n-000000"}
NEAR_MISS_20261212B = ["19", "90", "29", "09", "99", "9.0", "09 ", "1760", "17", "177", "86920", "869", "23770",
                      "237", "20380", "6880", "62560", "40750", "115090", "213020", "250580", "212810"]


class TestBlacklist20261212B(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(len(FULL), 8)
        self.assertEqual(len(ALL18_20261212B), 18)
        self.assertEqual(sum(len(v) for v in rules.BUILTIN_KILL_CHANNELS.values()), 18)

    def test_example_config_lists_all_18(self):
        ex = json.load(open(os.path.join(HERE, "config.example.json"), encoding="utf-8"))
        self.assertEqual({k: tuple(v) for k, v in ex["kill_channel_rule"]["channels"].items()}, FULL)

    def test_old_user_config_gets_all_18_from_builtin(self):
        # 一键升级不覆盖用户 config.json：老配置只有原来 5 个渠道，代码内置名单补齐 18 个
        self.assertEqual(rules.kill_channel_map(OLD_CFG), FULL)
        with tempfile.TemporaryDirectory() as tmp:
            pth = os.path.join(tmp, "config.json")
            with open(pth, "w", encoding="utf-8") as f:
                json.dump({"kill_channel_rule": OLD_CFG}, f)
            self.assertEqual(rules.kill_channel_map(A.load_config(pth).get("kill_channel_rule")), FULL)

    def test_all_18_hit_ban_reject_2_regardless_of_amount_and_type(self):
        for code, ch in ALL18_20261212B:
            for site in (SITES_20261212B[code], code, SITES_20261212B[code].upper(), " " + code.upper() + "-000000"):
                for extra in ({}, dict(amount=D(5000)), dict(user_type="新用户"), dict(amount=D(1))):
                    d = judge_row(R(channel=ch, **extra), site=site, kill_cfg=OLD_CFG)
                    self.assertEqual((d.verdict, d.code, d.action), (REJECT, rules.KILL_CODE_BAN_REJECT, rules.ACTION_BAN_REJECT),
                                     (site, ch, extra))
                    self.assertEqual(d.multiplier, D("2.00"))

    def test_all_18_disabled_account_reject_only(self):
        for code, ch in ALL18_20261212B:
            d = judge_row(R(channel=ch, acct_status="禁用"), site=SITES_20261212B[code], kill_cfg=OLD_CFG)
            self.assertEqual((d.verdict, d.code), (REJECT, rules.KILL_CODE_REJECT_DISABLED), (code, ch))

    def test_87b_9_exact_not_19_90_29(self):
        for ch in ("19", "90", "29", "09", "99", "9.0", "39", "91", "9 0", "9x"):
            self.assertFalse(rules.is_kill_channel(R(channel=ch), "87b-37636e", OLD_CFG), ch)
            self.assertNotEqual(judge_row(R(channel=ch), site="87b-37636e", kill_cfg=OLD_CFG).code, rules.KILL_CODE_BAN_REJECT, ch)
        for ch in ("9", " 9", "9 ", "\t9\n", "\u00a09\u3000", 9, "176", " 176 "):
            self.assertTrue(rules.is_kill_channel(R(channel=ch), "87b-37636e", OLD_CFG), repr(ch))
            self.assertTrue(rules.is_kill_channel(R(channel=ch), "87B-37636E", OLD_CFG), repr(ch))

    def test_channel_on_wrong_site_or_near_miss_not_hit(self):
        for code, ch in ALL18_20261212B:
            for other in FULL:
                if ch not in FULL[other]:
                    self.assertFalse(rules.is_kill_channel(R(channel=ch), SITES_20261212B[other], OLD_CFG), (other, ch))
            self.assertFalse(rules.is_kill_channel(R(channel=ch), "gd7-000000", OLD_CFG), ch)
        for site in SITES_20261212B.values():
            for ch in NEAR_MISS_20261212B:
                if ch.strip() not in FULL.get(rules.site_code(site), ()):
                    self.assertFalse(rules.is_kill_channel(R(channel=ch), site, OLD_CFG), (site, ch))

    def test_site_code_exact_not_prefix(self):
        for site in ("u99-x", "td77-x", "87bb-x", "9n7-x", "og77-x", "n77-x", "m77-x", "r99-x", "87-x", "u-x"):
            for ch in ("9", "176", "2377", "6256", "26331", "23858", "8692", "14993"):
                self.assertFalse(rules.is_kill_channel(R(channel=ch), site, OLD_CFG), (site, ch))

    def test_enabled_false_turns_all_off(self):
        for code, ch in ALL18_20261212B:
            self.assertFalse(rules.is_kill_channel(R(channel=ch), SITES_20261212B[code], {"enabled": False}), (code, ch))

    def test_version_is_20261212b(self):
        self.assertEqual(open(os.path.join(HERE, "version.txt"), encoding="utf-8").read().strip(), "20261212b")


# ---------------------------------------------------------------- 2026-12-12 网红最高优先级：用户类型或备注含「网红」一律不动
class TestInfluencerTopPriority(unittest.TestCase):
    INFL = [dict(user_type="网红"), dict(user_type="老用户网红"), dict(remark="网红"), dict(remark="备注：网红号"),
            dict(user_type="老用户", remark="网红")]

    def _leave(self, d, msg=None):
        self.assertEqual((d.verdict, d.code, d.action), (LEAVE, "LEAVE_INFLUENCER", ""), msg)

    def test_is_influencer_checks_user_type_and_remark(self):
        for kw in self.INFL:
            self.assertTrue(rules.is_influencer(R(**kw)), kw)
        for kw in ({}, dict(remark="自动出款开关关闭"), dict(user_type="新用户", remark="同注册IP人数达到上限")):
            self.assertFalse(rules.is_influencer(R(**kw)), kw)

    def test_influencer_in_all_18_blacklist_channels_left_untouched(self):
        for code, ch in ALL18_20261212B:
            site = SITES_20261212B[code]
            for kw in self.INFL:
                for st in ("启用", "禁用"):
                    self._leave(judge_row(R(channel=ch, acct_status=st, **kw), site=site, kill_cfg=OLD_CFG), (code, ch, kw, st))
                    row = R(channel=ch, acct_status=st, **kw)
                    self.assertFalse(rules.is_ban_target(row, site, OLD_CFG), (code, ch, kw))
                    self.assertEqual(rules.ban_kind(row, site, OLD_CFG), "")

    def test_influencer_beats_tenx_split_disabled_350_netloss(self):
        cases = [dict(total_deposit=D(10), amount=D(500)),
                 dict(total_deposit=D(100), total_withdraw=D(50), amount=D(400)),
                 dict(acct_status="禁用"),
                 dict(amount=D(1000)),
                 dict(total_deposit=D(1000), amount=D(300), balance_after=D(0), total_withdraw=D(0))]
        for kw in self.INFL:
            for c in cases:
                cc = dict(c); cc.update(kw)
                self._leave(judge_row(R(**cc), site="gd7-000000", kill_cfg=OLD_CFG), (kw, c))
                self._leave(judge_row(R(channel="14993", **cc), site="r9-000000", ban_reject_enabled=True, kill_cfg=OLD_CFG))

    def test_non_influencer_blacklist_still_ban_reject(self):
        for code, ch in ALL18_20261212B:
            d = judge_row(R(channel=ch, remark="自动出款开关关闭"), site=SITES_20261212B[code], kill_cfg=OLD_CFG)
            self.assertEqual(d.code, rules.KILL_CODE_BAN_REJECT, (code, ch))

    def test_remark_column_parsed_optional(self):
        headers = ["", "UID", "账号状态", "用户类型", "提现金额", "提现后余额", "今日充值", "今日充值次数", "今日下注金额",
                   "总充值", "总提现", "同IP数", "同设备数", "同CPF数", "状态", "备注", "平台订单号", "渠道"]
        cells = ["", "11111111111", "启用", "老用户", "50.00", "0", "20", "1", "100", "500", "0", "1", "1", "1",
                 "待审核", " 网红 ", "o1", "23858"]
        cols = json.load(open(os.path.join(HERE, "config.example.json"), encoding="utf-8"))["columns"]
        rows = A.parse_rows(headers, [cells], cols)
        self.assertEqual(rows[0].remark, "网红")
        self.assertTrue(rules.is_influencer(rows[0]))
        h2 = [h for h in headers if h != "备注"]
        c2 = cells[:15] + cells[16:]
        rows2 = A.parse_rows(h2, [c2], cols)
        self.assertEqual(rows2[0].remark, "")
        self.assertFalse(rules.is_influencer(rows2[0]))
        rows3 = A.parse_rows(headers + ["备注"], [cells + ["x"]], cols)
        self.assertEqual(rows3[0].remark, "")

    def test_docs_mention_influencer_top(self):
        txt = open(os.path.join(HERE, "使用说明.txt"), encoding="utf-8-sig").read()
        self.assertIn("备注", txt)
        self.assertIn("最高优先级", txt)
