# -*- coding: utf-8 -*-
"""「站点 + 渠道号 黑名单：立即禁用 + 驳回 2 倍」规则的测试。"""
import json, os, sys, unittest
from datetime import datetime
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ban_rules as BR
import apex_ban as B
from ban_rules import Order as O

CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
KCFG = CFG["kill_channel_rule"]


def k(**kw):
    """金额、类型、充提比都故意不满足别的规则：这条什么都不看。"""
    base = dict(uid="1729000111", order_no="o1", status="待审核", acct_status="启用", user_type="老用户", amount=D(9999),
                total_deposit=D(1), total_withdraw=D(0), agent="358", channel="23858")
    base.update(kw)
    return O(**base)


class KillChannel(unittest.TestCase):
    def test_config_shape(self):
        self.assertTrue(KCFG["enabled"])
        self.assertEqual(KCFG["channels"], {"og7": ["23858", "15795"], "n7": ["11722"], "m7": ["7850"], "r9": ["14993"]})
        self.assertEqual(KCFG["reject_multiplier"], 2.0)
        self.assertIn("_说明", KCFG)

    def test_each_site_channel_hits(self):
        for site, chans in KCFG["channels"].items():
            for c in chans:
                got = BR.site_channel_ban_candidates([k(channel=c)], site, "待审核", KCFG)
                self.assertEqual([(g.order.uid, g.tag) for g in got], [("1729000111", "channel_blacklist")], (site, c))
                self.assertIn("渠道黑名单", got[0].detail)

    def test_site_code_case_insensitive(self):
        self.assertEqual(len(BR.site_channel_ban_candidates([k(channel="11722")], "N7", "待审核", KCFG)), 1)

    def test_channel_not_in_list_untouched(self):
        for site, c in (("og7", "11722"), ("n7", "23858"), ("m7", "7851"), ("r9", "7850"), ("og7", "2385"), ("og7", "238580"),
                        ("og7", "0"), ("og7", ""), ("og7", "-")):
            self.assertEqual(BR.site_channel_ban_candidates([k(channel=c)], site, "待审核", KCFG), [], (site, c))

    def test_other_sites_untouched(self):
        for site in ("9n", "x7", "ck7", "og77", ""):
            self.assertEqual(BR.site_channel_ban_candidates([k(channel="23858")], site, "待审核", KCFG), [], site)

    def test_whitespace_around_channel_matches(self):
        for c in (" 23858", "23858 ", "  23858  ", "\u00a023858\u00a0", "\t23858\n"):
            self.assertEqual(len(BR.site_channel_ban_candidates([k(channel=c)], "og7", "待审核", KCFG)), 1, repr(c))

    def test_whitespace_in_config_list_matches(self):
        cfg = {"enabled": True, "channels": {"og7": [" 23858 "]}}
        self.assertEqual(len(BR.site_channel_ban_candidates([k()], "og7", "待审核", cfg)), 1)

    def test_ignores_amount_user_type_ratio(self):
        # 2026-12-12 网红最高优先级：网红即使在黑名单渠道也一律不动（见 InfluencerTopPriority）
        for kw in (dict(amount=D(1)), dict(user_type="新用户"), dict(amount=D(100000), total_withdraw=D(0)),
                   dict(total_deposit=None), dict(agent="0")):
            self.assertEqual(len(BR.site_channel_ban_candidates([k(**kw)], "og7", "待审核", KCFG)), 1, kw)

    def test_already_disabled_not_banned_again(self):
        self.assertEqual(BR.site_channel_ban_candidates([k(acct_status="禁用")], "og7", "待审核", KCFG), [])
        # 但它本人禁用 + 待审核，走驳回
        self.assertEqual([o.uid for o in BR.reject_candidates([k(acct_status="禁用")], "待审核")], ["1729000111"])

    def test_not_pending_ignored(self):
        self.assertEqual(BR.site_channel_ban_candidates([k(status="已通过")], "og7", "待审核", KCFG), [])

    def test_disabled_flag_turns_whole_rule_off(self):
        self.assertEqual(BR.site_channel_ban_candidates([k()], "og7", "待审核", dict(KCFG, enabled=False)), [])

    def test_uid_dedup(self):
        rows = [k(order_no="a"), k(order_no="b"), k(uid="2", order_no="c", channel="15795")]
        got = BR.site_channel_ban_candidates(rows, "og7", "待审核", KCFG)
        self.assertEqual([g.order.uid for g in got], ["1729000111", "2"])
        self.assertEqual(got[0].order.order_no, "a")

    def test_default_list_when_no_channels_key(self):
        self.assertEqual(len(BR.site_channel_ban_candidates([k(channel="14993")], "r9", "待审核", {})), 1)


