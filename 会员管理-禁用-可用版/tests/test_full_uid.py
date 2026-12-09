# -*- coding: utf-8 -*-
"""完整 UID 抓取的测试（纯函数 + 用本机 Chrome 无头跑页面 JS，本地假表格，不开任何网站）。"""
import json, os, re, shutil, subprocess, sys, tempfile, unittest
from datetime import datetime
from decimal import Decimal as D
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ban_rules as BR
import apex_ban as B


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

    def test_api_uid_pool(self):
        body = {"code": 0, "data": {"list": [{"user_id": "5764607523050112480"}, {"user_id": "9223372036870651903"}, {"nickname": "x"}]}}
        pool = B.collect_api_uids(body)
        self.assertEqual(pool, ["5764607523050112480", "9223372036870651903"])
        self.assertEqual(B.collect_api_uids(None), [])
        self.assertEqual(B.resolve_uid_from_pool("5764...12480", pool), "5764607523050112480")
        self.assertEqual(B.resolve_uid_from_pool("5764...99999", pool), "5764...99999")      # 对不上不用
        self.assertEqual(B.resolve_uid_from_pool("5764...12480", pool + ["5764000000000012480"]), "5764...12480")  # 不唯一不用
        self.assertEqual(B.resolve_uid_from_pool("123456789012", pool), "123456789012")

    def test_related_list_uses_full_uid(self):
        cfg = B.load_config(os.path.join(HERE, "config.json"))
        h = ["", "UID", "充值金额", "账号状态"]
        rows = [["", "1268...55224", "10", "启用"], ["", "1210...15052", "10", "启用"]]
        infos = [{"shown": "1268...55224", "full": "12681234555224"}, None]
        got = B.parse_related(h, rows, cfg["related_columns"], infos)
        self.assertEqual([a.uid for a in got], ["12681234555224", "1210...15052"])

    def test_row_uid_for_related_tick(self):
        r = {"cells": ["", "1268...55224"], "uid_info": {"full": "12681234555224"}}
        self.assertEqual(B.row_uid(r, 1), "12681234555224")

    def test_report_flags_abbreviated(self):
        r = B.SiteBan("7x-000000")
        g = B.GroupRecord("7x-000000", "reg_ip", "1.2.3.4", 3)
        g.uids = ["1268...55224", "172900011234", "172900011235"]
        r.groups.append(g)
        txt = B.format_report(1, datetime(2026, 12, 8, 10, 0), datetime(2026, 12, 8, 10, 5), [r], True, False)
        self.assertIn("没读到完整 UID", txt)
        g.uids = ["172900011234", "172900011235", "172900011236"]
        txt = B.format_report(1, datetime(2026, 12, 8, 10, 0), datetime(2026, 12, 8, 10, 5), [r], True, False)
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
