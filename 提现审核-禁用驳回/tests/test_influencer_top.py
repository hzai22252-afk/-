# -*- coding: utf-8 -*-
"""2026-12-12 网红最高优先级：用户类型 或 备注 含「网红」-> 一律不动（不禁用、不驳回），留给人工。"""
import json, os, sys, unittest
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ban_rules as BR
import apex_ban as B
from ban_rules import Order as O, Account as Acc

CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
OLD_CFG = {"enabled": True, "channels": {"og7": ["23858", "15795"], "n7": ["11722"], "m7": ["7850"], "r9": ["14993"]}}
FULL = {"og7": ("23858", "15795", "21302", "25058", "21281"), "n7": ("11722", "8692"),
        "m7": ("7850", "4075", "11509"), "r9": ("14993",), "87b": ("176", "9"),
        "u9": ("6256", "688", "2038"), "td7": ("2377",), "9n": ("26331",)}
ALL18 = [(s, c) for s, cs in FULL.items() for c in cs]
INFL = [dict(user_type="网红"), dict(user_type="老网红"), dict(remark="网红"), dict(remark="客户是网红，勿动"),
        dict(user_type="老用户", remark="网红")]


def base(**kw):
    b = dict(uid="1729000111", order_no="o1", status="待审核", acct_status="启用", user_type="老用户", amount=D(50),
             total_deposit=D(50), total_withdraw=D(0), agent="358", channel="7")
    b.update(kw)
    return O(**b)


def new_user(**kw):
    b = dict(user_type="新用户", deposit_today=D(50), deposit_count=D(2), total_deposit=D(50), total_withdraw=D(75))
    b.update(kw)
    return base(**b)


def zero_rule(**kw):
    b = dict(total_deposit=D(50), agent="0", channel="0")
    b.update(kw)
    return base(**b)


