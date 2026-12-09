# -*- coding: utf-8 -*-
"""单遍测试：do_site 每站只查询+读一次，驳回只提交一次，结尾没有收尾重扫，也不再有 range(8) 的核对循环。全部用假对象。"""
import inspect, os, re, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import apex_ban as B
import ban_rules as BR


def mk_bot(live_reject=True, live_ban=True):
    cfg = B.load_config(os.path.join(HERE, "config.json"))
    return B.BanBot(cfg, ctx=None, live_reject=live_reject, live_ban=live_ban, calibrate_ban=False, state={})


class SinglePass(unittest.TestCase):
    def test_do_site_queries_once_and_rejects_once(self):
        bot = mk_bot()
        calls = []
        dis = BR.Order(uid="100000001", order_no="d1", status="待审核", acct_status="禁用", ip=1)
        ok = BR.Order(uid="100000002", order_no="o2", status="待审核", acct_status="启用", ip=1)
        bot.open_site = lambda site: object()
        bot.assert_no_dialog = lambda page: None
        bot.check_fatal = lambda page: None
        bot.query = lambda page, site, res=None: calls.append("query")
        bot.read_stable = lambda page: calls.append("read_stable") or ([dis, ok], {})
        bot.read_all_pages = lambda page, res: calls.append("read_all_pages") or [dis, ok]
        bot.reject_one = lambda page, site, o, res: calls.append("reject_one:" + o.uid) or True
        bot.direct_candidates = lambda orders, res: []
        res = bot.do_site("7x-000000")
        self.assertEqual(calls, ["query", "read_all_pages", "reject_one:100000001"])
        self.assertEqual(res.rejected, [("100000001", "d1")])

    def test_reject_disabled_no_query_no_reread_no_retry(self):
        bot = mk_bot()
        calls = []
        o1 = BR.Order(uid="100000001", order_no="d1", status="待审核", acct_status="禁用", ip=1)
        o2 = BR.Order(uid="100000003", order_no="d3", status="待审核", acct_status="禁用", ip=1)
        bot.query = lambda *a, **k: calls.append("query")
        bot.read_stable = lambda *a, **k: calls.append("read_stable") or ([], {})
        bot.reject_one = lambda page, site, o, res: calls.append(o.uid) or (o.uid == "100000001")
        res = B.SiteBan("7x-000000")
        done = bot.reject_disabled(None, "7x-000000", res, [o1, o2])
        self.assertEqual(calls, ["100000001", "100000003"])      # 每单只提交一次，没有 query / read_stable
        self.assertEqual([o.uid for o in done], ["100000001"])
        self.assertEqual(res.rejected, [("100000001", "d1")])

    def test_source_has_no_tail_rescan_or_multiround_loop(self):
        src = inspect.getsource(B.BanBot.do_site)
        self.assertEqual(len(re.findall(r"self\.reject_disabled\(", src)), 1)
        self.assertEqual(len(re.findall(r"self\.query\(", src)), 1)
        self.assertNotIn("already_queried", src)
        self.assertNotIn("range(8)", inspect.getsource(B.BanBot.reject_disabled))
        self.assertNotIn("self.query(", inspect.getsource(B.BanBot.reject_disabled))


if __name__ == "__main__":
    unittest.main()
