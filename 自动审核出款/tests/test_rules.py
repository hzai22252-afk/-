# -*- coding: utf-8 -*-
import os
import sys
import unittest
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rules
from rules import LEAVE, PASS, REJECT, Row, judge_row, judge_site, find_hold_group, tally


def R(**kw):
    """默认：新用户，高下注，干净，提现小 -> 通过。"""
    base = dict(
        uid="1111111111", order_no="o1", acct_status="正常", user_type="新用户",
        amount=D(50), balance_after=D(0), deposit_today=D(20), deposit_count=D(1),
        bet_today=D(60), total_deposit=D(100), total_withdraw=D(0),
        ip=D(1), device=D(1), cpf=D(1), status="待审核",
    )
    base.update({k: (D(str(v)) if isinstance(v, (int, float)) else v) for k, v in kw.items()})
    return Row(**base)


class TestOrder(unittest.TestCase):
    def test_default_passes(self):
        d = judge_row(R())
        self.assertEqual(d.verdict, PASS)

    def test_influencer_always_leaves(self):
        # 2026-12-04：用户类型是网红，排在所有通过/驳回规则前面，一律留，不驳回
        cases = [
            dict(),                                          # 普通高下注本该通过
            dict(acct_status="禁用"),                        # 禁用也不驳
            dict(amount=500),                                # >=350
            dict(balance_after=99),                          # 余额 > 60
            dict(deposit_today=70, deposit_count=2),
            dict(ip=20),
            dict(held_flag=True),
        ]
        for extra in cases:
            held = extra.pop("held_flag", False)
            d = judge_row(R(user_type="网红", **extra), held=held)
            self.assertEqual((d.verdict, d.code, d.reason), (LEAVE, "LEAVE_INFLUENCER", "网红，留给你"), extra)
            self.assertIsNone(d.multiplier)
        # 只含「网红」二字也算
        self.assertEqual(judge_row(R(user_type="网红用户")).code, "LEAVE_INFLUENCER")
        # 不是网红的照常审
        self.assertEqual(judge_row(R(user_type="新用户")).verdict, PASS)
        self.assertEqual(judge_row(R(user_type="老用户", acct_status="禁用")).verdict, REJECT)

    def test_disabled_rejects_before_other_rules(self):
        # 手册：禁用排在 ≥350 和 今日70/110且2次 之后，其余规则之前
        for extra in (dict(balance_after=99), dict(deposit_today=70, deposit_count=1),
                      dict(deposit_today=90, deposit_count=2),
                      dict(ip=5), dict(ip=20), dict(user_type="")):
            d = judge_row(R(acct_status="禁用", **extra))
            self.assertEqual((d.verdict, d.code), (REJECT, "DISABLED"), extra)
            self.assertEqual(d.multiplier, D("2.00"))

    def test_disabled_not_touched_when_350_or_70_110_x2(self):
        d = judge_row(R(acct_status="禁用", amount=500))
        self.assertEqual((d.verdict, d.code), (LEAVE, "LEAVE_AMOUNT_350"))
        d = judge_row(R(acct_status="禁用", deposit_today=110, deposit_count=2))
        self.assertEqual((d.verdict, d.code), (LEAVE, "LEAVE_TODAY_70_110_X2"))

    def test_disabled_with_balance_over_60_rejects(self):
        self.assertEqual(judge_row(R(acct_status="禁用", balance_after=61)).code, "DISABLED")

    def test_today_count_unreadable_leaves_only_for_70_110(self):
        for dep in (70, 110):
            d = judge_row(R(deposit_today=dep, deposit_count=None, bet_today=300))
            self.assertEqual((d.verdict, d.code), (LEAVE, "MISSING_TODAY_COUNT_70_110"))
            self.assertEqual(judge_row(R(deposit_today=dep, deposit_count=None, acct_status="禁用")).verdict, LEAVE)
        # 其他金额：次数读不到也照常审
        self.assertEqual(judge_row(R(deposit_count=None)).verdict, PASS)
        self.assertEqual(judge_row(R(deposit_count=None, acct_status="禁用")).verdict, REJECT)

    def test_disabled_in_hold_group_still_rejects(self):
        self.assertEqual(judge_row(R(acct_status="已禁用"), held=True).verdict, REJECT)

    def test_amount_350(self):
        self.assertEqual(judge_row(R(amount=350)).verdict, LEAVE)
        self.assertEqual(judge_row(R(amount=349.99)).verdict, PASS)
        self.assertEqual(judge_row(R(amount=1000, ip=20, total_deposit=1000000)).code, "LEAVE_AMOUNT_350")  # 先于硬驳回（总充值大，不触发10倍；同IP不干净，净亏放行也不放）

    def test_balance_over_60(self):
        self.assertEqual(judge_row(R(balance_after=60.01)).code, "LEAVE_BALANCE_60")
        self.assertEqual(judge_row(R(balance_after=60)).verdict, PASS)   # 正好 60 不留
        self.assertEqual(judge_row(R(balance_after=61, ip=20)).verdict, LEAVE)  # 先于硬驳回

    def test_today_deposit_70_110_with_2_times(self):
        for dep in (70, 110):
            self.assertEqual(judge_row(R(deposit_today=dep, deposit_count=2)).code, "LEAVE_TODAY_70_110_X2")
        self.assertEqual(judge_row(R(deposit_today=70, deposit_count=3, bet_today=200)).verdict, PASS)
        self.assertEqual(judge_row(R(deposit_today=70, deposit_count=1, bet_today=200)).verdict, PASS)
        self.assertEqual(judge_row(R(deposit_today=70.01, deposit_count=2, bet_today=200)).verdict, PASS)
        self.assertEqual(judge_row(R(deposit_today=90, deposit_count=2, bet_today=300)).verdict, PASS)

    def test_total_70_110_alone_is_normal(self):
        # 12-03 03:53：总充 70/110 不再留
        for tc in (70, 110):
            self.assertEqual(judge_row(R(total_deposit=tc, deposit_today=20, deposit_count=2)).verdict, PASS)

    def test_old_30_2_rule_deleted(self):
        self.assertEqual(judge_row(R(total_deposit=30, deposit_count=2, bet_today=60, deposit_today=20)).verdict, PASS)

    def test_70_110_x2_beats_hold_group_and_hard_reject(self):
        d = judge_row(R(deposit_today=70, deposit_count=2, ip=20))
        self.assertEqual(d.verdict, LEAVE)
        # 禁用排在它后面：70/110 且 2 次的禁用单也不动
        self.assertEqual(judge_row(R(deposit_today=70, deposit_count=2, acct_status="禁用")).verdict, LEAVE)

    def test_hold_group_leaves(self):
        self.assertEqual(judge_row(R(), held=True).code, "HOLD_GROUP")
        # 扣住组在硬驳回之前
        self.assertEqual(judge_row(R(ip=20), held=True).verdict, LEAVE)


