# -*- coding: utf-8 -*-
"""2026-12-12 网红最高优先级：用户类型 或 备注 含「网红」的账号一律不禁（会员管理-禁用）。"""
import json, os, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ban_rules as BR
import apex_ban as B
from ban_rules import Account as Acc

CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))


class InfluencerSkip(unittest.TestCase):
    def test_is_influencer(self):
        self.assertTrue(BR.is_influencer(Acc(uid="1", user_type="网红")))
        self.assertTrue(BR.is_influencer(Acc(uid="1", user_type="老网红")))
        self.assertTrue(BR.is_influencer(Acc(uid="1", remark="网红")))
        self.assertTrue(BR.is_influencer(Acc(uid="1", remark="客户是网红")))
        self.assertFalse(BR.is_influencer(Acc(uid="1")))
        self.assertFalse(BR.is_influencer(Acc(uid="1", user_type="新用户", remark="自动出款开关关闭")))

    def test_split_influencer(self):
        accs = [Acc(uid="1"), Acc(uid="2", user_type="网红"), Acc(uid="3", remark="网红号"), Acc(uid="4")]
        keep, drop = BR.split_influencer(["1", "2", "3", "4"], accs)
        self.assertEqual(keep, ["1", "4"])
        self.assertEqual(drop, ["2", "3"])
        self.assertEqual(BR.split_influencer(["1", "4"], accs), (["1", "4"], []))

    def test_related_optional_columns_parsed(self):
        rel = CFG.get("related_columns") or {}
        headers = ["", "UID", "状态", "手机号/邮箱", "充值金额", "提现金额", "注册IP", "设备ID", "注册时间", "用户类型", "备注"]
        rows = [["", "1001", "启用", "x", "10", "0", "1.1.1.1", "d", "t", "网红", ""],
                ["", "1002", "启用", "x", "10", "0", "1.1.1.1", "d", "t", "", "网红"],
                ["", "1003", "启用", "x", "10", "0", "1.1.1.1", "d", "t", "新用户", ""]]
        accs = B.parse_related(headers, rows, rel)
        self.assertEqual([BR.is_influencer(a) for a in accs], [True, True, False])
        self.assertEqual([a.deposit for a in accs][0], 10)

    def test_related_without_those_columns_still_works(self):
        rel = CFG.get("related_columns") or {}
        headers = ["", "UID", "状态", "手机号/邮箱", "充值金额", "提现金额", "注册IP", "设备ID", "注册时间"]
        rows = [["", "1001", "启用", "x", "10", "0", "1.1.1.1", "d", "t"],
                ["", "1002", "禁用", "x", "10", "0", "1.1.1.1", "d", "t"]]
        accs = B.parse_related(headers, rows, rel)
        self.assertEqual(len(accs), 2)
        self.assertFalse(any(BR.is_influencer(a) for a in accs))
        d = BR.evaluate_group(accs, expected_count=2)
        self.assertEqual(d.action, BR.BAN)
        self.assertEqual(BR.split_influencer(d.to_ban, accs), (list(d.to_ban), []))

    def test_group_judgement_unchanged_but_influencer_removed_from_targets(self):
        accs = [Acc(uid="1", deposit_raw="10", status_raw="启用"),
                Acc(uid="2", deposit_raw="10", status_raw="启用", remark="网红"),
                Acc(uid="3", deposit_raw="20", status_raw="启用", user_type="网红")]
        d = BR.evaluate_group(accs, expected_count=3)
        self.assertEqual(d.action, BR.BAN)
        keep, drop = BR.split_influencer(d.to_ban, accs)
        self.assertEqual(keep, ["1"])
        self.assertEqual(sorted(drop), ["2", "3"])

    def test_version_and_docs(self):
        self.assertEqual(open(os.path.join(HERE, "version.txt"), encoding="utf-8").read().strip(), "20261212b")
        for f in ("使用说明.txt", "README.txt"):
            txt = open(os.path.join(HERE, f), encoding="utf-8-sig").read()
            self.assertIn("网红", txt, f)


if __name__ == "__main__":
    unittest.main()
