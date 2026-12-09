# -*- coding: utf-8 -*-
"""一键升级的干活脚本（由 一键升级.bat 调用，只用 Python 标准库）。

做的事：
  1. 打开 bat 已经下载好的 GitHub 压缩包（--zip），在里面按名字找到本软件的子文件夹（不写死最外层文件夹名）；
  2. 先全部读出来检查一遍，读不出来/找不到就直接退出，什么都不改；
  3. 把当前文件夹里的代码备份到 _bak_日期-时间 里；
  4. 只覆盖代码文件；绝不动 config.json、sites.txt、browser-profile、venv、logs、state*.json、备份文件夹；
  5. requirements.txt 变了就用 venv 里的 python 重新 pip install；
  6. 打印旧版本和新版本。
本脚本不改任何审核/禁用规则，也不会点任何按钮。
"""
import argparse
import fnmatch
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime

SCRIPT_NAME = "会员管理-禁用-可用版"      # 仓库里本软件所在的文件夹名

# 这些名字（任意一层）永远不碰：不覆盖、不删除
KEEP_NAMES = {"config.json", "sites.txt", "browser-profile", "venv", "logs", "__pycache__", ".pytest_cache"}
KEEP_PATTERNS = ["state*.json", "_bak_*", "*.pyc", "stop.txt", "monitor-off.flag", "*cookie*", "*.log"]
SELF_BAT = "一键升级.bat"             # 正在运行的 bat 不覆盖自己（cmd 边读边执行，中途换文件会出错）


def say(msg=""):
    try:
        print(msg)
    except Exception:
        print(str(msg).encode("ascii", "replace").decode("ascii"))


def kept(rel_parts):
    """rel_parts 是相对路径的各段；命中保护名单就返回 True"""
    for p in rel_parts:
        if p in KEEP_NAMES:
            return True
        for pat in KEEP_PATTERNS:
            if fnmatch.fnmatch(p.lower(), pat.lower()):
                return True
    return False


def fix_name(info):
    """GitHub 的 zip 文件名是 UTF-8；没打 UTF-8 标记时 Python 会按 cp437 解，这里还原。"""
    name = info.filename
    if not (info.flag_bits & 0x800):
        try:
            name = name.encode("cp437").decode("utf-8")
        except Exception:
            pass
    return name


def read_version(path):
    try:
        with open(path, "rb") as f:
            txt = f.read().decode("utf-8-sig", "replace").strip()
        return txt.splitlines()[0].strip() if txt else "（空）"
    except OSError:
        return "（没有 version.txt，可能是旧版）"


def find_prefix(names):
    """在压缩包里找 <最外层>/<SCRIPT_NAME>/ 或 <SCRIPT_NAME>/ ，返回带结尾斜杠的前缀；找不到返回 None"""
    cands = []
    for n in names:
        parts = n.split("/")
        for i in range(0, min(3, len(parts) - 1)):
            if parts[i] == SCRIPT_NAME:
                cands.append("/".join(parts[:i + 1]) + "/")
                break
    if not cands:
        return None
    # 同时有多个时取含 version.txt 的，再取最短的
    withver = [c for c in set(cands) if (c + "version.txt") in names]
    pool = withver or list(set(cands))
    return sorted(pool, key=lambda c: (len(c), c))[0]


def load_new_files(zip_path):
    """返回 {相对路径(用/分隔): bytes}，已跳过保护名单。出错抛异常。"""
    if not zipfile.is_zipfile(zip_path):
        raise RuntimeError("下载下来的文件不是有效的压缩包")
    out = {}
    with zipfile.ZipFile(zip_path) as z:
        entries = [(fix_name(i), i) for i in z.infolist()]
        names = set(n for n, _ in entries)
        prefix = find_prefix(names)
        if not prefix:
            raise RuntimeError(f"压缩包里没有找到「{SCRIPT_NAME}」这个文件夹")
        for name, info in entries:
            if info.is_dir() or not name.startswith(prefix):
                continue
            rel = name[len(prefix):]
            parts = [p for p in rel.split("/") if p]
            if not parts or ".." in parts or kept(parts):
                continue
            out[rel] = z.read(info)
    if not out:
        raise RuntimeError(f"压缩包里「{SCRIPT_NAME}」文件夹是空的")
    return out


