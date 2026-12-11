# -*- coding: utf-8 -*-
"""打包检查：.bat 必须是 GBK、无 BOM、CRLF、不带 chcp 65001；汉字尾字节不撞 cmd 特殊字符。"""
import os
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED = ["安装.bat", "开始运行.bat", "循环运行.bat", "停止.bat", "只看模式.bat", "自测.bat", "一键升级.bat"]
SPECIAL = set(b'&|<>^()%!"`\\\'~{}[]@')


class Bats(unittest.TestCase):
    def test_bats(self):
        self.assertEqual(sorted(n for n in os.listdir(HERE) if n.endswith(".bat")), sorted(EXPECTED))
        for n in EXPECTED:
            raw = open(os.path.join(HERE, n), "rb").read()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), n)
            raw.decode("cp936")
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), n)
            self.assertNotIn(b"chcp 65001", raw, n)
            i = 0
            while i < len(raw):
                if raw[i] >= 0x81 and i + 1 < len(raw):
                    self.assertNotIn(raw[i + 1], SPECIAL, n)
                    i += 2
                else:
                    i += 1

    def test_bat_args(self):
        def txt(n):
            return open(os.path.join(HERE, n), "rb").read().decode("cp936")
        self.assertIn("s7p_review.py --loop", txt("循环运行.bat"))
        self.assertIn("s7p_review.py --dry-run", txt("只看模式.bat"))
        self.assertNotIn("--dry-run", txt("开始运行.bat"))
        self.assertNotIn("--dry-run", txt("循环运行.bat"))