class InfluencerTopPriority(unittest.TestCase):
    def test_is_influencer(self):
        for kw in INFL:
            self.assertTrue(BR.is_influencer(base(**kw)), kw)
        for kw in ({}, dict(remark="自动出款开关关闭"), dict(user_type="新用户", remark="同注册IP人数达到上限")):
            self.assertFalse(BR.is_influencer(base(**kw)), kw)
        self.assertTrue(BR.is_influencer(Acc(uid="1", user_type="网红")))
        self.assertTrue(BR.is_influencer(Acc(uid="1", remark="网红")))
        self.assertFalse(BR.is_influencer(Acc(uid="1")))

    def test_blacklist_all_18_influencer_skipped(self):
        for site, ch in ALL18:
            for kw in INFL:
                self.assertEqual(BR.site_channel_ban_candidates([base(channel=ch, **kw)], site, "待审核", OLD_CFG), [],
                                 (site, ch, kw))
                self.assertIsNone(BR.site_channel_ban_reason(base(channel=ch, **kw), site, OLD_CFG))
            # 不是网红的照旧禁
            self.assertEqual(len(BR.site_channel_ban_candidates([base(channel=ch, remark="自动出款开关关闭")], site,
                                                                "待审核", OLD_CFG)), 1, (site, ch))

    def test_new_user_rule_influencer_skipped(self):
        self.assertIsNotNone(BR.new_user_ban_reason(new_user()))
        self.assertEqual(len(BR.direct_ban_candidates([new_user()], "待审核", {})), 1)
        for kw in (dict(remark="网红"), dict(remark="网红客户")):
            self.assertIsNone(BR.new_user_ban_reason(new_user(**kw)), kw)
            self.assertEqual(BR.direct_ban_candidates([new_user(**kw)], "待审核", {}), [], kw)
        self.assertIsNone(BR.new_user_ban_reason(new_user(user_type="新用户网红")))

    def test_zero_agent_channel_influencer_skipped(self):
        self.assertEqual(len(BR.zero_agent_channel_ban_candidates([zero_rule()], "待审核", {})), 1)
        for kw in INFL:
            self.assertIsNone(BR.zero_agent_channel_ban_reason(zero_rule(**kw)), kw)
            self.assertEqual(BR.zero_agent_channel_ban_candidates([zero_rule(**kw)], "待审核", {}), [], kw)

    def test_disabled_influencer_not_rejected(self):
        rows = [base(uid="1", acct_status="禁用")]
        self.assertEqual([o.uid for o in BR.reject_candidates(rows)], ["1"])
        for kw in INFL:
            rows = [base(uid="1", acct_status="禁用"), base(uid="2", acct_status="禁用", **kw)]
            self.assertEqual([o.uid for o in BR.reject_candidates(rows)], ["1"], kw)
            self.assertEqual([o.uid for o in BR.reject_candidates(rows, protect_wanghong_and_350=False)], ["1"], kw)

    def test_same_uid_other_order_influencer_protects_uid(self):
        rows = [base(uid="9", channel="23858", order_no="a"), base(uid="9", channel="7", order_no="b", remark="网红")]
        self.assertEqual(BR.site_channel_ban_candidates(rows, "og7", "待审核", OLD_CFG), [])
        rows = [base(uid="9", acct_status="禁用", order_no="a"), base(uid="9", order_no="b", user_type="网红")]
        self.assertEqual(BR.reject_candidates(rows), [])

    def test_influencer_not_group_trigger(self):
        rows = [base(uid="1", ip=D(5)), base(uid="2", ip=D(5), remark="网红"), base(uid="3", ip=D(5), user_type="网红")]
        self.assertEqual([t[0].uid for t in BR.group_triggers(rows, D(3))], ["1"])

    def test_remark_optional_column_parsed(self):
        headers = ["", "UID", "状态", "账号状态", "用户类型", "提现金额", "同IP数", "同设备数", "同CPF数", "备注", "渠道"]
        cells = ["", "1729000111", "待审核", "启用", "老用户", "50", "1", "1", "1", " 网红 ", "23858"]
        cols = CFG["columns"]
        os_ = B.parse_orders(headers, [cells], cols)
        self.assertEqual(os_[0].remark, "网红")
        self.assertTrue(BR.is_influencer(os_[0]))
        h2 = headers[:9] + headers[10:]
        c2 = cells[:9] + cells[10:]
        os2 = B.parse_orders(h2, [c2], cols)
        self.assertEqual(os2[0].remark, "")
        self.assertFalse(BR.is_influencer(os2[0]))
        os3 = B.parse_orders(headers + ["备注"], [cells + ["x"]], cols)     # 备注重名：当作没找到，不报错
        self.assertEqual(os3[0].remark, "")

    def test_related_optional_columns(self):
        headers = ["", "UID", "状态", "充值金额", "用户类型", "备注"]
        rows = [["", "1001", "启用", "10", "网红", ""], ["", "1002", "启用", "10", "", "网红"], ["", "1003", "启用", "10", "", ""]]
        accs = B.parse_related(headers, rows, CFG.get("related_columns") or {})
        self.assertEqual([BR.is_influencer(a) for a in accs], [True, True, False])
        accs2 = B.parse_related(["", "UID", "状态", "充值金额"], [["", "1001", "启用", "10"]], CFG.get("related_columns") or {})
        self.assertFalse(BR.is_influencer(accs2[0]))

    def test_drop_influencers_in_group(self):
        b = B.BanBot(json.loads(json.dumps(CFG)), ctx=None, live_reject=True, live_ban=True, calibrate_ban=False, state={})
        b._influencer_uids = {"2002"}
        accs = [Acc(uid="2001"), Acc(uid="2002"), Acc(uid="2003", remark="网红"), Acc(uid="2004", user_type="网红")]
        keep, drop = b._drop_influencers(["2001", "2002", "2003", "2004"], accs)
        self.assertEqual(keep, ["2001"])
        self.assertEqual(drop, ["2002", "2003", "2004"])

    def test_wiring_direct_candidates_skip_influencer(self):
        cfg = json.loads(json.dumps(CFG))
        cfg["kill_channel_rule"] = OLD_CFG
        b = B.BanBot(cfg, ctx=None, live_reject=True, live_ban=True, calibrate_ban=False, state={})
        b.last_headers = None
        rows = [base(uid="1", channel="9"), base(uid="2", channel="9", remark="网红"),
                base(uid="3", channel="176", user_type="网红")]
        got = b.direct_candidates(rows, B.SiteBan("87b-000000"))
        self.assertEqual([d.order.uid for d in got], ["1"])

    def test_version_and_docs(self):
        self.assertEqual(open(os.path.join(HERE, "version.txt"), encoding="utf-8").read().strip(), "20261212b")
        txt = open(os.path.join(HERE, "使用说明.txt"), encoding="utf-8").read()
        self.assertIn("最高优先级", txt)
        self.assertIn("备注", txt)


if __name__ == "__main__":
    unittest.main()