class TestAssoc(unittest.TestCase):
    def test_hard_reject_thresholds(self):
        self.assertEqual(judge_row(R(ip=9)).code, "HARD_ASSOC")
        self.assertEqual(judge_row(R(ip=8)).code, "LEAVE_BAND_WOULD_PASS")   # 8 还在留单区间，不是硬驳回
        self.assertEqual(judge_row(R(device=5)).verdict, REJECT)
        self.assertEqual(judge_row(R(cpf=4)).verdict, REJECT)
        self.assertEqual(judge_row(R(ip=9, user_type="老用户", total_deposit=1000)).verdict, REJECT)

    def test_band_would_pass_is_left(self):
        # 新用户高下注，本来通过 -> 留
        for kw in (dict(ip=4), dict(ip=8), dict(cpf=3), dict(device=3), dict(device=4)):
            d = judge_row(R(**kw))
            self.assertEqual((d.verdict, d.code), (LEAVE, "LEAVE_BAND_WOULD_PASS"), kw)

    def test_band_would_reject_is_rejected(self):
        # 新用户低下注，余额+提现 >= 总充一半 -> 驳回
        d = judge_row(R(ip=5, bet_today=10, deposit_today=20, amount=50, total_deposit=100))
        self.assertEqual(d.verdict, REJECT)
        d = judge_row(R(cpf=3, user_type="老用户", total_deposit=100, total_withdraw=200, bet_today=0))
        self.assertEqual(d.verdict, REJECT)

    def test_band_boundaries(self):
        # ip=3 / device=2 / cpf=2 是干净的，能通过
        self.assertEqual(judge_row(R(ip=3, device=2, cpf=2)).verdict, PASS)
        # ip=4 进区间
        self.assertEqual(judge_row(R(ip=4)).verdict, LEAVE)

    def test_hard_wins_over_band(self):
        self.assertEqual(judge_row(R(ip=5, device=5)).verdict, REJECT)
        self.assertEqual(judge_row(R(ip=4, cpf=4)).verdict, REJECT)

    def test_missing_assoc_leaves(self):
        self.assertEqual(judge_row(R(ip=None)).verdict, LEAVE)
        self.assertEqual(judge_row(R(device=None)).verdict, LEAVE)
        self.assertEqual(judge_row(R(cpf=None)).verdict, LEAVE)


