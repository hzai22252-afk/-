# -*- coding: utf-8 -*-
"""「总代 0 / 渠道 0」直接禁规则 + 完整 UID 抓取 的测试。"""
import json, os, re, shutil, subprocess, sys, tempfile, unittest
from datetime import datetime
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ban_rules as BR
import apex_ban as B
from ban_rules import Order as O


def z(**kw):
    """老用户也行：这条不看用户类型、充值次数、提款倍数。"""
    base = dict(uid="1729000111", order_no="o1", status="待审核", acct_status="启用", user_type="老用户", amount=D(10),
                total_deposit=D(50), agent="0", channel="0", deposit_count=D(7), total_withdraw=D(0))
    base.update(kw)
    return O(**base)


class ZeroRule(unittest.TestCase):
    def test_all_zero_and_in_set_bans(self):
        self.assertIsNotNone(BR.zero_agent_channel_ban_reason(z()))
        for a in (30, 40, 50, 70, 80, 110, 120, 130, 150, 170, 200, 250, 510):
            self.assertIsNotNone(BR.zero_agent_channel_ban_reason(z(total_deposit=D(a))), a)

    def test_zero_written_as_decimal(self):
        self.assertIsNotNone(BR.zero_agent_channel_ban_reason(z(agent="0.00", channel=" 0 ")))

    def test_agent_not_zero(self):
        for v in ("373415", "1", "-", "", "暂无数据"):
            self.assertIsNone(BR.zero_agent_channel_ban_reason(z(agent=v)), v)

    def test_channel_not_zero(self):
        for v in ("8188", "1", "-", ""):
            self.assertIsNone(BR.zero_agent_channel_ban_reason(z(channel=v)), v)

    def test_amount_not_in_set(self):
        for a in (100, 60, 500, 0):
            self.assertIsNone(BR.zero_agent_channel_ban_reason(z(total_deposit=D(a))), a)
        self.assertIsNone(BR.zero_agent_channel_ban_reason(z(total_deposit=None)))

    def test_candidates_pending_enabled_unique(self):
        rows = [z(uid="1", order_no="a"), z(uid="2", order_no="b", acct_status="禁用"), z(uid="3", order_no="c", status="已通过"),
                z(uid="1", order_no="d")]
        got = BR.zero_agent_channel_ban_candidates(rows)
        self.assertEqual([(g.order.uid, g.tag) for g in got], [("1", "zero_agent_channel")])

    def test_switch_off_and_custom_amounts(self):
        self.assertEqual(BR.zero_agent_channel_ban_candidates([z()], "待审核", {"enabled": False}), [])
        self.assertEqual(len(BR.zero_agent_channel_ban_candidates([z(total_deposit=D(100))], "待审核", {"amounts": [100]})), 1)


