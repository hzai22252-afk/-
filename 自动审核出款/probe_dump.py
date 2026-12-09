# -*- coding: utf-8 -*-
"""
probe_dump.py —— 只读探路：打开一个站的 提现订单 页，等你手动登录（最多 N 秒），
登录后把页面结构（表头、前几行、按钮、下拉框、分页、整页 HTML）存到 logs\\probe-<站>\\ 里，
用来对 config.json 的选择器。不点任何按钮，不填任何东西，不存密码。
用法：python probe_dump.py gd7-000000 [等登录秒数，默认 600]
"""
import json
import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import apex_review as ar   # 只借它的站名检查和网址

JS_SUMMARY = r"""
() => {
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const txt = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
  const out = {url: location.href, title: document.title};
  out.password_inputs = [...document.querySelectorAll("input[type='password']")].filter(vis).length;
  out.tables = [...document.querySelectorAll('table')].map((t, i) => {
    const ths = [...t.querySelectorAll('thead th, thead td')].map(txt);
    const rows = [...t.querySelectorAll('tbody tr')];
    return {index: i, visible: vis(t), cls: t.className, parent_cls: t.parentElement ? t.parentElement.className : '',
      headers: ths, n_rows: rows.length,
      first_rows: rows.slice(0, 3).map(r => ({cls: r.className, cells: [...r.querySelectorAll('td')].map(txt),
         html: r.outerHTML.slice(0, 3000)})),
      thead_html: t.querySelector('thead') ? t.querySelector('thead').outerHTML.slice(0, 3000) : ''};
  });
  out.buttons = [...document.querySelectorAll('button, .el-button, [role=button]')].filter(vis)
    .map(b => ({text: txt(b), cls: b.className, tag: b.tagName, disabled: b.disabled || b.classList.contains('is-disabled')})).slice(0, 80);
  out.selects = [...document.querySelectorAll('.el-select, select')].filter(vis)
    .map(s => ({cls: s.className, text: txt(s), value: (s.querySelector('input')||{}).value,
                placeholder: (s.querySelector('input')||{}).placeholder, html: s.outerHTML.slice(0, 800)})).slice(0, 40);
  out.form_items = [...document.querySelectorAll('.el-form-item')].filter(vis)
    .map(f => ({text: txt(f).slice(0, 60), cls: f.className})).slice(0, 40);
  out.pagination = [...document.querySelectorAll('.el-pagination, [class*=pagination], [class*=pager]')].filter(vis)
    .map(p => ({cls: p.className, text: txt(p), html: p.outerHTML.slice(0, 3000)})).slice(0, 5);
  out.dialogs_visible = [...document.querySelectorAll('.el-dialog__wrapper, .el-message-box__wrapper, .el-dialog')].filter(vis).map(txt);
  out.loading_masks = [...document.querySelectorAll('.el-loading-mask')].map(m => ({visible: vis(m), cls: m.className})).slice(0, 5);
  return out;
}
"""


def main() -> int:
    site = sys.argv[1] if len(sys.argv) > 1 else ""
    wait_s = int(sys.argv[2]) if len(sys.argv) > 2 else 600
    cfg = ar.load_config(os.path.join(HERE, "config.json"))
    if site not in cfg["sites"]:
        print("站不在 config 的 sites 里")
        return 1
    url = ar.site_url(cfg, site)
    out_dir = os.path.join(HERE, "logs", "probe-" + ar.site_short(site))
    os.makedirs(out_dir, exist_ok=True)
    status_path = os.path.join(out_dir, "status.txt")

    def status(msg: str) -> None:
        line = f"{datetime.now():%H:%M:%S} {msg}"
        print(line, flush=True)
        with open(status_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            os.path.join(HERE, cfg["user_data_dir"]), headless=False, no_viewport=True, args=["--start-maximized"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        status("浏览器已打开，正在打开 " + url)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            status(f"打开失败 {type(e).__name__}: {e}")
        deadline = time.time() + wait_s
        navigated_back = False
        found = False
        last = ""
        while time.time() < deadline:
            time.sleep(2)
            try:
                host_ok = ar.host_matches(page.url, cfg, site)
                s = page.evaluate(JS_SUMMARY) if host_ok else None
            except Exception as e:
                continue
            if s is None:
                cur = "域名不是目标站"
            else:
                has_uid = any(t["visible"] and any("UID" in h for h in t["headers"]) for t in s["tables"])
                if has_uid:
                    found = True
                    break
                if s["password_inputs"]:
                    cur = "在登录页，等你手动登录"
                elif "paymentWithdraw" not in page.url and not navigated_back:
                    status("已不在登录页，转到提现订单页")
                    navigated_back = True
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    except Exception:
                        pass
                    cur = "转到提现订单页"
                else:
                    cur = "等表格出现 url=%s 表头=%s" % (page.url, [t["headers"][:6] for t in s["tables"] if t["visible"]])
            if cur != last:
                status(cur)
                last = cur
        if not found:
            status(f"{wait_s} 秒内没看到提现订单表格（可能没登录）。浏览器保持打开。")
        else:
            time.sleep(4)   # 等列表稳定
            s = page.evaluate(JS_SUMMARY)
            with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
                json.dump(s, f, ensure_ascii=False, indent=1)
            with open(os.path.join(out_dir, "page.html"), "w", encoding="utf-8") as f:
                f.write(page.evaluate("document.documentElement.outerHTML"))
            status("已读到表格并保存到 " + out_dir)
        # 保持浏览器打开，直到 stop.txt 出现（或最多 60 分钟）；dump.txt 出现就再存一次页面结构
        stop = os.path.join(out_dir, "stop.txt")
        req = os.path.join(out_dir, "dump.txt")
        t_end = time.time() + 3600
        status("浏览器保持打开；新建 stop.txt 才会关闭")
        n = 0
        while time.time() < t_end and not os.path.exists(stop):
            if os.path.exists(req):
                os.remove(req)
                n += 1
                try:
                    sm = page.evaluate(JS_SUMMARY)
                    with open(os.path.join(out_dir, f"summary{n}.json"), "w", encoding="utf-8") as f:
                        json.dump(sm, f, ensure_ascii=False, indent=1)
                    with open(os.path.join(out_dir, f"page{n}.html"), "w", encoding="utf-8") as f:
                        f.write(page.evaluate("document.documentElement.outerHTML"))
                    status(f"已存 summary{n}.json / page{n}.html")
                except Exception as e:
                    status(f"存页面失败 {type(e).__name__}: {e}")
            time.sleep(2)
        status("退出")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ar.ConfigMissing as e:
        print(str(e))
        print("脚本已停止，没有做任何操作。")
        sys.exit(2)