class Wiring(unittest.TestCase):
    def bot(self, cfg_over=None):
        cfg = json.loads(json.dumps(CFG))
        cfg.update(cfg_over or {})
        b = B.BanBot(cfg, ctx=None, live_reject=True, live_ban=True, calibrate_ban=False, state={})
        b.last_headers = None
        return b

    def test_direct_candidates_by_site_from_sites_txt_name(self):
        b = self.bot()
        rows = [k(uid="1", channel="23858"), k(uid="2", channel="11722")]
        self.assertEqual([d.order.uid for d in b.direct_candidates(rows, B.SiteBan("og7-000000"))], ["1"])
        self.assertEqual([d.order.uid for d in b.direct_candidates(rows, B.SiteBan("n7-000000"))], ["2"])
        self.assertEqual(b.direct_candidates(rows, B.SiteBan("m7-000000")), [])
        self.assertEqual([d.order.uid for d in b.direct_candidates([k(uid="3", channel="14993")], B.SiteBan("r9-000000"))], ["3"])
        self.assertEqual([d.order.uid for d in b.direct_candidates([k(uid="4", channel="7850")], B.SiteBan("M7-3hocp"))], ["4"])

    def test_priority_over_other_direct_rules_and_dedup(self):
        # 同一单既命中规则② 又命中渠道黑名单：只出一次，标成渠道黑名单（报告里能单独看到）
        both = k(uid="9", user_type="新用户", deposit_today=D(50), deposit_count=D(2), total_deposit=D(50),
                 total_withdraw=D(75), channel="23858")
        other = k(uid="8", user_type="新用户", deposit_today=D(50), deposit_count=D(2), total_deposit=D(50),
                  total_withdraw=D(75), channel="5")
        got = self.bot().direct_candidates([both, other], B.SiteBan("og7-000000"))
        self.assertEqual([(g.order.uid, g.tag) for g in got], [("9", "channel_blacklist"), ("8", "new_user")])

    def test_rule_off_in_config(self):
        cfg = json.loads(json.dumps(KCFG)); cfg["enabled"] = False
        b = self.bot({"kill_channel_rule": cfg})
        self.assertEqual(b.direct_candidates([k()], B.SiteBan("og7-000000")), [])

    def test_missing_channel_column_skips_rule_with_note(self):
        b = self.bot()
        b.last_headers = ["UID", "状态", "账号状态"]
        res = B.SiteBan("og7-000000")
        self.assertEqual(b.direct_candidates([k()], res), [])
        self.assertTrue(any("渠道黑名单" in n for n in res.notes))

    def test_report_flags_kill_channel_hits(self):
        r = B.SiteBan("og7-000000")
        r.direct_planned = [BR.DirectBan(k(uid="55", order_no="NO55"), "channel_blacklist", "why")]
        r.direct_banned = [BR.DirectBan(k(uid="66", order_no="NO66", channel="15795"), "channel_blacklist", "why"),
                           BR.DirectBan(k(uid="77", order_no="NO77", channel="1"), "new_user", "x")]
        t0, t1 = datetime(2026, 12, 9, 10, 0), datetime(2026, 12, 9, 10, 5)
        txt = B.format_report(1, t0, t1, [r], True, True, False)
        self.assertIn("渠道黑名单命中", txt)
        self.assertIn("站点 og7，UID 66，单号 NO66，渠道号 15795，原因=渠道黑名单", txt)
        self.assertIn("UID 55", txt)
        kill_block = txt.split("渠道黑名单命中")[1].split("直接禁用")[0]
        self.assertNotIn("UID 77", kill_block)

    def test_multiplier_fixed_2(self):
        # 驳回倍数写死：填 2，只接受显示 2.00（config 里 reject_multiplier 只是说明）
        self.assertEqual(CFG["texts"]["multiplier_accept"], ["2.00"])
        self.assertEqual(CFG["texts"]["multiplier_label"], "追加打码量倍数")


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- 2026-12-10：9n 渠道 26331 内置名单
OLD_CFG = {"enabled": True, "channels": {"og7": ["23858", "15795"], "n7": ["11722"], "m7": ["7850"], "r9": ["14993"]}}
FULL = {"og7": ("23858", "15795", "21302", "25058", "21281"), "n7": ("11722", "8692"),
        "m7": ("7850", "4075", "11509"), "r9": ("14993",), "87b": ("176", "9"),
        "u9": ("6256", "688", "2038"), "td7": ("2377",), "9n": ("26331",)}   # 20261212b：8 站 18 渠道


