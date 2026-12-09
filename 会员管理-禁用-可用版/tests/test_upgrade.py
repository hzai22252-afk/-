# -*- coding: utf-8 -*-
"""一键升级：升级脚本逻辑 + 一键升级.bat 字节检查（不联网，用假的压缩包）。"""
import os
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import upgrade_helper as uh  # noqa: E402

SPECIAL = set(b'&|<>^()%!"`\\\'~{}[]@')


def make_zip(path, files, top="--main", utf8_flag=True):
    with zipfile.ZipFile(path, "w") as z:
        for rel, data in files.items():
            zi = zipfile.ZipInfo(f"{top}/{uh.SCRIPT_NAME}/{rel}" if top else f"{uh.SCRIPT_NAME}/{rel}")
            if not utf8_flag:
                zi.flag_bits &= ~0x800
            z.writestr(zi, data)
        z.writestr(f"{top}/README.md", b"x")
        z.writestr(f"{top}/别的软件/foo.py", b"other")


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.join(self.tmp.name, "cur")
        os.makedirs(os.path.join(self.base, "tests"))
        os.makedirs(os.path.join(self.base, "browser-profile"))
        os.makedirs(os.path.join(self.base, "venv"))
        os.makedirs(os.path.join(self.base, "logs"))
        self.w("version.txt", b"old1\n")
        self.w("a.py", b"old a")
        self.w("tests/t.py", b"old t")
        self.w("config.json", b'{"mine": 1}')
        self.w("sites.txt", b"https://secret.example/x")
        self.w("state.json", b"{}")
        self.w("browser-profile/Cookies", b"c")
        self.w("venv/x", b"v")
        self.w("logs/l.log", b"l")
        self.zip = os.path.join(self.tmp.name, "main.zip")

    def tearDown(self):
        self.tmp.cleanup()

    def w(self, rel, data):
        p = os.path.join(self.base, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def r(self, rel):
        with open(os.path.join(self.base, *rel.split("/")), "rb") as f:
            return f.read()

    def new_files(self):
        return {"version.txt": b"new2\n", "a.py": b"new a", "b.py": b"brand new", "tests/t.py": b"new t",
                "config.json": b'{"evil": 1}', "sites.txt": b"evil", "state.json": b"evil",
                "browser-profile/Cookies": b"evil", "venv/x": b"evil", "logs/l.log": b"evil",
                "_bak_x/y.py": b"evil", "__pycache__/z.pyc": b"evil", "一键升级.bat": b"NEWBAT"}

    def run_up(self):
        return uh.main(["--zip", self.zip, "--dir", self.base])

    def test_upgrade_keeps_user_files(self):
        make_zip(self.zip, self.new_files())
        self.assertEqual(self.run_up(), 0)
        self.assertEqual(self.r("a.py"), b"new a")
        self.assertEqual(self.r("b.py"), b"brand new")
        self.assertEqual(self.r("tests/t.py"), b"new t")
        self.assertEqual(self.r("version.txt"), b"new2\n")
        for rel, data in [("config.json", b'{"mine": 1}'), ("sites.txt", b"https://secret.example/x"), ("state.json", b"{}"),
                          ("browser-profile/Cookies", b"c"), ("venv/x", b"v"), ("logs/l.log", b"l")]:
            self.assertEqual(self.r(rel), data, rel)
        self.assertFalse(os.path.exists(os.path.join(self.base, "_bak_x")))
        self.assertEqual(self.r("一键升级.bat"), b"NEWBAT", "本机没有一键升级.bat 时要补上")
        baks = [n for n in os.listdir(self.base) if n.startswith("_bak_")]
        self.assertEqual(len(baks), 1)
        self.assertEqual(open(os.path.join(self.base, baks[0], "a.py"), "rb").read(), b"old a")
        self.assertEqual(open(os.path.join(self.base, baks[0], "config.json"), "rb").read(), b'{"mine": 1}')

    def test_top_folder_name_free_and_no_utf8_flag(self):
        make_zip(self.zip, self.new_files(), top="随便什么名字-main", utf8_flag=False)
        self.assertEqual(self.run_up(), 0)
        self.assertEqual(self.r("a.py"), b"new a")

    def test_up_to_date_changes_nothing(self):
        files = {"version.txt": b"old1\n", "a.py": b"old a", "tests/t.py": b"old t"}
        make_zip(self.zip, files)
        self.assertEqual(self.run_up(), 0)
        self.assertEqual([n for n in os.listdir(self.base) if n.startswith("_bak_")], [])

    def test_bad_zip_changes_nothing(self):
        with open(self.zip, "wb") as f:
            f.write(b"<html>404</html>")
        self.assertEqual(self.run_up(), 2)
        self.assertEqual(self.r("a.py"), b"old a")
        self.assertEqual([n for n in os.listdir(self.base) if n.startswith("_bak_")], [])

    def test_wrong_folder_in_zip_changes_nothing(self):
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr("--main/别的软件/a.py", b"x")
        self.assertEqual(self.run_up(), 2)
        self.assertEqual(self.r("a.py"), b"old a")



    def test_existing_upgrade_bat_not_overwritten(self):
        self.w("一键升级.bat", b"OLD BAT RUNNING")
        make_zip(self.zip, self.new_files())
        self.assertEqual(self.run_up(), 0)
        self.assertEqual(self.r("一键升级.bat"), b"OLD BAT RUNNING", "正在运行的升级 bat 不覆盖")

class UpgradeBat(unittest.TestCase):
    def test_bat_bytes(self):
        raw = open(os.path.join(HERE, "一键升级.bat"), "rb").read()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        raw.decode("cp936")
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertTrue(raw.endswith(b"\r\n"))
        self.assertNotIn(b"chcp 65001", raw)
        i = 0
        while i < len(raw):
            if raw[i] >= 0x81 and i + 1 < len(raw):
                self.assertNotIn(raw[i + 1], SPECIAL, f"偏移{i} 汉字尾字节撞 cmd 特殊字符")
                i += 2
            else:
                i += 1
        txt = raw.decode("cp936")
        self.assertIn("curl.exe", txt)
        self.assertIn("upgrade_helper.py", txt)
        self.assertIn("archive/refs/heads/main.zip", txt)
        self.assertIn("停止.bat", txt)

    def test_helper_has_no_secret_and_no_clicks(self):
        src = open(os.path.join(HERE, "upgrade_helper.py"), encoding="utf-8").read().lower()
        for bad in ("playwright", "click(", "password", "token"):
            self.assertNotIn(bad, src)



if __name__ == "__main__":
    unittest.main()