def current_code_files(base):
    """当前文件夹里属于代码的文件（相对路径列表），跳过保护名单。"""
    res = []
    for root, dirs, files in os.walk(base):
        rel_root = os.path.relpath(root, base)
        rel_parts = [] if rel_root == "." else rel_root.split(os.sep)
        dirs[:] = [d for d in dirs if not kept(rel_parts + [d])]
        for fn in files:
            if kept(rel_parts + [fn]):
                continue
            res.append("/".join(rel_parts + [fn]))
    return sorted(res)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True, help="已下载的 main.zip 路径")
    ap.add_argument("--dir", default=os.path.dirname(os.path.abspath(__file__)), help="要升级的文件夹（默认本脚本所在文件夹）")
    args = ap.parse_args(argv)
    base = os.path.abspath(args.dir)

    old_ver = read_version(os.path.join(base, "version.txt"))
    say(f"当前版本：{old_ver}")

    try:
        new_files = load_new_files(args.zip)
    except Exception as e:
        say(f"升级失败：{e}")
        say("没有改动任何文件。")
        return 2
    new_ver = (new_files.get("version.txt") or b"").decode("utf-8-sig", "replace").strip().splitlines()
    new_ver = new_ver[0].strip() if new_ver else "（新版没有 version.txt）"
    say(f"最新版本：{new_ver}")

    # 找出真正有变化的文件
    changed, added = [], []
    for rel, data in sorted(new_files.items()):
        if rel == SELF_BAT and os.path.exists(os.path.join(base, SELF_BAT)):
            continue
        dst = os.path.join(base, *rel.split("/"))
        if not os.path.exists(dst):
            added.append(rel)
        else:
            try:
                with open(dst, "rb") as f:
                    if f.read() != data:
                        changed.append(rel)
            except OSError:
                changed.append(rel)
    if not changed and not added:
        say("已经是最新版，不用升级。没有改动任何文件。")
        return 0

    old_req = None
    req_path = os.path.join(base, "requirements.txt")
    if os.path.exists(req_path):
        with open(req_path, "rb") as f:
            old_req = f.read()

    # 备份：当前所有代码文件 + config.json + sites.txt（只是留一份，方便回退）
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = os.path.join(base, "_bak_" + stamp)
    try:
        os.makedirs(bak, exist_ok=True)
        to_bak = current_code_files(base) + [n for n in ("config.json", "sites.txt") if os.path.exists(os.path.join(base, n))]
        for rel in to_bak:
            src = os.path.join(base, *rel.split("/"))
            dst = os.path.join(bak, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
    except Exception as e:
        say(f"备份失败：{e}")
        say("为了安全，没有升级，没有改动任何代码文件。")
        return 3
    say(f"已备份旧版到：{bak}")

    done = 0
    try:
        for rel in added + changed:
            dst = os.path.join(base, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = dst + ".upgrade_tmp"
            with open(tmp, "wb") as f:
                f.write(new_files[rel])
            os.replace(tmp, dst)
            done += 1
    except Exception as e:
        say(f"覆盖文件时出错：{e}")
        say(f"已经覆盖了 {done} 个文件。旧版完整备份在 {bak}，可以手动拷回来。")
        return 4

    say(f"已更新 {len(changed)} 个文件，新增 {len(added)} 个文件。")
    for rel in changed:
        say("  更新  " + rel)
    for rel in added:
        say("  新增  " + rel)
    say("config.json、sites.txt、登录信息、日志、状态文件都没动。")

    new_req = new_files.get("requirements.txt")
    if new_req is not None and new_req != old_req:
        vpy = os.path.join(base, "venv", "Scripts", "python.exe")
        if not os.path.exists(vpy):
            vpy = os.path.join(base, "venv", "bin", "python")
        if os.path.exists(vpy):
            say("requirements.txt 有变化，正在更新依赖包 ...")
            rc = subprocess.call([vpy, "-m", "pip", "install", "-r", os.path.join(base, "requirements.txt")])
            if rc != 0:
                say("依赖包更新失败，请双击 安装.bat 再装一次。")
                return 5
            say("依赖包更新完成。")
        else:
            say("requirements.txt 有变化，但没找到 venv，请双击 安装.bat 装一下。")

    say(f"升级完成：{old_ver}  →  {new_ver}")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    sys.exit(main())
