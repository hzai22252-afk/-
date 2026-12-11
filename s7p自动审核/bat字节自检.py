# -*- coding: utf-8 -*-
"""逐字节检查 .bat：cp936 可解码、CRLF、无 BOM、无 chcp 65001；
多字节汉字的【尾字节】不能撞上 cmd 特殊字符（& | < > ^ ( ) % ! " ` 以及 \\ ' ; , = ~ { } [ ] @）。"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
SPECIAL = set(b'&|<>^()%!"`\\\'~{}[]@')
bad = 0
for n in sorted(os.listdir(HERE)):
    if not n.endswith(".bat"):
        continue
    raw = open(os.path.join(HERE, n), "rb").read()
    problems = []
    if raw.startswith(b"\xef\xbb\xbf"): problems.append("带 BOM")
    if b"chcp 65001" in raw: problems.append("含 chcp 65001")
    if b"\n" in raw.replace(b"\r\n", b""): problems.append("有非 CRLF 换行")
    try: raw.decode("cp936")
    except Exception as e: problems.append(f"cp936 解码失败 {e}")
    i, multi = 0, 0
    while i < len(raw):
        b = raw[i]
        if b >= 0x81 and i + 1 < len(raw):
            multi += 1
            t = raw[i + 1]
            if t in SPECIAL:
                ln = raw[:i].count(b"\r\n") + 1
                problems.append(f"第{ln}行 汉字 {raw[i:i+2].decode('cp936','replace')} 尾字节 0x{t:02X}={chr(t)!r} 撞特殊字符")
            i += 2
        else:
            i += 1
    print(("OK   " if not problems else "FAIL ") + n + f"  (汉字{multi}个, {len(raw)}字节)")
    for p in problems: print("     -", p)
    bad += bool(problems)
print("结果：全部通过" if not bad else f"结果：{bad} 个有问题")
sys.exit(1 if bad else 0)