class Parallel(unittest.TestCase):
    def setUp(self):
        self.cfg = B.load_config(os.path.join(HERE, "config.json"))
        self.full = ["UID", "用户类型", "今日充值", "今日充值次数", "总充值", "总提现", "总代", "渠道"]

    def test_config(self):
        self.assertEqual(self.cfg["columns"]["agent"], ["总代"])
        self.assertEqual(self.cfg["columns"]["channel"], ["渠道"])
        self.assertTrue(self.cfg["zero_agent_channel_rule"]["enabled"])
        self.assertEqual(self.cfg["zero_agent_channel_rule"]["amounts"], self.cfg["new_user_rule"]["amounts"])
        self.assertTrue(self.cfg["live_ban"])          # 实禁可用版出厂
        self.assertTrue(self.cfg["live_reject"])
        self.assertTrue(self.cfg["ban_calibrated"])

    def test_parse_agent_channel(self):
        h = ["", "UID", "总代", "渠道", "状态", "账号状态", "用户类型", "提现金额", "总充值", "同IP数", "同设备数", "同CPF数"]
        row = ["", "1729000111", "0", "0", "待审核", "启用", "老用户", "10", "50.00", "1", "1", "1"]
        r = B.parse_orders(h, [row], self.cfg["columns"])[0]
        self.assertEqual((r.agent, r.channel, r.total_deposit), ("0", "0", D(50)))

    def test_both_rules_parallel_dedup(self):
        bot = B.BanBot(self.cfg, ctx=None, live_reject=False, live_ban=False)
        bot.last_headers = self.full
        res = B.SiteBan("x7-1")
        rule2 = O(uid="1", order_no="a", status="待审核", acct_status="启用", user_type="新用户", amount=D(50),
                  deposit_today=D(50), deposit_count=D(2), total_deposit=D(50), total_withdraw=D(75), agent="5", channel="5")
        zero = z(uid="2", order_no="b")
        both = O(uid="3", order_no="c", status="待审核", acct_status="启用", user_type="新用户", amount=D(50),
                 deposit_today=D(50), deposit_count=D(2), total_deposit=D(50), total_withdraw=D(75), agent="0", channel="0")
        got = bot.direct_candidates([rule2, zero, both], res)
        self.assertEqual([(g.order.uid, g.tag) for g in got],
                         [("1", "new_user"), ("3", "new_user"), ("2", "zero_agent_channel")])
        self.assertEqual(res.notes, [])

    def test_missing_agent_column_only_disables_zero_rule(self):
        bot = B.BanBot(self.cfg, ctx=None, live_reject=False, live_ban=False)
        bot.last_headers = ["UID", "用户类型", "今日充值", "今日充值次数", "总充值", "总提现"]
        res = B.SiteBan("x7-1")
        bot.direct_candidates([], res)
        self.assertTrue(any("总代 0 / 渠道 0" in n and "没跑" in n for n in res.notes))
        self.assertFalse(any("规则②" in n for n in res.notes))

    def test_report_title(self):
        r = B.SiteBan("x7-1")
        r.direct_planned = [BR.DirectBan(z(uid="9"), "zero_agent_channel", "理由")]
        txt = B.format_report(1, datetime(2026, 12, 8, 10, 0), datetime(2026, 12, 8, 10, 5), [r], False, False, False)
        self.assertIn("总代0渠道0", txt)
        self.assertIn("该禁 1 个号", txt)