class Builtin9n26331(unittest.TestCase):
    def test_builtin_list(self):
        self.assertEqual(BR.DEFAULT_KILL_CHANNELS, FULL)

    def test_old_config_without_9n_still_hits_9n(self):
        # 一键升级不覆盖用户的 config.json：老配置里没有 9n，代码里的内置名单补上
        self.assertEqual(BR.kill_channel_map(OLD_CFG), FULL)
        got = BR.site_channel_ban_candidates([k(channel="26331")], B.site_short("9n-3hn2k"), "待审核", OLD_CFG)
        self.assertEqual([(g.order.uid, g.tag) for g in got], [("1729000111", "channel_blacklist")])

    def test_no_kill_rule_key_uses_builtin(self):
        self.assertEqual(BR.kill_channel_map({}), FULL)
        self.assertEqual(BR.kill_channel_map(None), FULL)
        self.assertEqual(len(BR.site_channel_ban_candidates([k(channel="26331")], "9N", "待审核", {})), 1)

    def test_9n_exact_match_only(self):
        for site, ch in (("9n", "2633"), ("9n", "263310"), ("9n", "23858"), ("9nn", "26331"), ("og7", "26331")):
            self.assertEqual(BR.site_channel_ban_candidates([k(channel=ch)], site, "待审核", OLD_CFG), [], (site, ch))
        self.assertEqual(len(BR.site_channel_ban_candidates([k(channel=" 26331 ")], B.site_short("9N-3hn2k"), "待审核", OLD_CFG)), 1)

    def test_enabled_false_turns_builtin_off(self):
        self.assertEqual(BR.site_channel_ban_candidates([k(channel="26331")], "9n", "待审核", {"enabled": False}), [])
        self.assertEqual(BR.site_channel_ban_candidates([k()], "og7", "待审核", dict(OLD_CFG, enabled=False)), [])

    def test_extra_channels_in_config_kept(self):
        m = BR.kill_channel_map({"channels": {"9n": ["26331", "55555"], "zz7": ["1"]}})
        self.assertEqual(m["9n"], ("26331", "55555"))
        self.assertEqual(m["zz7"], ("1",))
        self.assertEqual(m["r9"], ("14993",))

    def test_wiring_direct_candidates_9n(self):
        b = Wiring().bot({"kill_channel_rule": OLD_CFG})
        got = b.direct_candidates([k(uid="5", channel="26331"), k(uid="6", channel="7")], B.SiteBan("9n-3hn2k"))
        self.assertEqual([(d.order.uid, d.tag) for d in got], [("5", "channel_blacklist")])


# ---------------------------------------------------------------- 20261212b：站点+渠道黑名单扩到 8 站 18 渠道
ALL18_20261212B = [(s_, c) for s_, cs in FULL.items() for c in cs]
SITES_20261212B = {"og7": "og7-000000", "n7": "n7-000000", "m7": "m7-000000", "r9": "r9-000000", "87b": "87b-37636e",
                   "u9": "u9-000000", "td7": "td7-000000", "9n": "9n-000000"}
