# -*- coding: utf-8 -*-
"""一键升级的干活脚本（由 一键升级.bat 调用，只用 Python 标准库）。

做的事：
  1. 打开 bat 已经下载好的 GitHub 压缩包（--zip），在里面按名字找到本软件的子文件夹（不写死最外层文件夹名）；
  2. 先全部读出来检查一遍，读不出来/找不到就直接退出，什么都不改；
  3. 把当前文件夹里的代码备份到 _bak_日期-时间 里；
  4. 只覆盖代码文件；绝不动 config.json、sites.txt、browser-profile、venv、logs、state*.json、备份文件夹；
  5. requirements.txt 变了就用 venv 里的 python 重新 pip install；
  6. 把已关停的台子（q97 / brl77 / spin77）从本机 config.json 里删掉：删之前先备份一份
     config.json.bak-关停台子-日期时间，只删那几行，别的台子、账号、设置一个字都不改；重复运行不会出错；
  7. 本机 config.json 里有 package_label（sasi大亮一 / sasi大亮二）时，新换上的 .bat 窗口标题继续用这个标签；
  8. 打印旧版本和新版本。
本脚本不改任何审核/禁用规则，也不会点任何按钮。
"""
import argparse
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from urllib.parse import urlparse

SCRIPT_NAME = "s7p自动审核"     # 仓库里本软件所在的文件夹名

# 这些名字（任意一层）永远不碰：不覆盖、不删除
KEEP_NAMES = {"config.json", "sites.txt", "private", "账号.txt", "accounts.txt", "accounts.json", "browser-profile", "venv", "logs", "__pycache__", ".pytest_cache"}
KEEP_PATTERNS = ["state*.json", "resume.json", "_bak_*", "config.json.bak*", "*.pyc", "stop.txt", "monitor-off.flag", "*cookie*", "*.log"]
SELF_BAT = "一键升级.bat"             # 正在运行的 bat 不覆盖自己（cmd 边读边执行，中途换文件会出错）
CLOSED_SITES = ("q97", "brl77", "spin77")     # 已关停的台子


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


def site_code(site):
    """config.json 里一个站（字典）的名字；名字没写就取网址里的站名。统一小写。"""
    names = []
    if isinstance(site, dict):
        names.append(str(site.get("name") or "").strip().lower())
        try:
            host = urlparse(str(site.get("base_url") or "").strip()).hostname or ""
        except ValueError:
            host = ""
        labels = [x for x in host.lower().split(".") if x]
        if len(labels) >= 2:
            names.append(labels[-2])
    return names


def is_closed(site, closed):
    return any(n in closed for n in site_code(site))


def clean_closed_sites(config_path, closed=CLOSED_SITES):
    """把已关停的台子从 config.json 里删掉。返回被删掉的台子名列表。

    没有要删的：什么都不动（不备份、不改），返回空列表（所以重复运行没有副作用）。
    有要删的：先备份成 config.json.bak-关停台子-日期时间；优先只删那几行（保持原来的排版），
    删完重新读一遍确认「剩下的台子和别的设置跟原来完全一样」才写回，不对就不写。
    """
    with open(config_path, "rb") as f:
        raw = f.read()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    cfg = json.loads(text)
    sites = cfg.get("sites") if isinstance(cfg, dict) else None
    if not isinstance(sites, list):
        return []
    drop = [i for i, x in enumerate(sites) if is_closed(x, closed)]
    if not drop:
        return []
    removed = []
    for i in drop:
        nm = sites[i].get("name") or next((c for c in site_code(sites[i]) if c in closed), "")
        removed.append(str(nm))
    expect = dict(cfg)
    expect["sites"] = [x for i, x in enumerate(sites) if i not in set(drop)]

    new_text = None
    # 办法一：一行一个站，只删那几行
    kept, dropped = [], 0
    for line in text.split("\n"):
        one = line.strip().rstrip(",")
        if one.startswith("{") and one.endswith("}"):
            try:
                obj = json.loads(one)
            except ValueError:
                obj = None
            if isinstance(obj, dict) and is_closed(obj, closed):
                dropped += 1
                continue
        kept.append(line)
    if dropped == len(drop):
        try:
            cand = "\n".join(kept)
            if json.loads(cand) == expect:
                new_text = cand
        except ValueError:
            pass
    # 办法二：整个重新写出（最后一个站被删、排版不规整时才会走到这里）
    if new_text is None:
        new_text = json.dumps(expect, ensure_ascii=False, indent=2) + "\n"
        if "\r\n" in text:
            new_text = new_text.replace("\n", "\r\n")
        if json.loads(new_text) != expect:
            raise RuntimeError("删台子后核对不一致，没有改 config.json")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = config_path + ".bak-关停台子-" + stamp
    n = 1
    while os.path.exists(bak):
        n += 1
        bak = f"{config_path}.bak-关停台子-{stamp}-{n}"
    shutil.copy2(config_path, bak)
    tmp = config_path + ".upgrade_tmp"
    with open(tmp, "wb") as f:
        f.write((b"\xef\xbb\xbf" if has_bom else b"") + new_text.encode("utf-8"))
    os.replace(tmp, config_path)
    return removed


def local_label(base):
    """本机 config.json 里的 package_label（sasi大亮一 / sasi大亮二）；没有就返回空字符串。"""
    try:
        with open(os.path.join(base, "config.json"), "rb") as f:
            cfg = json.loads(f.read().decode("utf-8-sig"))
        return str(cfg.get("package_label") or "").strip() if isinstance(cfg, dict) else ""
    except (OSError, ValueError):
        return ""


def adapt_bat(rel, data, label):
    """新 .bat 换上去时，窗口标题（第 2 行 title）继续用本机的标签；别的字节原样不动（GBK、CRLF 保持）。"""
    if not label or not rel.lower().endswith(".bat"):
        return data
    try:
        title = b"title " + label.encode("cp936")
    except UnicodeError:
        return data
    lines = data.split(b"\r\n")
    for i, ln in enumerate(lines):
        if ln.lower().startswith(b"title "):
            lines[i] = title
            return b"\r\n".join(lines)
    return data


def clean_config_report(base):
    """升级之后（或者已经是最新版时）清一遍 config.json 里已关停的台子，只打印结果，出错也不影响升级。"""
    path = os.path.join(base, "config.json")
    if not os.path.exists(path):
        return
    try:
        gone = clean_closed_sites(path)
    except Exception as e:
        say(f"清理已关停台子没成功（{e}）。config.json 没有被改。脚本读配置时会自动跳过它们，不影响运行。")
        return
    if gone:
        say("已从 config.json 里删掉已关停的台子：" + "、".join(gone) + "（删之前已备份成 config.json.bak-关停台子-日期时间）。")
        say("别的台子、账号、设置都没动。")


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
    label = local_label(base)
    for rel in list(new_files):
        new_files[rel] = adapt_bat(rel, new_files[rel], label)
    changed, added = [], []
    for rel, data in sorted(new_files.items()):
        if rel == SELF_BAT:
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
        say("已经是最新版，不用升级。没有改动任何代码文件。")
        clean_config_report(base)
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
    say("config.json 里的网址、账号、密码，sites.txt、日志、状态文件都没动。")
    clean_config_report(base)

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