class TestNewUser(unittest.TestCase):
    def test_high_bet_passes(self):
        # 正好 2.5x 算高下注
        self.assertEqual(judge_row(R(deposit_today=20, bet_today=50)).code, "NEW_HIGH_BET")
        self.assertEqual(judge_row(R(deposit_today=20, bet_today=49.99, total_deposit=10000)).verdict, PASS)  # 低下注但不到一半

    def test_low_bet_half_rule(self):
        base = dict(deposit_today=20, bet_today=10, total_deposit=100)
        # 余额+提现 = 49.9 < 50 -> 通过
        self.assertEqual(judge_row(R(amount=49.9, balance_after=0, **base)).verdict, PASS)
        # 正好 50 -> 驳回
        d = judge_row(R(amount=50, balance_after=0, **base))
        self.assertEqual((d.verdict, d.code), (REJECT, "NEW_LOW_BET_HALF"))
        # 余额 + 提现 : 10 + 40 = 50 -> 驳回
        self.assertEqual(judge_row(R(amount=40, balance_after=10, **base)).verdict, REJECT)
        # 0.1 + 0.2 之类的小数不出浮点误差
        self.assertEqual(judge_row(R(amount=0.2, balance_after=0.1, deposit_today=1, bet_today=0, total_deposit=0.6)).verdict, REJECT)

    def test_new_user_with_withdraw_history_still_half_rule(self):
        self.assertEqual(judge_row(R(total_withdraw=500, deposit_today=20, bet_today=10, amount=60, total_deposit=100)).verdict, REJECT)

    def test_missing_balance_cannot_pass_half(self):
        d = judge_row(R(balance_after=None, deposit_today=20, bet_today=10))
        self.assertEqual(d.verdict, LEAVE)

    def test_unknown_type_leaves(self):
        self.assertEqual(judge_row(R(user_type="")).verdict, LEAVE)
        self.assertEqual(judge_row(R(user_type="新老")).verdict, LEAVE)


class TestOldUser(unittest.TestCase):
    def O(self, **kw):
        base = dict(user_type="老用户", total_deposit=500, total_withdraw=100, deposit_today=20, bet_today=0, amount=50)
        base.update(kw)
        return R(**base)

    def test_tc_gt_tw_passes_without_bet(self):
        d = judge_row(self.O())
        self.assertEqual((d.verdict, d.code), (PASS, "OLD_TC_GT_TW"))

    def test_tw_gt_tc(self):
        self.assertEqual(judge_row(self.O(total_deposit=100, total_withdraw=300)).verdict, REJECT)
        self.assertEqual(judge_row(self.O(total_deposit=100, total_withdraw=300, bet_today=50)).verdict, PASS)

    def test_tw_equals_tc(self):
        self.assertEqual(judge_row(self.O(total_deposit=100, total_withdraw=100)).verdict, REJECT)
        self.assertEqual(judge_row(self.O(total_deposit=100, total_withdraw=100, bet_today=50)).verdict, PASS)

    def test_amount_gt_tc_and_tw0_before_tc_gt_tw(self):
        # 总充 100 > 总提 0，但 提现 150 > 总充 且 总提 = 0 -> 先看高下注
        d = judge_row(self.O(total_deposit=100, total_withdraw=0, amount=150, bet_today=0))
        self.assertEqual((d.verdict, d.code), (REJECT, "OLD_AMT_GT_TC_TW0_LOW_BET"))
        d = judge_row(self.O(total_deposit=100, total_withdraw=0, amount=150, bet_today=50))
        self.assertEqual((d.verdict, d.code), (PASS, "OLD_AMT_GT_TC_TW0_HIGH_BET"))
        # 提现 <= 总充 且 总提 = 0 -> 总充>总提 通过
        self.assertEqual(judge_row(self.O(total_deposit=100, total_withdraw=0, amount=100)).verdict, PASS)

    def test_old_user_half_rule_not_used(self):
        # 老用户不用「一半」规则：总充 > 总提 直接通过，哪怕 余额+提现 >= 总充一半
        self.assertEqual(judge_row(self.O(amount=300, balance_after=50)).verdict, PASS)

    def test_old_in_band(self):
        # 老用户，总充>总提，本来通过 -> 留区间留
        self.assertEqual(judge_row(self.O(ip=5)).verdict, LEAVE)
        # 老用户 总提>总充 低下注 -> 区间里也驳回
        self.assertEqual(judge_row(self.O(ip=5, total_deposit=100, total_withdraw=300)).verdict, REJECT)

    def test_missing_totals_leave(self):
        self.assertEqual(judge_row(self.O(total_withdraw=None)).verdict, LEAVE)


