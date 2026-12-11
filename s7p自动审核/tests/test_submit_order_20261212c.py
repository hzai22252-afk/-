# -*- coding: utf-8 -*-
"""20261212c：批量提交顺序改为 先批量锁定 -> 再批量没收 -> 最后批量通过。
刚锁定成功的单，重新读表后账号变成锁定 -> 接着和原本已锁定/黑名单的单一起批量没收。
用假表模拟一个站，不连任何网站、没有任何账号密码。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import s7p_review as m  # noqa: E402
import rules  # noqa: E402

HEADERS = ["UID", "总代", "账号状态", "出款金额", "总充值", "总提现", "提现后余额", "设备", "同设备数", "状态", "备注"]


def row(wid, uid, acct, pay, rec, wd, bal, device="Android-PWA", same="1", agent="AG-1"):
    return {"wid": wid, "cb_uid": uid,
            "cells": [uid, agent, acct, pay, rec, wd, bal, device, same, "待提现", ""]}


class FakeLogger:
    def __init__(self):
        self.lines = []

    def log(self, msg, echo=True):
        self.lines.append(msg)


class FakePage:
    def on(self, *a):
        pass

    def reload(self, **kw):
        pass


SITE = {"name": "t", "base_url": "https://admin.x.invalid", "withdraw_path": "/pay/withdraws",
        "login_path": "/session/new", "page_size": "100", "host": "admin.x.invalid"}


class Sim:
    """一张假表：锁定 -> 账号状态变「锁定」（可配置成不变）；没收/通过 -> 单从表里消失。"""

    def __init__(self, rows, lock_works=True):
        self.rows = rows
        self.lock_works = lock_works
        self.calls = []

    def data(self):
        return {"headers": HEADERS, "rows": [dict(r) for r in self.rows], "pageNo": 1, "pageTotal": 1,
                "statusValue": "0", "sizeValue": "100", "hasNext": False}

    def submit(self, kind, batch, res):
        ids = [r.wid for r in batch]
        self.calls.append((kind, tuple(sorted(ids))))
        for r in self.rows:
            if r["wid"] in ids:
                if kind == rules.LOCK:
                    if self.lock_works:
                        r["cells"][2] = "锁定"
                else:
                    r["_gone"] = True
        self.rows = [r for r in self.rows if not r.get("_gone")]
        res.done[kind].extend(batch)
        return True


def run(sim, dry_run=False):
    rv = m.SiteReviewer({}, SITE, FakePage(), FakeLogger(), dry_run, False, fast_ok=False)
    rv.setup = sim.data
    rv.read = sim.data
    if dry_run:
        def dry(kind, batch, res):
            sim.calls.append((kind, tuple(sorted(r.wid for r in batch))))
            res.done[kind].extend(batch)
            return False
        rv.submit_batch = dry
    else:
        rv.submit_batch = sim.submit
    res = rv.review()
    return rv, res


MIXED = [
    row("a", "1001", "启用", "20", "30", "123", "55"),          # 分笔4倍 -> 锁定
    row("b", "1002", "锁定", "25", "2090", "2133", "0.18"),      # 已锁定 -> 没收
    row("c", "1003", "启用 黑名单 个人", "50", "100", "0", "0"),  # 黑名单 -> 没收
    row("d", "1004", "启用", "20", "10", "0", "0.38"),           # -> 通过
    row("e", "1005", "锁定 黑名单 个人", "25", "100", "0", "0"),  # 复合锁定 -> 没收
]


class SubmitOrder(unittest.TestCase):
    def tearDown(self):
        m.end_site()

    def test_constants(self):
        self.assertEqual(m.SUBMIT_ORDER, (rules.LOCK, rules.CONFISCATE, rules.PASS))
        self.assertEqual(rules.ACTION_KINDS, (rules.LOCK, rules.CONFISCATE, rules.PASS))

    def test_lock_then_confiscate_then_pass(self):
        sim = Sim([dict(r, cells=list(r["cells"])) for r in MIXED])
        rv, res = run(sim)
        kinds = [k for k, _ in sim.calls]
        self.assertEqual(kinds, [rules.LOCK, rules.CONFISCATE, rules.PASS])
        self.assertEqual(sim.calls[0][1], ("a",))
        # 刚锁定的 a 接着和原本已锁定的 b、e、黑名单 c 一起没收
        self.assertEqual(sim.calls[1][1], ("a", "b", "c", "e"))
        self.assertEqual(sim.calls[2][1], ("d",))
        self.assertTrue(res.finished)
        self.assertEqual(sim.rows, [])

    def test_locked_but_status_unchanged_no_repeat_lock(self):
        sim = Sim([dict(r, cells=list(r["cells"])) for r in MIXED], lock_works=False)
        rv, res = run(sim)
        lock_calls = [c for c in sim.calls if c[0] == rules.LOCK]
        self.assertEqual(len(lock_calls), 1)            # 没锁上也不重复提交锁定
        self.assertEqual([k for k, _ in sim.calls], [rules.LOCK, rules.CONFISCATE, rules.PASS])
        self.assertTrue(res.finished)
        self.assertIn("a", [r["wid"] for r in sim.rows])  # a 还挂着，下一圈再看

    def test_only_pass_unchanged(self):
        sim = Sim([row("d", "1004", "启用", "20", "10", "0", "0.38")])
        rv, res = run(sim)
        self.assertEqual(sim.calls, [(rules.PASS, ("d",))])

    def test_dry_run_no_loop(self):
        sim = Sim([dict(r, cells=list(r["cells"])) for r in MIXED])
        rv, res = run(sim, dry_run=True)
        self.assertEqual([k for k, _ in sim.calls], [rules.LOCK, rules.CONFISCATE, rules.PASS])
        self.assertTrue(res.finished)


if __name__ == "__main__":
    unittest.main()
