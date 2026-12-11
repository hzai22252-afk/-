# -*- coding: utf-8 -*-
"""已关停的台子（q97 / brl77 / spin77）：读配置时跳过；一键升级把它们从本机 config.json 里安全删掉；
sasi大亮一 / sasi大亮二 的标签、账号密码、那一半的站都保留；重复升级不出错。
这里所有网址、账号、密码都是假的（.invalid）。"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import s7p_review as m  # noqa: E402
import upgrade_helper as uh  # noqa: E402

CLOSED = ("q97", "brl77", "spin77")


def site_line(name, tag="x"):
    return ('    {"name": "%s", "base_url": "https://admin.s%s.%s.invalid", "username": "u-%s", '
            '"password": "p-%s", "otp": "", "enabled": true}' % (name, name, name, name, tag))


def make_config(names, label="", loop=5, last_comma=False, crlf=False, bom=False):
    head = ['{', '  "_说明": "测试用",']
    if label:
        head.append('  "package_label": "%s",' % label)
    head.append('  "loop_interval_s": %d,' % loop)
    head.append('  "sites": [')
    body = [site_line(n) + ("," if i < len(names) - 1 else "") for i, n in enumerate(names)]
    tail = ['  ]', '}', '']
    txt = "\n".join(head + body + tail)
    if crlf:
        txt = txt.replace("\n", "\r\n")
    return (b"\xef\xbb\xbf" if bom else b"") + txt.encode("utf-8")


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def names_of(raw):
    return [s["name"] for s in json.loads(raw.decode("utf-8-sig"))["sites"]]


class LoadConfigSkipsClosed(unittest.TestCase):
    def test_skip_by_name_and_by_host(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "c.json")
        json.dump({"sites": [
            {"name": "q97", "base_url": "https://admin.a.x1.invalid"},
            {"base_url": "https://admin-b.brl77.invalid"},
            {"base_url": "https://admin.c.spin77.invalid"},
            {"name": "ok7", "base_url": "https://admin.d.ok7.invalid"},
            {"name": "q977", "base_url": "https://admin.e.q977.invalid"},
        ]}, open(p, "w", encoding="utf-8"))  # noqa: SIM115
        m._CLOSED_LOGGED.clear()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cfg = m.load_config(p)
            m.load_config(p)
        self.assertEqual([s["name"] for s in cfg["sites"]], ["ok7", "q977"])
        for c in CLOSED:
            self.assertEqual(buf.getvalue().count(f"{c} 台子已关停"), 1, c)

    def test_constants_match_helper(self):
        self.assertEqual(tuple(m.CLOSED_SITES), CLOSED)
        self.assertEqual(tuple(uh.CLOSED_SITES), CLOSED)


class CleanClosedSites(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = os.path.join(self.tmp.name, "config.json")

    def tearDown(self):
        self.tmp.cleanup()

    def baks(self):
        return sorted(n for n in os.listdir(self.tmp.name) if n.startswith("config.json.bak-"))

    def put(self, raw):
        with open(self.p, "wb") as f:
            f.write(raw)

    def get(self):
        with open(self.p, "rb") as f:
            return f.read()

    def test_dayiang1_remove_one_keep_everything_else(self):
        raw = make_config(["ok7", "spin77", "lv7", "samba"], label="sasi大亮一")
        self.put(raw)
        self.assertEqual(uh.clean_closed_sites(self.p), ["spin77"])
        new = self.get()
        self.assertEqual(names_of(new), ["ok7", "lv7", "samba"])
        a, b = json.loads(raw.decode()), json.loads(new.decode())
        self.assertEqual(b["package_label"], "sasi大亮一")
        self.assertEqual(b["loop_interval_s"], 5)
        self.assertEqual(b["sites"], [s for s in a["sites"] if s["name"] != "spin77"])    # 账号密码一字不差
        # 只少了那一行，别的行字节不变
        self.assertEqual(new.decode("utf-8").split("\n"), [l for l in raw.decode("utf-8").split("\n") if '"spin77"' not in l])
        self.assertEqual(len(self.baks()), 1)
        self.assertEqual(read_bytes(os.path.join(self.tmp.name, self.baks()[0])), raw)

    def test_dayiang2_remove_two_including_last_site(self):
        raw = make_config(["x9s", "q97", "s7p", "brl77"], label="sasi大亮二")
        self.put(raw)
        self.assertEqual(sorted(uh.clean_closed_sites(self.p)), ["brl77", "q97"])
        new = self.get()
        self.assertEqual(names_of(new), ["x9s", "s7p"])
        b = json.loads(new.decode())
        self.assertEqual(b["package_label"], "sasi大亮二")
        a = json.loads(raw.decode())
        self.assertEqual(b["sites"], [s for s in a["sites"] if s["name"] in ("x9s", "s7p")])      # 账号密码一字不差
        self.assertEqual(len(self.baks()), 1)

    def test_bom_and_crlf_kept(self):
        raw = make_config(["ok7", "q97", "lv7"], bom=True, crlf=True)
        self.put(raw)
        uh.clean_closed_sites(self.p)
        new = self.get()
        self.assertTrue(new.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", new)
        self.assertNotIn(b"\n", new.replace(b"\r\n", b""))
        self.assertEqual(names_of(new), ["ok7", "lv7"])

    def test_idempotent_and_no_backup_when_nothing_to_remove(self):
        self.put(make_config(["ok7", "lv7"], label="sasi大亮一"))
        before = self.get()
        self.assertEqual(uh.clean_closed_sites(self.p), [])
        self.assertEqual(self.get(), before)
        self.assertEqual(self.baks(), [])
        self.put(make_config(["ok7", "spin77"], label="sasi大亮一"))
        self.assertEqual(uh.clean_closed_sites(self.p), ["spin77"])
        after = self.get()
        self.assertEqual(uh.clean_closed_sites(self.p), [])          # 再来一次什么都不做
        self.assertEqual(self.get(), after)
        self.assertEqual(len(self.baks()), 1)

    def test_all_three_from_full_list(self):
        names = ["ok7", "spin77", "samba", "brl77", "z9", "q97", "vana7"]
        self.put(make_config(names))
        self.assertEqual(sorted(uh.clean_closed_sites(self.p)), sorted(CLOSED))
        self.assertEqual(names_of(self.get()), ["ok7", "samba", "z9", "vana7"])

    def test_bad_json_is_not_touched(self):
        self.put(b"{ not json")
        with self.assertRaises(ValueError):
            uh.clean_closed_sites(self.p)
        self.assertEqual(self.get(), b"{ not json")
        self.assertEqual(self.baks(), [])

    def test_check_config_at_startup_cleans_and_runs(self):
        self.put(make_config(["ok7", "q97", "lv7"], label="sasi大亮二"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = m.main(["--config", self.p, "--check-config"])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("已从 config.json 里删掉已关停的台子：q97", out)
        self.assertEqual(names_of(self.get()), ["ok7", "lv7"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(m.main(["--config", self.p, "--check-config"]), 0)
        self.assertNotIn("删掉", buf.getvalue())
        self.assertEqual(len(self.baks()), 1)


class UpgradeKeepsLabelAndCleans(unittest.TestCase):
    OLD_BAT = "@echo off\r\ntitle sasi大亮一\r\ncd /d \"%~dp0\"\r\necho old\r\n".encode("cp936")
    NEW_BAT = "@echo off\r\ntitle s7p自动审核 - 真审核循环\r\ncd /d \"%~dp0\"\r\necho new\r\n".encode("cp936")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.join(self.tmp.name, "sasi大亮一")
        os.makedirs(os.path.join(self.base, "tests"))
        self.zip = os.path.join(self.tmp.name, "main.zip")
        self.cfg_raw = make_config(["ok7", "spin77", "lv7"], label="sasi大亮一")
        self.w("config.json", self.cfg_raw)
        self.w("version.txt", b"20261211a\n")
        self.w("s7p_review.py", b"old code")
        self.w("循环运行.bat", self.OLD_BAT)
        self.w("一键升级.bat", b"OLD SELF")
        self.w("python-3.12.10-amd64.exe", b"local only")
        with zipfile.ZipFile(self.zip, "w") as z:
            def add(rel, data):
                z.writestr(zipfile.ZipInfo(f"-main/{uh.SCRIPT_NAME}/{rel}"), data)
            add("version.txt", b"20261211b\n")
            add("s7p_review.py", b"new code")
            add("循环运行.bat", self.NEW_BAT)
            add("一键升级.bat", b"NEW SELF")
            add("config.json", b'{"evil": 1}')

    def tearDown(self):
        self.tmp.cleanup()

    def w(self, rel, data):
        with open(os.path.join(self.base, rel), "wb") as f:
            f.write(data)

    def r(self, rel):
        with open(os.path.join(self.base, rel), "rb") as f:
            return f.read()

    def up(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = uh.main(["--zip", self.zip, "--dir", self.base])
        return rc, buf.getvalue()

    def test_full_flow_and_second_run_is_idempotent(self):
        rc, out = self.up()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.r("s7p_review.py"), b"new code")
        self.assertEqual(self.r("version.txt"), b"20261211b\n")
        self.assertEqual(self.r("一键升级.bat"), b"OLD SELF")
        self.assertEqual(self.r("python-3.12.10-amd64.exe"), b"local only")
        # 标签/账号密码保留，只少了 spin77
        cfg = json.loads(self.r("config.json").decode("utf-8"))
        self.assertEqual(cfg["package_label"], "sasi大亮一")
        self.assertNotIn("evil", cfg)
        old = json.loads(self.cfg_raw.decode("utf-8"))
        self.assertEqual(cfg["sites"], [s for s in old["sites"] if s["name"] != "spin77"])
        self.assertIn("spin77", out)
        # .bat：标题换回本机标签，其余字节是新版、GBK、CRLF
        bat = self.r("循环运行.bat")
        self.assertEqual(bat, "@echo off\r\ntitle sasi大亮一\r\ncd /d \"%~dp0\"\r\necho new\r\n".encode("cp936"))
        bat.decode("cp936")
        self.assertNotIn(b"chcp 65001", bat)
        # 备份：_bak_ 里有升级前的 config.json，另有 config.json.bak-关停台子-*
        baks = [n for n in os.listdir(self.base) if n.startswith("_bak_")]
        self.assertEqual(len(baks), 1)
        self.assertEqual(read_bytes(os.path.join(self.base, baks[0], "config.json")), self.cfg_raw)
        cbak = [n for n in os.listdir(self.base) if n.startswith("config.json.bak-关停台子-")]
        self.assertEqual(len(cbak), 1)
        self.assertEqual(read_bytes(os.path.join(self.base, cbak[0])), self.cfg_raw)
        # 第二次点升级：什么都不变，不再多出备份
        snap = {n: self.r(n) for n in os.listdir(self.base) if os.path.isfile(os.path.join(self.base, n))}
        listing = sorted(os.listdir(self.base))
        rc2, out2 = self.up()
        self.assertEqual(rc2, 0, out2)
        self.assertIn("已经是最新版", out2)
        self.assertEqual(sorted(os.listdir(self.base)), listing)
        for n, data in snap.items():
            self.assertEqual(self.r(n), data, n)

    def test_up_to_date_still_cleans_config(self):
        """已经是新版（比如第一次升级用的是旧的升级脚本），再点一次升级也会把已关停的台子删掉。"""
        self.w("version.txt", b"20261211b\n")
        self.w("s7p_review.py", b"new code")
        self.w("循环运行.bat", "@echo off\r\ntitle sasi大亮一\r\ncd /d \"%~dp0\"\r\necho new\r\n".encode("cp936"))
        rc, out = self.up()
        self.assertEqual(rc, 0, out)
        self.assertIn("已经是最新版", out)
        self.assertEqual(names_of(self.r("config.json")), ["ok7", "lv7"])
        self.assertEqual([n for n in os.listdir(self.base) if n.startswith("_bak_")], [])
        self.assertEqual(len([n for n in os.listdir(self.base) if n.startswith("config.json.bak-关停台子-")]), 1)

    def test_no_label_user_gets_repo_bat_title(self):
        raw = make_config(["ok7", "lv7"])          # 没有 package_label（原来的完整版）
        self.w("config.json", raw)
        self.w("循环运行.bat", "@echo off\r\ntitle s7p自动审核 - 旧\r\n".encode("cp936"))
        rc, out = self.up()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.r("循环运行.bat"), self.NEW_BAT)
        self.assertEqual(self.r("config.json"), raw)
        self.assertEqual([n for n in os.listdir(self.base) if n.startswith("config.json.bak-")], [])


class NoNewButtons(unittest.TestCase):
    def test_helper_and_review_buttons(self):
        with open(os.path.join(HERE, "s7p_review.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src.count(".click("), 6)
        for bad in ("batch_reject", "batch_black", "batch_user_ban", "/export", "select_all"):
            self.assertNotIn(bad, src)
        with open(os.path.join(HERE, "upgrade_helper.py"), encoding="utf-8") as f:
            helper = f.read()
        self.assertNotIn(".click(", helper)
        self.assertNotIn("playwright", helper.lower())


if __name__ == "__main__":
    unittest.main()