class FullUid(unittest.TestCase):
    def test_abbrev_detect(self):
        for s in ("1268...55224", "2882…09288", "1268 ... 55224"):
            self.assertTrue(B.uid_is_abbreviated(s), s)
        self.assertFalse(B.uid_is_abbreviated("12681234555224"))

    def test_parse_uid_keeps_abbrev_whole(self):
        self.assertEqual(B.parse_uid("1268...55224"), "1268...55224")
        self.assertEqual(B.parse_uid(" 1729 0001 1234 "), "172900011234")

    def test_matches_shown(self):
        self.assertTrue(B.uid_matches_shown("12681234555224", "1268...55224"))
        self.assertTrue(B.uid_matches_shown("28821234509288", "2882…09288"))
        self.assertFalse(B.uid_matches_shown("12681234555225", "1268...55224"))
        self.assertFalse(B.uid_matches_shown("99991234555224", "1268...55224"))
        self.assertFalse(B.uid_matches_shown("126855224", "1268...55224"))       # 不比缩写长
        self.assertFalse(B.uid_matches_shown("1268abc55224", "1268...55224"))

    def test_pick_full_uid(self):
        self.assertEqual(B.pick_full_uid("1268...55224", {"full": "12681234555224"}), "12681234555224")
        self.assertEqual(B.pick_full_uid("1268...55224", {"full": ""}), "1268...55224")
        self.assertEqual(B.pick_full_uid("1268...55224", None), "1268...55224")
        self.assertEqual(B.pick_full_uid("1268...55224", {"full": "99990000000001"}), "1268...55224")  # 对不上不用

    def test_parse_orders_uses_full_uid(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        h = ["", "UID", "平台订单号", "状态", "账号状态", "提现金额", "同IP数", "同设备数", "同CPF数"]
        rows = [["", "1268...55224", "p1", "待审核", "启用", "10", "1", "1", "1"],
                ["", "1210...15052", "p2", "待审核", "启用", "10", "1", "1", "1"]]
        infos = [{"shown": "1268...55224", "full": "12681234555224"}, None]
        got = B.parse_orders(h, rows, cfg["columns"], infos)
        self.assertEqual([o.uid for o in got], ["12681234555224", "1210...15052"])

    def test_row_uid_for_related_tick(self):
        r = {"cells": ["", "1268...55224"], "uid_info": {"full": "12681234555224"}}
        self.assertEqual(B.row_uid(r, 1), "12681234555224")

    def test_report_flags_abbreviated(self):
        r = B.SiteBan("x7-1")
        r.rejected = [("1268...55224", "p1"), ("172900011234", "p2")]
        txt = B.format_report(1, datetime(2026, 12, 8, 10, 0), datetime(2026, 12, 8, 10, 5), [r], True, True, False)
        self.assertIn("UID 1268...55224", txt)
        self.assertIn("没读到完整 UID", txt)
        r.rejected = [("172900011234", "p2")]
        txt = B.format_report(1, datetime(2026, 12, 8, 10, 0), datetime(2026, 12, 8, 10, 5), [r], True, True, False)
        self.assertNotIn("没读到完整 UID", txt)


CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")


def extract_js() -> str:
    js = B.JS_EXTRACT
    return js


@unittest.skipUnless(CHROME, "没有 Chrome，跳过页面 JS 测试")
class FullUidInBrowser(unittest.TestCase):
    """用本机 Chrome 无头模式跑 JS_EXTRACT（本地假表格，不开任何网站）。"""

    def run_page(self, body: str):
        js = extract_js()
        html = f"""<!doctype html><html><body>{body}
<script>
const JS_EXTRACT = {js};
const cfg = {{root: '', table: '.el-table', table_header_cells: '.el-table__header-wrapper th',
  table_body_rows: '.el-table__body-wrapper tbody tr', row_cells: 'td', checked: '.el-checkbox.is-checked', must: 'UID', uid_header: 'UID'}};
document.title = JSON.stringify(JS_EXTRACT(cfg));
</script></body></html>"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.html")
            with open(p, "w", encoding="utf-8") as f:
                f.write(html)
            out = subprocess.run([CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--dump-dom", "file://" + p],
                                 capture_output=True, text=True, timeout=60).stdout
        m = re.search(r"<title>(.*?)</title>", out, re.S)
        import html as H
        return json.loads(H.unescape(m.group(1)))

    HEAD = '<div class="el-table"><div class="el-table__header-wrapper"><table><thead><tr><th></th><th>UID</th><th>状态</th></tr></thead></table></div><div class="el-table__body-wrapper"><table><tbody>'
    TAIL = '</tbody></table></div></div>'

    def uid_cell(self, shown, extra_attr="", copy=True):
        return (f'<td><div class="cell"><span class="user-profile-link user-profile-link--wrap" {extra_attr}>'
                f'<span class="el-tag"><span class="el-tag__content">{shown}</span></span>'
                + ('<i class="el-icon user-profile-link__copy" title="复制 UID"></i>' if copy else '') + '</span></div></td>')

    def test_full_uid_from_data_attr_and_vue(self):
        rows = (
            '<tr><td><label class="el-checkbox"></label></td>' + self.uid_cell("1268...55224", 'data-uid="12681234555224"') + '<td>待审核</td></tr>'
            '<tr><td><label class="el-checkbox"></label></td>' + self.uid_cell("1210...15052") + '<td>待审核</td></tr>'
            '<tr><td><label class="el-checkbox"></label></td>' + self.uid_cell("7493...52564") + '<td>待审核</td></tr>'
            '<tr><td><label class="el-checkbox"></label></td>' + self.uid_cell("172900011234", "", copy=False) + '<td>待审核</td></tr>'
        )
        script = """<script>
          // 第二行：Vue3 风格，完整 UID 存在组件 props 里；第三行：什么都没有
          const trs = document.querySelectorAll('tbody tr');
          trs[1].querySelector('.user-profile-link').__vueParentComponent = {props: {uid: 12109999915052, other: 'x'}};
        </script>"""
        res = self.run_page(self.HEAD + rows + self.TAIL + script)
        infos = [r["uid_info"] for r in res["rows"]]
        self.assertEqual(infos[0]["full"], "12681234555224")
        self.assertEqual(infos[0]["source"], "data-uid")
        self.assertEqual(infos[1]["full"], "12109999915052")
        self.assertTrue(infos[1]["source"].startswith("vue"))
        self.assertEqual(infos[2]["full"], "")
        self.assertTrue(infos[2]["abbreviated"])
        self.assertEqual(infos[3]["full"], "172900011234")
        self.assertFalse(infos[3]["abbreviated"])

    def test_mismatched_candidate_ignored(self):
        rows = '<tr><td><label class="el-checkbox"></label></td>' + self.uid_cell("1268...55224", 'data-uid="99990000011111"') + '<td>待审核</td></tr>'
        res = self.run_page(self.HEAD + rows + self.TAIL)
        self.assertEqual(res["rows"][0]["uid_info"]["full"], "")


if __name__ == "__main__":
    unittest.main()
