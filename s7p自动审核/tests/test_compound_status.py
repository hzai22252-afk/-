# -*- coding: utf-8 -*-
"""20261212c：复合账号状态。
账号状态带「锁定」（排除 未锁定/已解锁/非锁定）或带「黑名单」-> 规则 1 直接批量没收；
带「封号」（含「封号 黑名单」）-> 不碰、留给你。全部假数据，不连网站。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import rules  # noqa: E402
from rules import Row, decide, CONFISCATE, LOCK, PASS, LEAVE, SKIP_BLANK_AGENT  # noqa: E402


def R(pay, rec, wd, bal, *, agent="T9-111-OOO-BBB-TITI", acct="启用", device="Android-PWA", same=1, remark=""):
    return Row(wid="w1", uid="1", agent=agent, account_status=acct, payout=rules.to_dec(pay),
               recharge=rules.to_dec(rec), withdrawn=rules.to_dec(wd), balance=rules.to_dec(bal), device=device,
               same_device=rules.to_dec(same), status="待提现", remark=remark)


class CompoundLocked(unittest.TestCase):
    def test_plain_locked_still_confiscate(self):
        d = decide(R(25, 2090, 2133, 0.18, acct="锁定"))
        self.assertEqual((d.action, d.rule), (CONFISCATE, "1"))

    def test_locked_blacklist_personal_confiscate(self):
        # v2 UID 3305209 实际出现过的状态
        d = decide(R(25, 2090, 2133, 0.18, acct="锁定 黑名单 个人"))
        self.assertEqual((d.action, d.rule), (CONFISCATE, "1"))

    def test_locked_personal_confiscate(self):
        d = decide(R(25, 100, 0, 0, acct="锁定 个人"))
        self.assertEqual((d.action, d.rule), (CONFISCATE, "1"))

    def test_locked_compound_blank_agent_and_big_amount_confiscate(self):
        self.assertEqual(decide(R(5000, 10, 0, 0, agent="", acct="锁定 黑名单 个人")).action, CONFISCATE)
        self.assertEqual(decide(R(25000, 10, 0, 0, acct="锁定 个人")).action, CONFISCATE)

    def test_negations_not_rule1(self):
        for acct in ("未锁定", "已解锁", "非锁定"):
            d = decide(R(20, 100, 0, 0, acct=acct))
            self.assertNotEqual(d.action, CONFISCATE, acct)
            self.assertEqual((d.action, d.rule), (LEAVE, "账号状态"), acct)

    def test_negation_with_blacklist_still_confiscate_by_blacklist(self):
        self.assertEqual(decide(R(20, 100, 0, 0, acct="未锁定 黑名单")).action, CONFISCATE)


class BlacklistConfiscate(unittest.TestCase):
    def test_enabled_blacklist_personal_confiscate(self):
        # sp7 UID 52465633 实际出现过的状态
        d = decide(R(1152, 100, 0, 0.1, acct="启用 黑名单 个人"))
        self.assertEqual((d.action, d.rule), (CONFISCATE, "1"))

    def test_plain_blacklist_confiscate(self):
        self.assertEqual(decide(R(20, 100, 0, 0, acct="黑名单")).action, CONFISCATE)
        self.assertEqual(decide(R(20, 100, 0, 0, acct="启用 黑名单")).action, CONFISCATE)

    def test_enabled_blacklist_blank_agent_confiscate(self):
        d = decide(R(20, 100, 0, 0, agent="", acct="启用 黑名单"))
        self.assertEqual((d.action, d.rule), (CONFISCATE, "1"))
        self.assertEqual(decide(R(20, 100, 0, 0, agent="  ", acct="启用 黑名单 个人")).action, CONFISCATE)

    def test_blacklist_small_normal_order_confiscate_not_pass(self):
        # 本来会通过的小单，黑名单也直接没收
        self.assertEqual(decide(R(20, 10, 0, 0.38, acct="启用 黑名单 个人")).action, CONFISCATE)


class BannedUntouched(unittest.TestCase):
    def test_banned_hold(self):
        d = decide(R(20, 100, 0, 0, acct="封号"))
        self.assertEqual((d.action, d.rule), (LEAVE, "账号状态"))

    def test_banned_blacklist_hold(self):
        d = decide(R(20, 100, 0, 0, acct="封号 黑名单"))
        self.assertEqual((d.action, d.rule), (LEAVE, "账号状态"))

    def test_banned_locked_hold(self):
        self.assertEqual(decide(R(20, 100, 0, 0, acct="封号 锁定")).action, LEAVE)

    def test_banned_blank_agent_unchanged(self):
        self.assertEqual(decide(R(20, 100, 0, 0, agent="", acct="封号 黑名单")).action, SKIP_BLANK_AGENT)

    def test_enabled_unchanged(self):
        self.assertEqual(decide(R(20, 10, 0, 0.38)).action, PASS)


class Helpers(unittest.TestCase):
    def test_status_is_locked(self):
        R0 = rules.DEFAULT_RULES
        for a in ("锁定", "锁定 黑名单 个人", "锁定 个人"):
            self.assertTrue(rules.status_is_locked(a, R0), a)
        for a in ("启用", "未锁定", "已解锁", "非锁定", "", "启用 黑名单 个人"):
            self.assertFalse(rules.status_is_locked(a, R0), a)

    def test_version(self):
        with open(os.path.join(HERE, "version.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "20261212c")


if __name__ == "__main__":
    unittest.main()