NEAR_MISS_20261212B = ["19", "90", "29", "09", "99", "9.0", "09 ", "1760", "17", "177", "86920", "869", "23770",
                      "237", "20380", "6880", "62560", "40750", "115090", "213020", "250580", "212810"]


def _hit(site, ch, cfg=OLD_CFG):
    return BR.site_channel_ban_candidates([k(channel=ch)], site, "待审核", cfg)


class Blacklist20261212B(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(len(FULL), 8)
        self.assertEqual(len(ALL18_20261212B), 18)
        self.assertEqual(sum(len(v) for v in BR.DEFAULT_KILL_CHANNELS.values()), 18)

    def test_old_user_config_gets_all_18_from_builtin(self):
        self.assertEqual(BR.kill_channel_map(OLD_CFG), FULL)
        self.assertEqual(BR.kill_channel_map({}), FULL)

    def test_all_18_hit_regardless_of_amount_and_type(self):
        for code, ch in ALL18_20261212B:
            for site in (code, code.upper(), B.site_short(SITES_20261212B[code]), B.site_short(SITES_20261212B[code].upper())):
                for extra in ({}, dict(amount=D(1)), dict(user_type="新用户")):
                    got = BR.site_channel_ban_candidates([k(channel=ch, **extra)], site, "待审核", OLD_CFG)
                    self.assertEqual([(g.order.uid, g.tag) for g in got], [("1729000111", "channel_blacklist")], (site, ch, extra))

    def test_87b_9_exact_not_19_90_29(self):
        for ch in ("19", "90", "29", "09", "99", "9.0", "39", "91", "9 0", "9x"):
            self.assertEqual(_hit("87b", ch), [], ch)
            self.assertEqual(_hit("87B", ch), [], ch)
        for ch in ("9", " 9", "9 ", "\t9\n", "\u00a09\u3000", "176", " 176 "):
            self.assertEqual(len(_hit("87b-37636e".split("-")[0], ch)), 1, repr(ch))
            self.assertEqual(len(_hit("87B", ch)), 1, repr(ch))

    def test_channel_on_wrong_site_or_near_miss_not_hit(self):
        for code, ch in ALL18_20261212B:
            for other in FULL:
                if ch not in FULL[other]:
                    self.assertEqual(_hit(other, ch), [], (other, ch))
            self.assertEqual(_hit("gd7", ch), [], ch)
        for site in FULL:
            for ch in NEAR_MISS_20261212B:
                if ch.strip() not in FULL[site]:
                    self.assertEqual(_hit(site, ch), [], (site, ch))

    def test_site_code_exact_not_prefix(self):
        for site in ("u99", "td77", "87bb", "9n7", "og77", "n77", "m77", "r99", "87", "u"):
            for ch in ("9", "176", "2377", "6256", "26331", "23858", "8692", "14993"):
                self.assertEqual(_hit(site, ch), [], (site, ch))

    def test_enabled_false_turns_all_off(self):
        for code, ch in ALL18_20261212B:
            self.assertEqual(_hit(code, ch, {"enabled": False}), [], (code, ch))

    def test_wiring_direct_candidates_new_sites(self):
        b = Wiring().bot({"kill_channel_rule": OLD_CFG})
        for code, ch in (("87b", "9"), ("87b", "176"), ("u9", "688"), ("td7", "2377"), ("og7", "21281"), ("n7", "8692"), ("m7", "11509")):
            got = b.direct_candidates([k(uid="5", channel=ch), k(uid="6", channel="19" if ch == "9" else "7")],
                                      B.SiteBan(SITES_20261212B[code]))
            self.assertEqual([(d.order.uid, d.tag) for d in got], [("5", "channel_blacklist")], (code, ch))
        self.assertEqual(b.direct_candidates([k(uid="7", channel="90")], B.SiteBan("87B-37636E")), [])

    def test_version_is_20261212b(self):
        self.assertEqual(open(os.path.join(HERE, "version.txt"), encoding="utf-8").read().strip(), "20261212b")
