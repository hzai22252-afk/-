# -*- coding: utf-8 -*-
"""打包检查：中文名 .bat 必须是 GBK(cp936)、无 BOM、CRLF、不带 chcp 65001；汉字尾字节不能撞 cmd 特殊字符；
调用的命令行参数要和 apex_review.py 的 argparse 一致；config 带渠道黑名单。"""
import json
import os
import re
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_BATS = ["安装.bat", "开始运行.bat", "循环运行.bat", "停止.bat", "只看模式.bat", "自测.bat", "一键升级.bat"]
SPECIAL = set(b'&|<>^()%!"`\\\'~{}[]@')


def read_bat(n):
    return open(os.path.join(HERE, n), "rb").read()


class Bats(unittest.TestCase):
    def test_bats_gbk_crlf(self):
        bats = [n for n in os.listdir(HERE) if n.endswith(".bat")]
        self.assertEqual(sorted(bats), sorted(EXPECTED_BATS))
        for n in bats:
            raw = read_bat(n)
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), n)
            raw.decode("cp936")
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), n)
            self.assertTrue(raw.endswith(b"\r\n"), n)
            self.assertNotIn(b"chcp 65001", raw, n)

    def test_bats_trail_bytes_safe(self):
        for n in EXPECTED_BATS:
            raw = read_bat(n)
            i = 0
            while i < len(raw):
                if raw[i] >= 0x81 and i + 1 < len(raw):
                    self.assertNotIn(raw[i + 1], SPECIAL, f"{n} 偏移{i} 汉字尾字节撞 cmd 特殊字符")
                    i += 2
                else:
                    i += 1

    def test_bats_call_existing_bats_only(self):
        for n in EXPECTED_BATS:
            txt = read_bat(n).decode("cp936")
            for m in re.findall(r'call "%~dp0([^"]+)"', txt):
                self.assertIn(m, EXPECTED_BATS, f"{n} 调用了不存在的 {m}")

    def test_bat_args(self):
        cmd = {n: re.findall(r"apex_review\.py([^\r\n]*)", read_bat(n).decode("cp936")) for n in EXPECTED_BATS}
        self.assertEqual([a.split() for a in cmd["开始运行.bat"]], [["--submit", "--once"]])
        self.assertEqual([a.split() for a in cmd["循环运行.bat"]], [["--submit"]])
        self.assertEqual([a.split() for a in cmd["只看模式.bat"]], [["--once"]])      # 没有 --submit = 只看
        self.assertNotIn("--submit", read_bat("只看模式.bat").decode("cp936").replace("--submit=真审", ""))

    def test_never_ban_wording_and_stop(self):
        self.assertIn(b"stop.txt", read_bat("停止.bat"))

    def test_config_has_kill_channel_rule(self):
        cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
        r = cfg["kill_channel_rule"]
        self.assertTrue(r["enabled"])
        self.assertEqual(r["channels"], {"og7": ["23858", "15795"], "n7": ["11722"], "m7": ["7850"], "r9": ["14993"]})
        self.assertEqual(cfg["report_txt_path"], "")


if __name__ == "__main__":
    unittest.main()
