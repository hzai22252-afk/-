# -*- coding: utf-8 -*-
"""
校准「批量通过 / 批量拒绝」弹窗和「追加打码量倍数」输入框。
只在一个有待审核单的站上做。
绝不点 确认拒绝 / 确定 / 确认通过，只点 取消。
不点 同IP/同设备/同CPF 的数字，不点 没收/禁用/封号。
用法：python calib_dialogs.py [站名，可省略，省略就按 config 顺序找有待审单的站]
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import apex_review as ar

OUT_DIR = os.path.join(HERE, "logs", "calib-dialogs")
FORBIDDEN_TITLES = ("批量没收", "批量禁用", "封号", "禁用", "没收")
NEVER_CLICK = ("确定", "确认拒绝", "确认通过", "确认")

JS_DIALOGS = r"""
() => {
  const vis = e => {
    const r = e.getBoundingClientRect();
    const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && e.getClientRects().length > 0;
  };
  const txt = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
  const roots = [...document.querySelectorAll(
    ".el-dialog__wrapper, .el-message-box__wrapper, .el-overlay, .el-dialog, .el-message-box"
  )].filter(vis);
  return roots.map(root => ({
    tag: root.tagName,
    cls: root.className,
    id: root.id || '',
    title: [...root.querySelectorAll('.el-dialog__title, .el-message-box__title, .el-message-box__header')].map(txt),
    body: [...root.querySelectorAll('.el-dialog__body, .el-message-box__message, .el-message-box__content')].map(txt),
    all_text: txt(root).slice(0, 500),
    buttons: [...root.querySelectorAll('button, .el-button')].filter(vis).map(b => ({
      text: txt(b), cls: b.className, tag: b.tagName, disabled: !!(b.disabled || b.classList.contains('is-disabled'))
    })),
    inputs: [...root.querySelectorAll('input, textarea')].map(i => {
      const item = i.closest('.el-form-item');
      return {
        type: i.type, value: i.value, cls: i.className, id: i.id || '',
        placeholder: i.placeholder || '',
        label: item ? txt(item.querySelector('.el-form-item__label') || item).slice(0, 80) : '',
        item_cls: item ? item.className : ''
      };
    }),
    form_items: [...root.querySelectorAll('.el-form-item')].map(f => ({
      label: txt(f.querySelector('.el-form-item__label') || ''),
      text: txt(f).slice(0, 120),
      cls: f.className,
      input_cls: (f.querySelector('input, textarea') || {}).className || '',
      html: f.outerHTML.slice(0, 2500)
    })),
    html: root.outerHTML.slice(0, 18000)
  }));
}
"""


def status(msg: str) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    line = f"{datetime.now():%H:%M:%S} {msg}"
    print(line, flush=True)
    with open(os.path.join(OUT_DIR, "status.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def dump_json(name: str, data) -> None:
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    status("已保存 " + path)


def result_path() -> str:
    return os.path.join(OUT_DIR, "result.json")


def wait_stop_or_exit(seconds: int = 120) -> None:
    stop = os.path.join(HERE, "stop.txt")
    t_end = time.time() + seconds
    status(f"浏览器再开一会儿；新建 {stop} 或等 {seconds} 秒后关闭")
    while time.time() < t_end and not os.path.exists(stop):
        time.sleep(1)
    status("退出")


def cancel_dialog(page, rv) -> bool:
    """只点可见弹窗里文字正好是「取消」的按钮。"""
    cancel = rv.txt["cancel_button"]
    loc = page.locator(rv.vis(rv.sel["dialog_root"])).get_by_role("button", name=cancel, exact=True)
    if loc.count() < 1:
        # 兜底：任意可见弹窗里的 取消
        loc = page.get_by_role("button", name=cancel, exact=True)
    if loc.count() < 1:
        status("找不到「取消」按钮")
        return False
    loc.first.click()
    try:
        page.locator(rv.vis(rv.sel["dialog_root"])).first.wait_for(state="hidden", timeout=8000)
    except Exception:
        status("点了取消，但弹窗可能还在")
        return False
    return True


def abort_unexpected(page, rv, titles, where: str) -> None:
    shown = " / ".join(titles) if titles else "（无标题）"
    status(f"出现意外弹窗「{shown}」（在{where}），立刻点取消，不点确定。")
    cancel_dialog(page, rv)


def titles_of(dumps) -> list:
    out = []
    for d in dumps:
        out.extend(d.get("title") or [])
        if not d.get("title") and d.get("all_text"):
            out.append(d["all_text"][:40])
    return out


def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    open(os.path.join(OUT_DIR, "status.txt"), "w", encoding="utf-8").close()
    cfg = ar.load_config(os.path.join(HERE, "config.json"))
    prefer = sys.argv[1] if len(sys.argv) > 1 else ""
    sites = list(cfg["sites"])
    if prefer:
        if prefer not in sites:
            status("站不在 config 的 sites 里: " + prefer)
            return 1
        sites = [prefer] + [s for s in sites if s != prefer]

    result = {
        "ok": False,
        "submitted": False,
        "site": None,
        "row": None,
        "approve": None,
        "reject": None,
        "multiplier": None,
        "notes": [],
    }

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        udd = os.path.join(HERE, cfg["user_data_dir"])
        status("缩放：" + ar.set_profile_browser_zoom(
            udd, float(cfg.get("browser_zoom_percent", 100) or 100),
            [ar.site_host(cfg, x) for x in cfg["sites"]]))
        ctx = p.chromium.launch_persistent_context(
            udd, headless=False, no_viewport=True, args=["--start-maximized"])
        rv = ar.Reviewer(cfg, ctx, dry_run=True)

        page = None
        rows = []
        site = None
        try:
            for cand in sites:
                status("打开 " + cand)
                try:
                    page, rows, _ = rv.read_site(cand)
                except (ar.SiteSkip, ar.FatalStop) as e:
                    status(f"{cand} 跳过：{e}")
                    result["notes"].append(f"{cand}: {e}")
                    continue
                if rows:
                    site = cand
                    status(f"{ar.site_short(cand)} 有 {len(rows)} 笔待审核，用这个站校准")
                    break
                status(f"{ar.site_short(cand)} 待审核 0 单，换下一个站")
            if not site or not rows:
                result["notes"].append("7 个站都没有待审核单，没法打开弹窗")
                status(result["notes"][-1])
                dump_json("result.json", result)
                wait_stop_or_exit(300)
                return 2

            row = rows[0]
            key = row.key
            result["site"] = site
            result["row"] = {
                "uid": row.uid, "order_no": row.order_no, "amount": str(row.amount),
                "user_type": row.user_type, "key": key,
            }
            status(f"勾选这一单：UID {ar.fmt_uid(row.uid)} 订单 {row.order_no} 提现 {row.amount}（按订单号+UID+金额找行，不按行号）")
            rv.uncheck_all(page)
            if not rv.check_row(page, key):
                result["notes"].append("勾选失败，找不到这一行的勾选框")
                status(result["notes"][-1])
                dump_json("result.json", result)
                wait_stop_or_exit(120)
                return 2
            got = rv.checked_keys(page)
            if got != [key]:
                rv.uncheck_all(page)
                result["notes"].append(f"勾上的单对不上：{got}")
                status(result["notes"][-1])
                dump_json("result.json", result)
                wait_stop_or_exit(120)
                return 2

            # ---- 批量通过 ----
            status("打开 批量通过（随后只点取消）")
            rv.click_button(page, "btn_batch_approve", "批量通过")
            try:
                page.locator(rv.vis(rv.sel["dialog_root"])).first.wait_for(state="visible", timeout=8000)
            except Exception:
                # 选择器可能不对，再试一次更宽的
                status("默认弹窗选择器没等到，换更宽的选择器再看")
                rv.sel = dict(rv.sel)
                rv.sel["dialog_root"] = ".el-dialog__wrapper, .el-message-box__wrapper, .el-overlay, .el-dialog, .el-message-box"
                try:
                    page.locator(rv.vis(rv.sel["dialog_root"])).first.wait_for(state="visible", timeout=5000)
                except Exception:
                    result["notes"].append("点了批量通过但没看到弹窗")
                    status(result["notes"][-1])
                    try:
                        page.screenshot(path=os.path.join(OUT_DIR, "after-approve-click.png"))
                    except Exception:
                        pass
                    rv.uncheck_all(page)
                    dump_json("result.json", result)
                    wait_stop_or_exit(180)
                    return 2

            dumps = page.evaluate(JS_DIALOGS)
            dump_json("dialog-approve.json", dumps)
            try:
                page.screenshot(path=os.path.join(OUT_DIR, "dialog-approve.png"))
            except Exception:
                pass
            ts = titles_of(dumps)
            result["approve"] = {
                "titles": ts,
                "all_text": [d.get("all_text") for d in dumps],
                "buttons": [d.get("buttons") for d in dumps],
                "classes": [d.get("cls") for d in dumps],
            }
            if any(any(w in t for w in FORBIDDEN_TITLES) for t in ts):
                abort_unexpected(page, rv, ts, "批量通过")
                rv.uncheck_all(page)
                result["notes"].append("打开批量通过时出现了禁止的弹窗，已取消")
                dump_json("result.json", result)
                wait_stop_or_exit(180)
                return 3
            if not any("批量通过" in t for t in ts):
                abort_unexpected(page, rv, ts, "批量通过")
                rv.uncheck_all(page)
                result["notes"].append(f"弹窗标题不是批量通过：{ts}，已取消")
                dump_json("result.json", result)
                wait_stop_or_exit(180)
                return 3

            if not cancel_dialog(page, rv):
                result["notes"].append("批量通过弹窗点取消失败，没有点确定")
                dump_json("result.json", result)
                wait_stop_or_exit(180)
                return 3
            status("批量通过弹窗已取消")

            # 勾选可能被取消，再按同一把钥匙勾一次
            if rv.checked_keys(page) != [key]:
                status("取消后勾选没了，按同一订单再勾一次")
                rv.uncheck_all(page)
                if not rv.check_row(page, key) or rv.checked_keys(page) != [key]:
                    result["notes"].append("重新勾选失败")
                    dump_json("result.json", result)
                    wait_stop_or_exit(120)
                    return 2

            # ---- 批量拒绝 ----
            status("打开 批量拒绝（改倍数后只点取消，不点确认拒绝）")
            rv.click_button(page, "btn_batch_reject", "批量拒绝")
            try:
                page.locator(rv.vis(rv.sel["dialog_root"])).first.wait_for(state="visible", timeout=8000)
            except Exception:
                result["notes"].append("点了批量拒绝但没看到弹窗")
                status(result["notes"][-1])
                rv.uncheck_all(page)
                dump_json("result.json", result)
                wait_stop_or_exit(180)
                return 2

            dumps = page.evaluate(JS_DIALOGS)
            dump_json("dialog-reject-before.json", dumps)
            try:
                page.screenshot(path=os.path.join(OUT_DIR, "dialog-reject-before.png"))
            except Exception:
                pass
            ts = titles_of(dumps)
            result["reject"] = {
                "titles": ts,
                "all_text": [d.get("all_text") for d in dumps],
                "buttons": [d.get("buttons") for d in dumps],
                "classes": [d.get("cls") for d in dumps],
                "inputs_before": [d.get("inputs") for d in dumps],
                "form_items": [d.get("form_items") for d in dumps],
            }
            if any(any(w in t for w in FORBIDDEN_TITLES) for t in ts):
                abort_unexpected(page, rv, ts, "批量拒绝")
                rv.uncheck_all(page)
                result["notes"].append("打开批量拒绝时出现了禁止的弹窗，已取消")
                dump_json("result.json", result)
                wait_stop_or_exit(180)
                return 3
            if not any("批量拒绝" in t for t in ts):
                abort_unexpected(page, rv, ts, "批量拒绝")
                rv.uncheck_all(page)
                result["notes"].append(f"弹窗标题不是批量拒绝：{ts}，已取消")
                dump_json("result.json", result)
                wait_stop_or_exit(180)
                return 3

            # 填倍数：全选、清空、输入 2，再读值。不点确认。
            dlg = page.locator(rv.vis(rv.sel["dialog_root"])).first
            label = rv.txt["multiplier_label"]
            inp = rv._form_input(dlg, label)
            before = None
            after = None
            method = None
            if inp is None:
                # 再试：弹窗里带这个 label 的 input
                cand = dlg.locator(".el-form-item", has_text=label).locator("input")
                if cand.count():
                    inp = cand.first
                    method = "form-item-fallback"
            else:
                method = "config-form_item"
            if inp is None:
                result["multiplier"] = {"ok": False, "error": "找不到倍数输入框"}
                status("找不到倍数输入框，点取消，不提交")
            else:
                try:
                    before = inp.input_value()
                except Exception as e:
                    before = f"(读不到: {e})"
                status(f"倍数框现在是 {before!r}，全选清空后输入 2")
                try:
                    inp.click()
                    inp.press("Control+A")
                    inp.fill("")
                    inp.fill("2")
                    inp.press("Tab")
                    time.sleep(0.3)
                    after = inp.input_value()
                except Exception as e:
                    after = f"(输入失败: {e})"
                    status("输入倍数失败：" + str(e))
                accept = after.strip() if isinstance(after, str) else ""
                result["multiplier"] = {
                    "ok": accept in ("2.00", "2", "2.0"),
                    "before": before,
                    "after": after,
                    "method": method,
                    "accepted_as": accept,
                }
                status(f"输入 2 之后倍数框显示 {after!r}")
                try:
                    page.screenshot(path=os.path.join(OUT_DIR, "dialog-reject-after-2.png"))
                except Exception:
                    pass
                dumps2 = page.evaluate(JS_DIALOGS)
                dump_json("dialog-reject-after.json", dumps2)
                result["reject"]["inputs_after"] = [d.get("inputs") for d in dumps2]

            if not cancel_dialog(page, rv):
                result["notes"].append("批量拒绝弹窗点取消失败，没有点确认拒绝")
                dump_json("result.json", result)
                wait_stop_or_exit(180)
                return 3
            status("批量拒绝弹窗已取消，没有提交")

            rv.uncheck_all(page)
            leftover = rv.checked_keys(page)
            if leftover:
                result["notes"].append(f"取消勾选后还勾着：{leftover}")
            else:
                status("已经取消勾选")
            result["submitted"] = False
            result["ok"] = bool(result.get("approve") and result.get("reject") and
                                (result.get("multiplier") or {}).get("ok"))
            dump_json("result.json", result)
            status("校准完成，没有提交任何订单")
            wait_stop_or_exit(90)
            return 0 if result["ok"] else 2
        except Exception as e:
            status(f"出错 {type(e).__name__}: {e}")
            result["notes"].append(f"{type(e).__name__}: {e}")
            try:
                if page:
                    cancel_dialog(page, rv)
                    rv.uncheck_all(page)
            except Exception:
                pass
            dump_json("result.json", result)
            wait_stop_or_exit(180)
            return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ar.ConfigMissing as e:
        print(str(e))
        print("脚本已停止，没有做任何操作。")
        sys.exit(2)
