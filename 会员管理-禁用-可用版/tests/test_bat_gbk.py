# -*- coding: utf-8 -*-
"""所有 .bat 必须是 GBK（代码页 936）、CRLF，且中文字的 GBK 字节里不含会被 CMD 当分隔符的字节（& | < > ^ 等）。"""
import glob, os, re, unittest
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPECIAL = {0x26: "&", 0x7C: "|", 0x3C: "<", 0x3E: ">", 0x5E: "^", 0x28: "(", 0x29: ")", 0x25: "%", 0x21: "!", 0x22: '"'}


def gbk_trail_problems(raw: bytes):
    """逐字节走一遍：GBK 双字节字符的第二个字节如果是特殊符号，CMD 可能把它当命令分隔符。"""
    bad, i = [], 0
    while i < len(raw):
        b = raw[i]
        if 0x81 <= b <= 0xFE and i + 1 < len(raw):
            t = raw[i + 1]
            if t in SPECIAL:
                bad.append((i, raw[i:i + 2], SPECIAL[t]))
            i += 2
        else:
            i += 1
    return bad


class BatGbk(unittest.TestCase):
    def bats(self):
        return sorted(glob.glob(os.path.join(HERE, "*.bat")))

    def test_all_gbk_crlf_no_utf8(self):
        files = self.bats()
        self.assertGreaterEqual(len(files), 10)
        for f in files:
            raw = open(f, "rb").read()
            name = os.path.basename(f)
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), name + " 带了 UTF-8 BOM")
            try:
                raw.decode("gbk")
            except UnicodeDecodeError as e:
                self.fail(f"{name} 不是 GBK：{e}")
            try:
                raw.decode("ascii")
                ascii_only = True
            except UnicodeDecodeError:
                ascii_only = False
            if not ascii_only:
                with self.assertRaises(UnicodeDecodeError, msg=name + " 看起来还是 UTF-8"):
                    raw.decode("utf-8")
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), name)
            self.assertTrue(raw.endswith(b"\r\n"), name)
            self.assertNotIn(b"chcp 65001", raw, name)
            self.assertEqual(gbk_trail_problems(raw), [], name)

    def test_calls_point_to_existing_files(self):
        names = set(os.listdir(HERE))
        for f in self.bats():
            txt = open(f, "rb").read().decode("gbk")
            for m in re.findall(r'call "%~dp0([^"]+)"', txt):
                self.assertIn(m, names, f"{os.path.basename(f)} 调用了不存在的 {m}")


if __name__ == "__main__":
    unittest.main()
