# -*- coding: utf-8 -*-
"""实禁版接线测试：开关打开后 do_site 会走到实驳回/实禁那一步。全部用假对象，不开浏览器、不点任何东西。"""
import argparse, os, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR


def args(**kw):
    d = dict(once=False, loop=False, calibrate_ban=False, readonly=False)
    d.update(kw)
    return argparse.Namespace(**d)


class Harness:
    def __init__(self, live_reject, live_ban, calibrate_ban=False):
        self.cfg = B.load_config(os.path.join(HERE, "config.json"))
        self.bot = B.BanBot(self.cfg, ctx=None, live_reject=live_reject, live_ban=live_ban, calibrate_ban=calibrate_ban, state={})
        self.calls = []
        order = BR.Order(uid="100000001", order_no="o1", status="待审核", acct_status="启用", ip=3)
        order2 = BR.Order(uid="100000002", order_no="o2", status="待审核", acct_status="启用", ip=3)
        b, calls = self.bot, self.calls
        b.open_site = lambda site: object()
        b.assert_no_dialog = lambda page: None
        b.query = lambda page, site, res=None: None
        b.read_stable = lambda page: ([order, order2], {})
        b.check_fatal = lambda page: None
        b.reject_disabled = lambda *a, **k: calls.append("reject_disabled") or []
        b.direct_ban_main = lambda *a, **k: calls.append("direct_ban_calibrate" if k.get("calibrate") else "direct_ban_main")
        b.handle_group = lambda *a, **k: calls.append("handle_group")
        b.read_all_pages = lambda page, res: [order, order2]
        b.direct_candidates = lambda orders, res: [BR.DirectBan(order2, "new_user", "test")]
        self._saved = BR.group_triggers
        BR.group_triggers = lambda orders, thr, pend: [(orders[0], "ip", 3)] if orders else []

    def restore(self):
        BR.group_triggers = self._saved


class LiveWiring(unittest.TestCase):
    def run_site(self, **kw):
        h = Harness(**kw)
        try:
            h.bot.do_site("7x-000000")
        finally:
            h.restore()
        return h.calls

    def test_live_flags_reach_reject_and_ban(self):
        calls = self.run_site(live_reject=True, live_ban=True)
        self.assertIn("reject_disabled", calls)
        self.assertIn("direct_ban_main", calls)
        self.assertIn("handle_group", calls)

    def test_readonly_flags_do_not_reject_or_ban(self):
        calls = self.run_site(live_reject=False, live_ban=False)
        self.assertNotIn("reject_disabled", calls)
        self.assertNotIn("direct_ban_main", calls)

    def test_once_with_shipped_config_is_live(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        live_once, live_reject, live_ban = B.decide_live(cfg, args(once=True))
        self.assertTrue(live_once)
        self.assertTrue(live_reject)
        self.assertTrue(live_ban)

    def test_readonly_and_calibrate_never_live(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        self.assertEqual(B.decide_live(cfg, args(once=True, readonly=True))[1:], (False, False))
        self.assertEqual(B.decide_live(cfg, args(readonly=True))[1:], (False, False))
        self.assertEqual(B.decide_live(cfg, args(calibrate_ban=True))[1:], (False, False))
        self.assertEqual(B.decide_live(cfg, args(once=True, calibrate_ban=True))[1:], (False, False))

    def test_readonly_copy_once_never_live(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        cfg["live_once_with_config"] = False
        self.assertEqual(B.decide_live(cfg, args(once=True))[1:], (False, False))
        cfg.pop("live_once_with_config")
        self.assertEqual(B.decide_live(cfg, args(once=True))[1:], (False, False))

    def test_loop_follows_switches(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        self.assertEqual(B.decide_live(cfg, args(loop=True))[1:], (True, True))
        cfg["live_ban"] = False
        self.assertEqual(B.decide_live(cfg, args(loop=True))[1:], (True, False))
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        cfg["live_reject"] = False
        self.assertEqual(B.decide_live(cfg, args(once=True))[1:], (False, True))


class HandleGroupLive(unittest.TestCase):
    """同号组：开关打开时 handle_group 会走到 ban_accounts；只读时不会。"""

    def run_group(self, live_ban, calibrate_ban=False):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        bot = B.BanBot(cfg, ctx=None, live_reject=False, live_ban=live_ban, calibrate_ban=calibrate_ban, state={})
        calls = []
        accs = [BR.Account(uid=str(100000001 + i), deposit_raw="10.00", status_raw="启用") for i in range(3)]
        bot.open_related = lambda *a, **k: object()
        bot.read_related = lambda view: (accs, 3, "", None)
        bot.close_related = lambda *a, **k: None
        bot.ban_accounts = lambda *a, **k: calls.append("ban_accounts")
        bot.ban_calibrate = lambda *a, **k: calls.append("ban_calibrate")
        o = BR.Order(uid="100000001", order_no="o1", status="待审核", acct_status="启用", ip=3)
        bot.handle_group(None, "7x-000000", o, "ip", 3, B.SiteBan("7x-000000"), False)
        return calls

    def test_live_group_reaches_ban_accounts(self):
        self.assertEqual(self.run_group(live_ban=True), ["ban_accounts"])

    def test_readonly_group_does_not_ban(self):
        self.assertEqual(self.run_group(live_ban=False), [])

    def test_calibrate_group_never_bans(self):
        self.assertNotIn("ban_accounts", self.run_group(live_ban=False, calibrate_ban=True))


if __name__ == "__main__":
    unittest.main()