class TestHoldGroup(unittest.TestCase):
    def rows(self, bets, dep=30, **kw):
        return [R(uid=f"{i:010d}", order_no=f"o{i}", deposit_today=dep, bet_today=b, **kw) for i, b in enumerate(bets)]

    def test_four_same_deposit_close_bets(self):
        rs = self.rows([100, 100.5, 99.5, 100.2])
        self.assertEqual(find_hold_group(rs), {0, 1, 2, 3})
        self.assertTrue(all(d.code == "HOLD_GROUP" for d in judge_site(rs)))

    def test_three_not_enough(self):
        rs = self.rows([100, 100, 100])
        self.assertEqual(find_hold_group(rs), set())
        self.assertTrue(all(d.verdict == PASS for d in judge_site(rs)))

    def test_bets_more_than_1pct_apart(self):
        self.assertEqual(find_hold_group(self.rows([100, 100, 100, 98])), set())
        # 正好 99% 算在内
        self.assertEqual(find_hold_group(self.rows([99, 100, 100, 100])), {0, 1, 2, 3})

    def test_different_deposit(self):
        rs = self.rows([100, 100, 100], dep=30) + [R(uid="9999999999", order_no="x", deposit_today=40, bet_today=100)]
        self.assertEqual(find_hold_group(rs), set())

    def test_window_picks_only_cluster(self):
        # 4 笔接近 + 1 笔很远：远的那笔不算
        rs = self.rows([100, 100, 100, 100, 500])
        self.assertEqual(find_hold_group(rs), {0, 1, 2, 3})

    def test_old_and_new_both_count(self):
        rs = self.rows([100, 100], user_type="新用户") + self.rows([100, 100], user_type="老用户")
        rs = [R(uid=f"{i}00000000{i}", order_no=f"o{i}", deposit_today=30, bet_today=100,
                user_type=("新用户" if i < 2 else "老用户")) for i in range(4)]
        self.assertEqual(find_hold_group(rs), {0, 1, 2, 3})

    def test_zero_deposit_option(self):
        rs = self.rows([0, 0, 0, 0], dep=0)
        self.assertEqual(find_hold_group(rs), {0, 1, 2, 3})
        self.assertEqual(find_hold_group(rs, ignore_zero_deposit=True), set())

    def test_missing_values_not_grouped(self):
        rs = self.rows([100, 100, 100]) + [R(uid="8888888888", order_no="z", deposit_today=30, bet_today=None)]
        self.assertEqual(find_hold_group(rs), set())


class TestMisc(unittest.TestCase):
    def test_missing_core_fields_leave(self):
        self.assertEqual(judge_row(R(amount=None)).verdict, LEAVE)
        self.assertEqual(judge_row(R(balance_after=None)).verdict, LEAVE)
        self.assertEqual(judge_row(R(deposit_today=None)).verdict, LEAVE)
        self.assertEqual(judge_row(R(bet_today=None)).verdict, LEAVE)

    def test_missing_fields_do_not_block_disabled(self):
        self.assertEqual(judge_row(R(acct_status="禁用", balance_after=None)).verdict, REJECT)
        # 提现金额读不到：没法排除 >=350，先留
        self.assertEqual(judge_row(R(acct_status="禁用", amount=None)).verdict, LEAVE)

    def test_multiplier_only_for_reject(self):
        self.assertIsNone(judge_row(R()).multiplier)
        self.assertEqual(judge_row(R(acct_status="禁用")).multiplier, D("2.00"))

    def test_tally_over350(self):
        rs = [R(amount=400, uid="1", order_no="a", deposit_today=21), R(amount=360, acct_status="禁用", uid="2", order_no="b", deposit_today=22),
              R(balance_after=90, uid="3", order_no="c", deposit_today=23), R(uid="4", order_no="d", deposit_today=24),
              R(ip=9, uid="5", order_no="e", deposit_today=25)]
        ds = judge_site(rs)
        t = tally(rs, ds)
        self.assertEqual((t[PASS], t[REJECT], t[LEAVE], t["over350"]), (1, 1, 3, 2))

    def test_row_key(self):
        self.assertIn("o1", R().key)


if __name__ == "__main__":
    unittest.main()
