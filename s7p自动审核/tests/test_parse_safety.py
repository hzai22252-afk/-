# -*- coding: utf-8 -*-
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import s7p_review as m  # noqa: E402
from rules import LOCK, PASS, CONFISCATE  # noqa: E402

HEADERS = ["", "UID", "总代", "账号状态", "出款金额", "总充值", "总提现", "提现后余额", "设备", "上级信息", "下级数量",
           "同设备数", "同IP数", "状态", "备注", "下单时间 ⥮", "操作"]


def raw(wid, uid, agent, acct, pay, rec, wd, bal, dev="Android-PWA", same="1", ip="9", st="待提现", rm=""):
    return {"wid": wid, "cb_uid": uid, "checked": False,
            "cells": ["", uid, agent, acct, pay, rec, wd, bal, dev, "-", "0", same, ip, st, rm, "2026-12-10", "通过 处理"]}


class Parse(unittest.TestCase):
    def test_by_header_text(self):
        rows = m.parse_rows(HEADERS, [raw("2983035", "3138668", "", "锁定", "80.0", "40.0", "20.0", "0.35")])
        r = rows[0]
        self.assertEqual((r.uid, r.account_status, str(r.payout), str(r.balance)), ("3138668", "锁定", "80.0", "0.35"))

    def test_column_order_change(self):
        h = list(HEADERS)
        h[4], h[5] = h[5], h[4]
        rr = raw("1", "2", "A", "启用", "100", "20", "0", "0")
        rows = m.parse_rows(h, [rr])
        self.assertEqual((str(rows[0].recharge), str(rows[0].payout)), ("100", "20"))

    def test_missing_column_skips_site(self):
        h = [x for x in HEADERS if x != "备注"]
        with self.assertRaises(m.SiteSkip):
            m.build_column_map(h)

    def test_payout_fallback(self):
        h = ["提现金额" if x == "出款金额" else x for x in HEADERS]
        with self.assertRaises(m.SiteSkip):
            m.build_column_map(h)
        rows = m.parse_rows(h, [raw("1", "2", "A", "启用", "33", "20", "0", "0")], "提现金额")
        self.assertEqual(str(rows[0].payout), "33")

    def test_channel_optional(self):
        cm = m.build_column_map(HEADERS)
        self.assertNotIn("channel", cm)
        self.assertEqual(cm["remark"], 14)


class Config(unittest.TestCase):
    def test_shipped_config(self):
        """用的是本机自己的 config.json（升级不会改它），所以只检查通用的东西，不写死站数/间隔。"""
        if not os.path.exists(os.path.join(HERE, "config.json")):
            self.skipTest("没有 config.json")
        cfg = m.load_config(os.path.join(HERE, "config.json"))
        self.assertGreaterEqual(len(cfg["sites"]), 1)
        hosts = [s["host"] for s in cfg["sites"]]
        self.assertEqual(len(set(hosts)), len(hosts))
        self.assertTrue(all(s["name"].lower() not in m.CLOSED_SITES for s in cfg["sites"]))
        self.assertGreater(cfg["loop_interval_s"], 0)
        self.assertGreater(cfg["browser_zoom_percent"], 0)

    def test_per_site_credentials(self):
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "c.json")
        json.dump({"sites": [{"base_url": "https://admin-a.x9s.invalid/", "username": "u1", "password": "p1"},
                             {"base_url": "admin-b.s7p.invalid", "username": "u2", "password": "p2"}]},
                  open(p, "w", encoding="utf-8"))  # noqa: SIM115
        cfg = m.load_config(p)
        self.assertEqual([(s["name"], s["username"], s["base_url"]) for s in cfg["sites"]],
                         [("x9s", "u1", "https://admin-a.x9s.invalid"), ("s7p", "u2", "https://admin-b.s7p.invalid")])


class Resume(unittest.TestCase):
    def test_resume_roundtrip(self):
        import tempfile
        old = m.HERE
        m.HERE = tempfile.mkdtemp()
        try:
            self.assertEqual(m.load_resume(), {})
            m.save_resume(["a", "b"], "08:00:00")
            self.assertEqual(m.load_resume()["done"], ["a", "b"])
            m.clear_resume()
            self.assertEqual(m.load_resume(), {})
        finally:
            m.HERE = old


class CodeSafety(unittest.TestCase):
    """读源码，确认只可能点这三个批量按钮。"""
    src = open(os.path.join(HERE, "s7p_review.py"), encoding="utf-8").read()

    def test_allowed_batch(self):
        self.assertEqual(set(m.ALLOWED_BATCH), {CONFISCATE, LOCK, PASS})
        self.assertEqual({v["url_suffix"] for v in m.ALLOWED_BATCH.values()},
                         {"/batch_confiscate", "/batch_locked", "/batch_pass"})
        self.assertEqual(m.SUBMIT_ORDER, (LOCK, CONFISCATE, PASS))   # 20261212c 改顺序

    def test_no_forbidden_targets_in_code(self):
        code = "\n".join(l for l in self.src.splitlines() if not l.strip().startswith("#"))
        code = code.split('"""', 2)[2]          # 去掉开头说明
        for bad in ("batch_reject", "batch_black", "openUserBanModal", "batch_user_ban", "/export", "/pass\"",
                    "/edit", "select_all"):
            self.assertNotIn(bad, code, bad)

    def test_clicks_inventory(self):
        n = len(re.findall(r"\.click\(", self.src))
        self.assertEqual(n, 6, "点击的地方变了，请重新核对按钮清单")

    def test_dialog_handler(self):
        class D:
            def __init__(s, t, msg):
                s.type, s.message, s.r = t, msg, None
            def accept(s): s.r = "accept"
            def dismiss(s): s.r = "dismiss"

        class P:
            def on(self, *a): pass
        rv = m.SiteReviewer({"rules": {}}, {"name": "t", "base_url": "https://x"}, P(), None, False, False)
        rv.expect_confirm = m.ALLOWED_BATCH[PASS]["confirm"]
        d = D("confirm", "确定批量拒绝选中的提现订单吗？"); rv._on_dialog(d); self.assertEqual(d.r, "dismiss")
        d = D("prompt", m.ALLOWED_BATCH[PASS]["confirm"]); rv._on_dialog(d); self.assertEqual(d.r, "dismiss")
        d = D("confirm", m.ALLOWED_BATCH[PASS]["confirm"]); rv._on_dialog(d); self.assertEqual(d.r, "accept")
        d = D("confirm", m.ALLOWED_BATCH[PASS]["confirm"]); rv._on_dialog(d); self.assertEqual(d.r, "dismiss")  # 一次性
        rv.dry_run = True
        rv.expect_confirm = m.ALLOWED_BATCH[PASS]["confirm"]
        d = D("confirm", m.ALLOWED_BATCH[PASS]["confirm"]); rv._on_dialog(d); self.assertEqual(d.r, "dismiss")


if __name__ == "__main__":
    unittest.main()
