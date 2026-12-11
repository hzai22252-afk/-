# -*- coding: utf-8 -*-
"""
apex_ban.py —— APEX 同号禁用（apex-2 手册）的单独脚本：Python + Playwright，自己的浏览器配置，
可以和审核脚本（C:\\apex-script）同时开着，互不影响。

脚本一（老审核标准，2026-12-08 定稿），每站按顺序：
  ① 驳回：提现列表里 本人账号=禁用、状态=待审核 的单，一单一单 批量拒绝（倍数 2.00、备注空）。
  ② 直接禁（新增）：新用户 + 今日充值次数正好 2 + 今日充值额和总充值额都在 {30,40,50,70,80,110,120,130,150,170,200,250,510}
     + 总提现 >= 总充值×1.5 -> 在主列表勾上、批量禁用（BanBot.direct_candidates / direct_ban_main，规则在 ban_rules.new_user_ban_reason）。
  ②b 渠道黑名单（2026-12-09 新增）：待审核单的 站点+渠道号 命中 config.json 的 kill_channel_rule.channels
     -> 不看金额/类型/充提比，立即批量禁用，随后走 ① 的驳回流程（倍数固定 2.00）。规则在 ban_rules.site_channel_ban_candidates。
     20261212b：名单在 ban_rules.DEFAULT_KILL_CHANNELS（和 config 取并集），扩到 8 站 18 渠道：og7 23858/15795/21302/25058/21281、n7 11722/8692、
     m7 7850/4075/11509、r9 14993、87b 176/9、u9 6256/688/2038、td7 2377、9n 26331。
  网红最高优先级（2026-12-12）：用户类型 或 备注（可选列）含「网红」-> 一律不动（不禁用、不驳回），留给人工；
     渠道黑名单、新用户充提比、总代0渠道0、本人已禁用驳回、同号组禁用 全部让开（ban_rules.is_influencer）。
  ③ 同号组禁用：同IP/同设备/同CPF 任何一项 >= 3，点开那个数字看关联账号列表，
     充值金额全部一致或 最高-最低 < 50 -> 把组里启用的账号禁用（正好 50 不禁；有空值/暂无数据只记录；
     充值 = 0 的账号当不存在：不计人数、不算差值、不禁，剔除后不足 3 个整组不禁）。
  ④ 收尾：重新查询，驳回新禁用账号的待审核单，再重扫一遍。
  永远不点：通过、没收、封号、解封、重置、启用。其他弹窗一律取消。

安全开关（config.json）：
  live_reject=false  -> 只列出该驳回的单，不点 批量拒绝。
  live_ban=false 或 ban_calibrated=false -> 不点 禁用。
  related_read_calibrated=false -> 关联列表还没对过：每次运行最多点开 1 个，记下页面结构到 logs\\，然后关掉。
  --once（只看一圈）永远是只看：不管 config 怎么写，都不驳回、不禁用。
  不保存、不填写任何账号密码；出现登录页就等你自己登录。不打开 tadagana / saas-mx。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

import ban_rules as BR
from ban_rules import Account, GroupDecision, Order

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# 写死的安全名单
# ---------------------------------------------------------------------------
FORBIDDEN_HOST_PARTS = ("tadagana", "saas-mx")
NEVER_CLICK_WORDS = ("没收", "封号", "解封", "通过", "重置", "启用")   # 按钮文字含这些字一律不点
BAN_DIALOG_FORBIDDEN_WORDS = ("没收", "封号", "解封", "重置", "通过", "启用")
SITE_RE = re.compile(r"^[a-z0-9]+-[a-z0-9]+$")
STOP_FILE = os.path.join(HERE, "stop.txt")


class FatalStop(Exception):
    """整个脚本停下（响铃，不点确定）。"""


class SiteSkip(Exception):
    """这个站这一圈跳过。"""


class ConfirmPopupStuck(SiteSkip):
    """点了确认（确认拒绝 / 确认禁用）后 30 秒弹框还没关：本站本圈不再提交，跳过这个站，下一圈再审（整个脚本不停）。
    20261211：原来这里是整个脚本停下等人工。"""


CONFIRM_CLOSE_WAIT_MS = 30000     # 点确认后最多等弹框关闭 30 秒（原来驳回 10 秒、禁用 8 秒；后台慢时不够）


class HeaderError(SiteSkip):
    pass


# ---------------------------------------------------------------------------
# 纯函数（tests 里测）
# ---------------------------------------------------------------------------
def norm_header(h: Any) -> str:
    return re.sub(r"\s+", "", str(h or ""))


UID_ABBR_RE = re.compile(r"\d\s*(?:\.{2,}|…+|⋯)\s*\d")


def uid_is_abbreviated(text: Any) -> bool:
    """页面上显示成 1268...55224 / 2882…09288 这种缩写。"""
    return bool(UID_ABBR_RE.search(str(text or "")))


def parse_uid(text: Any) -> str:
    s = re.sub(r"\s+", "", str(text or ""))
    if uid_is_abbreviated(s):
        return s                      # 缩写：原样保留，别只取前半截
    m = re.search(r"\d{6,}", s)
    return m.group(0) if m else s


def uid_matches_shown(full: Any, shown: Any) -> bool:
    """完整 UID 和页面显示的（可能缩写的）对得上：全是数字、前缀后缀一样、比缩写长。"""
    f = str(full or "").strip()
    sh = re.sub(r"\s+", "", str(shown or ""))
    if not re.fullmatch(r"\d{6,}", f):
        return False
    m = re.match(r"^(\d+)(?:\.{2,}|…+|⋯)(\d+)$", sh)
    if not m:
        return f == sh
    return len(f) > len(m.group(1)) + len(m.group(2)) and f.startswith(m.group(1)) and f.endswith(m.group(2))


def pick_full_uid(shown: Any, info: Optional[Dict[str, Any]]) -> str:
    """显示的 UID + 页面里找到的候选 -> 用完整的；找不到完整的就还是显示的那个。"""
    base = parse_uid(shown)
    if info and info.get("full") and uid_is_abbreviated(base) and uid_matches_shown(info.get("full"), base):
        return str(info["full"]).strip()
    return base


def collect_api_uids(body: Any) -> List[str]:
    """接口返回 JSON -> 里面的完整 user_id/uid 列表（data.list 里每项）。"""
    out: List[str] = []
    try:
        lst = (body or {}).get("data", {}).get("list") or []
    except AttributeError:
        return out
    for it in lst:
        if isinstance(it, dict):
            v = str(it.get("user_id") or it.get("uid") or it.get("userId") or it.get("id") or "").strip()
            if re.fullmatch(r"\d{6,}", v):
                out.append(v)
    return out


def resolve_uid_from_pool(shown: Any, pool: Iterable[str]) -> str:
    """缩写的 UID + 接口抓到的完整 UID 们 -> 前后缀都对得上、且只有一个候选才替换；否则原样。"""
    base = parse_uid(shown)
    if not uid_is_abbreviated(base):
        return base
    hits = {u for u in pool if uid_matches_shown(u, base)}
    return next(iter(hits)) if len(hits) == 1 else base


def row_uid(r: Dict[str, Any], uid_col: int) -> str:
    """原始行（含 uid_info）-> UID（能拿到完整的就用完整的）。"""
    cells = r["cells"]
    return pick_full_uid(cells[uid_col] if uid_col < len(cells) else "", r.get("uid_info"))


def data_row_infos(headers: Sequence[str], rows: Sequence[Dict[str, Any]]) -> List[Optional[Dict[str, Any]]]:
    """和 _data_rows 一样的过滤，取出每行的 uid_info（JS 里读的完整 UID 候选）。"""
    return [r.get("uid_info") for r in rows if len(r["cells"]) >= len(headers) - 2]


def site_short(site: str) -> str:
    return site.split("-")[0]


def validate_site(site: str) -> None:
    low = site.lower()
    if not SITE_RE.match(low) or any(p in low for p in FORBIDDEN_HOST_PARTS):
        raise ValueError(f"站名不允许: {site!r}")


class ConfigMissing(Exception):
    """config.json 少了必须的项（例如 base_domain）。"""


def require_base_domain(cfg: Dict[str, Any]) -> str:
    """后台域名只从 config.json 的 base_domain 读。没有就停下，不猜。"""
    bd = str(cfg.get("base_domain") or "").strip()
    if not bd:
        raise ConfigMissing("config.json 里没有写 base_domain（后台域名）。请在 config.json 里加上这一项后再运行，例如：\"base_domain\": \"你的后台域名\"")
    return bd


def parse_site_line(line: str, base_domain: str = "") -> Optional[str]:
    """一行 -> 站名。空行/# 注释 -> None。可以是站名、域名或整个网址。格式不对 -> ValueError。"""
    s = line.strip().lstrip("\ufeff").strip()
    if not s or s.startswith("#"):
        return None
    s = re.split(r"\s+#", s, maxsplit=1)[0].strip()      # 行尾注释（网址里的 /?#/ 不受影响）
    s = s.split()[0]                                       # 「x.域名 (http://...)」只取第一段
    s = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", s)
    s = re.split(r"[/?#]", s, maxsplit=1)[0].lower().strip(".")
    s = s.split(":")[0]
    bd = base_domain.lower()
    if s.endswith("." + bd):
        s = s[: -(len(bd) + 1)]
    validate_site(s)
    return s


# 已关闭的平台（2026-12-10：boss7 已关闭）。只写站名（站名第一个 - 前面那段），不写网址、不写登录信息。
# 读站点列表时自动跳过这些站，所以 sites.txt / config.json 里就算还留着它，也不会去跑。不分大小写。
CLOSED_SITES = {"boss7"}
_CLOSED_SITE_LOGGED: Set[str] = set()


def closed_site_code(site: str) -> str:
    """站名/域名/网址 -> 站名（主机名第一段里第一个 - 前面那段），小写。例如 boss7-xxxx -> boss7。"""
    s = str(site).strip().lower()
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)
    s = re.split(r"[/?#]", s, maxsplit=1)[0]
    s = s.split(":")[0].strip(".")
    return s.split(".")[0].split("-")[0]


def drop_closed_sites(sites: Sequence[str]) -> List[str]:
    """去掉 CLOSED_SITES 里的站；每个被跳过的站名只提示一次。"""
    kept: List[str] = []
    for s in sites:
        code = closed_site_code(s)
        if code in CLOSED_SITES:
            if code not in _CLOSED_SITE_LOGGED:
                _CLOSED_SITE_LOGGED.add(code)
                print(f"{code} 平台已关闭，跳过", flush=True)
            continue
        kept.append(s)
    return kept


def parse_sites_text(text: str, base_domain: str = "") -> Tuple[List[str], List[str]]:
    """sites.txt 全文 -> (站名列表(去重、保持顺序), 看不懂的行)。"""
    sites: List[str] = []
    bad: List[str] = []
    for n, line in enumerate(text.splitlines(), 1):
        try:
            s = parse_site_line(line, base_domain)
        except ValueError:
            bad.append(f"第{n}行「{line.strip()}」")
            continue
        if s and s not in sites:
            sites.append(s)
    return drop_closed_sites(sites), bad


def site_host(cfg: Dict[str, Any], site: str) -> str:
    validate_site(site)
    return f"{site}.{require_base_domain(cfg)}"


def site_url(cfg: Dict[str, Any], site: str) -> str:
    return f"https://{site_host(cfg, site)}{cfg['path']}"


def host_matches(url: str, cfg: Dict[str, Any], site: str) -> bool:
    return (urlparse(url).hostname or "").lower() == site_host(cfg, site).lower()


MAIN_REQUIRED = ("uid", "status", "acct_status", "amount", "ip", "device", "cpf")
MAIN_OPTIONAL = ("order_no", "user_type", "deposit_today", "deposit_count", "total_deposit", "total_withdraw",
                 "agent", "channel", "remark")
# 可选列的默认表头（config.json 的 columns 里没写时用；找不到也不影响运行）
DEFAULT_OPTIONAL_ALIASES: Dict[str, List[str]] = {"remark": ["备注"], "user_type": ["用户类型"]}
RELATED_OPTIONAL = ("user_type", "remark")
# 「总代 0 / 渠道 0」规则要用的列
ZERO_RULE_COLUMNS = ("total_deposit", "agent", "channel")
KILL_CHANNEL_COLUMNS = ("channel",)
# 规则② 要用的列；表里缺哪个，这个站的规则② 就不跑（记一笔异常），不影响别的规则
RULE2_COLUMNS = ("user_type", "deposit_today", "deposit_count", "total_deposit", "total_withdraw")
RELATED_REQUIRED = ("uid", "deposit", "acct_status")


def build_column_map(headers: Sequence[str], columns_cfg: Dict[str, Any],
                     required: Sequence[str], optional: Sequence[str] = ()) -> Dict[str, int]:
    """表头文字（去空白、完全匹配）-> 列下标。别名按顺序找第一个有的。找不到/重名 -> HeaderError。"""
    hs = [norm_header(h) for h in headers]
    out: Dict[str, int] = {}
    problems: List[str] = []
    for logical in tuple(required) + tuple(optional):
        aliases = [a for a in (columns_cfg.get(logical) or []) if isinstance(a, str)]
        if not aliases and logical in DEFAULT_OPTIONAL_ALIASES and logical not in required:
            aliases = list(DEFAULT_OPTIONAL_ALIASES[logical])
        found: Optional[int] = None
        dup = False
        for a in aliases:
            idxs = [i for i, h in enumerate(hs) if h == norm_header(a)]
            if len(idxs) > 1 and logical in ("remark",) and logical not in required:
                break                    # 备注列重名：当作没找到，不让整个站因此跳过
            if len(idxs) > 1:
                problems.append(f"表头「{a}」出现了 {len(idxs)} 次")
                dup = True
                break
            if len(idxs) == 1:
                found = idxs[0]
                break
        if found is not None:
            out[logical] = found
        elif logical in required and not dup:
            problems.append(f"找不到列 {logical}（试过：{'、'.join(aliases) or '没配置'}）")
    if problems:
        raise HeaderError("；".join(problems) + f"。当前表头：{'|'.join(headers)}")
    return out


def _data_rows(headers: Sequence[str], raw_rows: Sequence[Sequence[str]]) -> List[Tuple[int, Sequence[str]]]:
    """(原始下标, 格子)。格子太少的是展开行/合计行，不算数据行。"""
    return [(i, cells) for i, cells in enumerate(raw_rows) if len(cells) >= len(headers) - 2]


def parse_orders(headers: Sequence[str], raw_rows: Sequence[Sequence[str]], columns_cfg: Dict[str, Any],
                 uid_infos: Optional[Sequence[Optional[Dict[str, Any]]]] = None) -> List[Order]:
    cmap = build_column_map(headers, columns_cfg, MAIN_REQUIRED, MAIN_OPTIONAL)

    def cell(cells: Sequence[str], name: str) -> str:
        i = cmap.get(name)
        return cells[i].strip() if i is not None and i < len(cells) else ""

    out = []
    for n, (_, cells) in enumerate(_data_rows(headers, raw_rows)):
        info = uid_infos[n] if uid_infos is not None and n < len(uid_infos) else None
        out.append(Order(
            uid=pick_full_uid(cell(cells, "uid"), info),
            order_no=re.sub(r"\s+", "", cell(cells, "order_no")),
            status=cell(cells, "status"),
            acct_status=cell(cells, "acct_status"),
            user_type=cell(cells, "user_type"),
            amount=BR.parse_number(cell(cells, "amount")),
            ip=BR.parse_number(cell(cells, "ip")),
            device=BR.parse_number(cell(cells, "device")),
            cpf=BR.parse_number(cell(cells, "cpf")),
            deposit_today=BR.parse_number(cell(cells, "deposit_today")),
            deposit_count=BR.parse_number(cell(cells, "deposit_count")),
            total_deposit=BR.parse_number(cell(cells, "total_deposit")),
            total_withdraw=BR.parse_number(cell(cells, "total_withdraw")),
            agent=cell(cells, "agent"),
            channel=cell(cells, "channel"),
            remark=cell(cells, "remark"),
        ))
    return out


def missing_columns(headers: Sequence[str], columns_cfg: Dict[str, Any], logicals: Sequence[str]) -> List[str]:
    """哪几个逻辑列在表头里找不到（表头去空白完全匹配）。"""
    hs = {norm_header(h) for h in headers}
    return [lg for lg in logicals
            if not any(norm_header(a) in hs for a in (columns_cfg.get(lg) or []) if isinstance(a, str))]


def parse_related(headers: Sequence[str], raw_rows: Sequence[Sequence[str]], rel_cfg: Dict[str, Any],
                  uid_infos: Optional[Sequence[Optional[Dict[str, Any]]]] = None) -> List[Account]:
    cmap = build_column_map(headers, rel_cfg, RELATED_REQUIRED, RELATED_OPTIONAL)

    def cell(cells: Sequence[str], name: str) -> str:
        i = cmap.get(name)
        return cells[i].strip() if i is not None and i < len(cells) else ""

    out = []
    for n, (_, c) in enumerate(_data_rows(headers, raw_rows)):
        info = uid_infos[n] if uid_infos is not None and n < len(uid_infos) else None
        out.append(Account(uid=pick_full_uid(cell(c, "uid"), info), deposit_raw=cell(c, "deposit"),
                           status_raw=cell(c, "acct_status"), user_type=cell(c, "user_type"),
                           remark=cell(c, "remark")))
    return out


def make_tz(name: str):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        if name == "Asia/Yerevan":
            return timezone(timedelta(hours=4))
        raise


def load_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_json(path: str, data: Dict[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def next_round_number(state: Dict[str, Any], today: str) -> int:
    return int(state.get("round", 0)) + 1 if state.get("date") == today else 1


def load_config(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    for k in ("row_checkbox", "related_row_checkbox"):
        if "checkbox" not in cfg["selectors"][k].lower():
            raise ValueError(f"selectors.{k} 必须是勾选框（要含 checkbox 字样）")
    return cfg


def today_by_cfg(cfg: Dict[str, Any]) -> str:
    """时间筛选要设的「今天」。date_source=local（默认）：用这台电脑的本地日期（电脑时区要和平台页面显示的一致）；
    date_source=utc_offset：老办法，UTC + platform_utc_offset_hours。"""
    src = str(cfg.get("date_source", "local")).strip().lower()
    if src == "utc_offset":
        return (datetime.now(timezone.utc) + timedelta(hours=float(cfg.get("platform_utc_offset_hours", 0)))).strftime("%Y-%m-%d")
    return datetime.now().strftime("%Y-%m-%d")


def load_sites(cfg: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    path = cfg.get("sites_file") or "sites.txt"
    if not os.path.isabs(path):
        path = os.path.join(HERE, path)
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        return [], [f"读不了 {path}：{e}"]
    return parse_sites_text(text, require_base_domain(cfg))


def stop_requested() -> bool:
    return os.path.exists(STOP_FILE)


# ---------------------------------------------------------------------------
# 汇报
# ---------------------------------------------------------------------------
@dataclass
class GroupRecord:
    site: str
    trigger_uid: str
    col: str
    count: int
    decision: Optional[GroupDecision] = None
    banned: int = 0                 # 真禁成功的个数（禁后核对过）
    note: str = ""                  # 异常/说明
    probe: bool = False             # 校准时点开的（只记结构）
    zero_skipped: List[str] = field(default_factory=list)   # 要禁的里因「充值 = 0」剔除、没禁的 UID
    zero_checked: bool = False      # 禁用流程里按最新读到的充值核对过 0 充值剔除
    influencer_skipped: List[str] = field(default_factory=list)   # 要禁的里因「网红」剔除、没禁的 UID
    ban_targets: List[str] = field(default_factory=list)    # 剔除 0 充值后真正去勾选/禁用的 UID

    @property
    def would_ban(self) -> int:
        if not (self.decision and self.decision.action == BR.BAN):
            return 0
        return len(self.ban_targets) if self.zero_checked or self.zero_skipped else len(self.decision.to_ban)


@dataclass
class SiteBan:
    site: str
    skipped: Optional[str] = None
    rejected: List[Tuple[str, str]] = field(default_factory=list)          # 真驳回成功 (UID, 单号)
    planned_rejects: List[Tuple[str, str]] = field(default_factory=list)   # 只看模式：该驳回
    influencer_skipped: List[str] = field(default_factory=list)   # 网红（用户类型或备注含「网红」）一律不动的 UID
    groups: List[GroupRecord] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    seen_skipped: int = 0           # 之前看过、没变的组
    unopened: int = 0               # 关联列表还没校准，这圈没打开的组
    direct_planned: List[BR.DirectBan] = field(default_factory=list)       # ②：该直接禁的（没点或没成功）
    direct_banned: List[BR.DirectBan] = field(default_factory=list)        # ②：真禁成功（禁后核对过）

    @property
    def banned(self) -> int:
        return sum(g.banned for g in self.groups) + len(self.direct_banned)


def report_abbreviated_uids(r: "SiteBan") -> Set[str]:
    """这一站播报里会出现的 UID 中，还是缩写的那些。"""
    uids: List[str] = [u for u, _ in r.rejected] + [u for u, _ in r.planned_rejects]
    uids += [d.order.uid for d in r.direct_planned] + [d.order.uid for d in r.direct_banned]
    for g in r.groups:
        uids.append(g.trigger_uid)
        if g.decision is not None:
            uids += list(g.decision.to_ban)
    return {u for u in uids if u and uid_is_abbreviated(u)}


def _amounts_text(d: GroupDecision) -> str:
    return "、".join(BR.fmt_dec(a) for a in d.amounts)


def _zero_text(d: "BR.GroupDecision") -> str:
    return f"因 0 充值剔除 {len(d.zero_excluded)} 个（UID {'、'.join(d.zero_excluded)}）"


def format_report(round_no: int, start: datetime, end: datetime, results: Sequence[SiteBan],
                  live_reject: bool, live_ban: bool, next_started: bool, extra: Sequence[str] = ()) -> str:
    L = [f"第{round_no}圈：{start:%H:%M}–{end:%H:%M}（亚美尼亚时间）"]
    if not live_reject or not live_ban:
        off = [x for x, on in (("驳回", live_reject), ("禁用", live_ban)) if not on]
        L.append(f"【只看模式：{'、'.join(off)}没有真点，下面「该…」的是按规则该做的】")
    tb = tr = 0
    for r in results:
        name = site_short(r.site)
        if r.skipped:
            L.append(f"- {name}：这圈跳过（{r.skipped}）")
            continue
        tb += r.banned
        tr += len(r.rejected)
        line = f"- {name}：禁了 {r.banned} 个号，驳回 {len(r.rejected)} 单"
        plan_bits = []
        if not live_ban:
            wb = sum(g.would_ban for g in r.groups) + len(r.direct_planned)
            if wb:
                plan_bits.append(f"该禁 {wb} 个号")
        if not live_reject and r.planned_rejects:
            plan_bits.append(f"该驳回 {len(r.planned_rejects)} 单")
        if plan_bits:
            line += f"（只看：{'，'.join(plan_bits)}）"
        L.append(line)
    L.append(f"合计：禁了 {tb} 个号，驳回 {tr} 单。")

    ban_lines, d30, empty, odd, zero_lines = [], [], [], [], []
    d30_val = "50"
    for r in results:
        name = site_short(r.site)
        for g in r.groups:
            d = g.decision
            head = f"{name} 触发单 UID {g.trigger_uid}，{BR.col_label(g.col)} {g.count}"
            if d is None:
                odd.append(f"{head}：{g.note or '关联列表没读成'}")
                continue
            tag = "（校准试读）" if g.probe else ""
            if d.action == BR.BAN:
                if g.banned or live_ban:
                    tail = f"新禁 {g.banned} 个（{d.already_disabled} 个原来就禁用）"
                else:
                    tail = f"该禁 {g.would_ban} 个，没点（{d.already_disabled} 个原来就禁用）"
                if d.zero_excluded:
                    tail += f"，{_zero_text(d)}后剩 {d.nonzero_count} 个充过值的，按这 {d.nonzero_count} 个判定"
                ban_lines.append(f"- {head}{tag}：全组充值 {_amounts_text(d)}，差值 {BR.fmt_dec(d.diff)}，{tail}"
                                 + (f"；{g.note}" if g.note else ""))
            elif d.action == BR.DIFF_AT_LIMIT:
                d30_val = BR.fmt_dec(d.diff)
                d30.append(f"- {head}{tag}：全组充值 {_amounts_text(d)}，正好差 {BR.fmt_dec(d.diff)}，没禁")
            elif d.action == BR.EMPTY:
                empty.append(f"- {head}{tag}：全组充值 {_amounts_text(d)}，有空值/暂无数据，只记录")
            elif d.action == BR.UNREADABLE:
                odd.append(f"{head}{tag}：{d.reason}，没禁")
            elif d.action == BR.ZERO_TOO_FEW:
                zero_lines.append(f"- {head}{tag}：全组充值 {_amounts_text(d)}，{_zero_text(d)}，{d.reason}")
            if g.note and d.action != BR.BAN:
                odd.append(f"{head}：{g.note}")
            if d.zero_excluded and d.action not in (BR.BAN, BR.ZERO_TOO_FEW):
                zero_lines.append(f"- {head}{tag}：全组充值 {_amounts_text(d)}，{_zero_text(d)}后剩 {d.nonzero_count} 个充过值的，"
                                  f"按这 {d.nonzero_count} 个判定：{d.reason}，没禁")
    direct_lines = []
    for r in results:
        name = site_short(r.site)
        for d in r.direct_banned:
            direct_lines.append(f"- {name} UID {d.order.uid} 单号 {d.order.order_no or '（没读到）'}：{d.detail}；已禁用")
        for d in r.direct_planned:
            direct_lines.append(f"- {name} UID {d.order.uid} 单号 {d.order.order_no or '（没读到）'}：{d.detail}；"
                                + ("该禁，没点" if not live_ban else "没禁成功"))
    kill_lines = []
    for r in results:
        name = site_short(r.site)
        for d, done in [(x, True) for x in r.direct_banned] + [(x, False) for x in r.direct_planned]:
            if d.tag != BR.CHANNEL_BLACKLIST_TAG:
                continue
            state = "已禁用，驳回 2.00 倍" if done else ("该禁，没点" if not live_ban else "没禁成功")
            kill_lines.append(f"- 站点 {name}，UID {d.order.uid}，单号 {d.order.order_no or '（没读到）'}，"
                              f"渠道号 {str(d.order.channel).strip()}，原因=渠道黑名单；{state}")
    if kill_lines:
        L.append("【渠道黑名单命中】（立即禁用 + 驳回 2.00 倍）：")
        L.extend(kill_lines)
    if direct_lines:
        L.append("直接禁用（渠道黑名单 / 新用户充提比 / 总代0渠道0，不看同号组）：")
        L.extend(direct_lines)
    if ban_lines:
        L.append("禁用：")
        L.extend(ban_lines)
    infl_lines = []
    for r in results:
        name = site_short(r.site)
        ids = list(getattr(r, "influencer_skipped", []) or [])
        for g in r.groups:
            ids.extend(u for u in getattr(g, "influencer_skipped", []) or [] if u not in ids)
        if ids:
            infl_lines.append(f"- {name}：{'、'.join(ids)}")
    if infl_lines:
        L.append("【网红一律不动】（用户类型或备注含「网红」，最高优先级，不禁用、不驳回，留给人工）：")
        L.extend(infl_lines)
    rej = [(site_short(r.site), u, o) for r in results for (u, o) in r.rejected]
    if rej:
        L.append("驳回：")
        L.extend(f"- {n} UID {u} 单号 {o or '（没读到）'}" for n, u, o in rej)
    plan = [(site_short(r.site), u, o) for r in results for (u, o) in r.planned_rejects]
    if plan and not live_reject:
        L.append("该驳回（本人账号禁用，没点）：")
        L.extend(f"- {n} UID {u} 单号 {o or '（没读到）'}" for n, u, o in plan)
    if d30:
        L.append(f"正好差 {d30_val} 没禁的组：")
        L.extend(d30)
    if zero_lines:
        L.append("有 0 充值账号被剔除、且这组没禁：")
        L.extend(zero_lines)
    if empty:
        L.append("充值金额有空值，只记录：")
        L.extend(empty)
    for r in results:
        name = site_short(r.site)
        abbr = sorted(report_abbreviated_uids(r))
        if abbr:
            odd.append(f"{name}：{len(abbr)} 个 UID 页面只显示缩写、没读到完整 UID（{'、'.join(abbr[:8])}"
                       + ("…" if len(abbr) > 8 else "") + "）")
    for r in results:
        name = site_short(r.site)
        odd.extend(f"{name}：{n}" for n in r.notes)
        if r.unopened:
            odd.append(f"{name}：关联列表还没校准，{r.unopened} 组这圈没打开")
        if r.seen_skipped:
            odd.append(f"{name}：{r.seen_skipped} 组之前查过、UID 和数量没变，跳过")
    odd.extend(extra)
    L.append("异常：" + ("；".join(odd) + "。" if odd else "无。"))
    if next_started:
        L.append("")
        L.append(f"第{round_no + 1}圈已经开始了。")
    return "\n".join(L)


def default_report_txt_path() -> str:
    desktop = ""
    if os.name == "nt":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(None, 0, None, 0, buf)
            desktop = buf.value
        except Exception:
            desktop = ""
    if not desktop:
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    return os.path.join(desktop, "APEX同号禁用报告.txt")


def resolve_report_txt_path(cfg: Dict[str, Any]) -> str:
    raw = str(cfg.get("report_txt_path") or "").strip()
    if not raw:
        return default_report_txt_path()
    return raw if os.path.isabs(raw) else os.path.join(HERE, raw)


def append_report_txt(path: str, report: str) -> str:
    """追加到桌面文本：新文件 UTF-8 带 BOM（记事本显示中文），之后追加。失败不抛。"""
    body = report.rstrip() + "\n\n" + ("-" * 40) + "\n\n"
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        new_file = not (os.path.exists(path) and os.path.getsize(path) > 0)
        with open(path, "w" if new_file else "a", encoding="utf-8-sig" if new_file else "utf-8", newline="\r\n") as f:
            f.write(body)
        return path
    except Exception as e:
        return f"（没写上桌面报告：{type(e).__name__}: {e}）"


# ---------------------------------------------------------------------------
# 浏览器部分（playwright 用到时才 import）
# ---------------------------------------------------------------------------
JS_EXTRACT = r"""
(cfg) => {
// ---- 完整 UID（页面上 UID 只显示成 1268...55224 这种缩写，旁边有「复制 UID」按钮）----
// 只读：从格子里的 title / aria-label / data-* 属性和 Vue 组件里存的数据找完整 UID，
// 必须和显示的缩写对得上（前缀、后缀一样、更长、全是数字）才用。不点复制按钮、不动剪贴板。
function uidAbbreviated(s) {
  return /\d\s*(?:\.{2,}|…+|⋯)\s*\d/.test(String(s || ''));
}
function uidMatchesShown(full, shown) {
  full = String(full || '').trim();
  shown = String(shown || '').replace(/\s+/g, '');
  if (!/^\d{6,}$/.test(full)) return false;
  const m = shown.match(/^(\d+)(?:\.{2,}|…+|⋯)(\d+)$/);
  if (!m) return full === shown;
  return full.length > m[1].length + m[2].length && full.startsWith(m[1]) && full.endsWith(m[2]);
}
function fullUidInfo(td) {
  const shown = (td.innerText || '').trim();
  const out = {shown: shown, full: '', source: '', abbreviated: uidAbbreviated(shown)};
  if (!out.abbreviated) { out.full = shown.replace(/\s+/g, ''); out.source = 'text'; return out; }
  const cands = [];
  [td, ...td.querySelectorAll('*')].forEach(el => {
    for (const a of el.attributes || []) {
      const n = a.name.toLowerCase();
      if (n === 'title' || n === 'aria-label' || n.startsWith('data-')) cands.push([String(a.value || ''), n]);
    }
  });
  const seen = new Set();
  const scan = (obj, depth, label) => {
    if (!obj || depth > 3 || typeof obj !== 'object' || seen.has(obj)) return;
    seen.add(obj);
    let keys;
    try { keys = Object.keys(obj); } catch (e) { return; }
    for (const k of keys.slice(0, 200)) {
      if (k.startsWith('__v_') || k === 'dep' || k === '_owner') continue;
      let v;
      try { v = obj[k]; } catch (e) { continue; }
      if ((typeof v === 'string' || typeof v === 'number') && /uid|^id$|user_?id|member_?id/i.test(k)) {
        cands.push([String(v), label + '.' + k]);
      } else if (v && typeof v === 'object' && !(v instanceof Node)) {
        scan(v, depth + 1, label + '.' + k);
      }
    }
  };
  const vueOf = (el) => {
    const list = [];
    if (el.__vueParentComponent) list.push(el.__vueParentComponent);
    if (el.__vue__) list.push(el.__vue__);
    return list;
  };
  let el = td;
  for (let up = 0; up < 4 && el; up++, el = el.parentElement) {
    for (const c of vueOf(el)) {
      scan(c.props, 0, 'vue.props');
      scan(c.setupState, 0, 'vue.setup');
      scan(c.data, 0, 'vue.data');
      scan(c.attrs, 0, 'vue.attrs');
    }
  }
  for (const c of td.querySelectorAll('*')) {
    for (const v of vueOf(c)) { scan(v.props, 0, 'vue.child.props'); scan(v.setupState, 0, 'vue.child.setup'); }
  }
  for (const [v, src] of cands) {
    for (const d of (String(v).match(/\d{6,}/g) || [])) {
      if (uidMatchesShown(d, shown)) { out.full = d; out.source = src; return out; }
    }
  }
  return out;
}

  const root = cfg.root ? document.querySelector(cfg.root) : document;
  if (!root) return null;
  const tables = [...root.querySelectorAll(cfg.table)];
  let ti = -1;
  for (let i = 0; i < tables.length; i++) {
    const ths = [...tables[i].querySelectorAll(cfg.table_header_cells)];
    if (!cfg.must || ths.some(th => (th.innerText || '').replace(/\s+/g, '') === cfg.must)) { if (ths.length) { ti = i; break; } }
  }
  if (ti < 0) return null;
  const t = tables[ti];
  const headers = [...t.querySelectorAll(cfg.table_header_cells)].map(th => (th.innerText || '').trim());
  const rows = [];
  const uidCol = headers.findIndex(h => (h || '').replace(/\s+/g, '') === (cfg.uid_header || 'UID'));
  [...t.querySelectorAll(cfg.table_body_rows)].forEach((tr, di) => {
    const tds = [...tr.querySelectorAll(cfg.row_cells)];
    const cells = tds.map(td => (td.innerText || '').trim());
    const row = {dom_index: di, cells: cells, checked: tr.querySelector(cfg.checked) !== null};
    if (uidCol >= 0 && uidCol < tds.length) row.uid_info = fullUidInfo(tds[uidCol]);
    rows.push(row);
  });
  return {table_index: ti, headers: headers, rows: rows};
}
"""

JS_VISIBLE_TEXTS = r"""
(sel) => [...document.querySelectorAll(sel)].filter(e => {
  const s = getComputedStyle(e);
  return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0;
}).map(e => (e.innerText || e.value || '').trim())
"""

JS_VISIBLE_INPUT_VALUES = r"""
(sel) => [...document.querySelectorAll(sel)].filter(e => {
  const s = getComputedStyle(e);
  return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0;
}).map(e => (e.value !== undefined && e.value !== '' ? e.value : (e.innerText || '')).trim())
"""

# 在提现表的某一格里，找文字正好等于数字的最里层元素，打上标记（之后只点它）
JS_MARK_COUNT = r"""
(cfg) => {
  document.querySelectorAll('[data-apexban-count]').forEach(e => e.removeAttribute('data-apexban-count'));
  const t = document.querySelectorAll(cfg.table)[cfg.ti]; if (!t) return {err: 'no_table'};
  const tr = t.querySelectorAll(cfg.body_rows)[cfg.dom_index]; if (!tr) return {err: 'no_row'};
  const td = tr.querySelectorAll(cfg.row_cells)[cfg.ci]; if (!td) return {err: 'no_cell'};
  const norm = s => String(s || '').replace(/\s+/g, '');
  if (norm(td.innerText) !== cfg.text) return {err: 'cell_text', text: td.innerText};
  const cands = [...td.querySelectorAll(cfg.click)].filter(e => norm(e.innerText) === cfg.text);
  let el = cands.find(e => !cands.some(o => o !== e && e.contains(o))) || null;
  if (!el) el = td;
  el.setAttribute('data-apexban-count', '1');
  return {tag: el.tagName.toLowerCase(), cls: String(el.className || ''), cell_html: td.outerHTML.slice(0, 2000)};
}
"""

# 找最上面那个可见弹层，标记成关联列表的外壳
JS_MARK_ROOT = r"""
(cfg) => {
  const vis = e => { const s = getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0; };
  document.querySelectorAll('[data-apexban-root]').forEach(e => e.removeAttribute('data-apexban-root'));
  let r = null;
  if (cfg.body) { r = document.body; }
  else {
    const roots = [...document.querySelectorAll(cfg.sel)].filter(vis);
    if (!roots.length) return null;
    r = roots[roots.length - 1];
    for (const o of roots) if (o !== r && o.contains(r)) { r = o; break; }
  }
  r.setAttribute('data-apexban-root', '1');
  const loading = [...r.querySelectorAll(cfg.loading)].some(vis);
  const tbl = [...r.querySelectorAll(cfg.table)].find(t => t.querySelectorAll(cfg.header_cells).length > 0);
  return {cls: String(r.className || ''), tag: r.tagName.toLowerCase(), has_table: !!tbl, loading: loading,
          text: (r.innerText || '').replace(/\s+/g, ' ').slice(0, 300)};
}
"""

# 标记 关联列表 之外新弹出来的那个确认框
JS_MARK_CONFIRM = r"""
(sel) => {
  const vis = e => { const s = getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0; };
  document.querySelectorAll('[data-apexban-confirm]').forEach(e => e.removeAttribute('data-apexban-confirm'));
  const root = document.querySelector('[data-apexban-root="1"]');
  const ds = [...document.querySelectorAll(sel)].filter(vis).filter(d => d !== root && !(root && (root.contains(d) || d.contains(root))));
  if (!ds.length) return null;
  const d = ds[ds.length - 1];
  d.setAttribute('data-apexban-confirm', '1');
  return {cls: String(d.className || ''), text: (d.innerText || '').replace(/\s+/g, ' ').slice(0, 1000),
          buttons: [...d.querySelectorAll('button')].map(b => (b.innerText || '').trim())};
}
"""

# 校准用：把一个弹层的结构整个记下来（只读）
JS_DUMP = r"""
(cfg) => {
  const clip = (s, n) => { s = String(s == null ? '' : s); return s.length > n ? s.slice(0, n) + '...[+' + (s.length - n) + ']' : s; };
  const vis = e => { const s = getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0; };
  const r = document.querySelector(cfg.root);
  if (!r) return {err: 'root gone', url: location.href};
  const tables = [...r.querySelectorAll(cfg.table)].map((t, i) => ({
    index: i, cls: clip(t.className, 150),
    headers: [...t.querySelectorAll(cfg.header_cells)].map(th => (th.innerText || '').trim()),
    rows: [...t.querySelectorAll(cfg.body_rows)].slice(0, 40).map(tr => ({
      cells: [...tr.querySelectorAll(cfg.row_cells)].map(td => clip((td.innerText || '').trim().replace(/\s+/g, ' '), 80)),
      checkboxes: tr.querySelectorAll('.el-checkbox, input[type=checkbox]').length,
      controls: [...tr.querySelectorAll('button, a, .el-switch, .el-link')].map(b => clip((b.innerText || '').trim(), 30) + ' <' + b.tagName.toLowerCase() + '.' + clip(b.className, 60) + '>')
    })),
    first_row_html: clip((t.querySelector(cfg.body_rows) || {}).outerHTML, 6000)
  }));
  return {
    url: location.href, root_cls: clip(r.className, 200), root_tag: r.tagName.toLowerCase(),
    title: [...r.querySelectorAll('.el-dialog__title, .el-drawer__title, .el-message-box__title, header')].map(e => clip((e.innerText || '').trim(), 100)),
    text: clip((r.innerText || '').replace(/\s+/g, ' '), 5000),
    buttons: [...r.querySelectorAll('button, .el-button, [role=button]')].map(b => ({text: clip((b.innerText || '').trim(), 40), cls: clip(b.className, 120), visible: vis(b), disabled: !!b.disabled})),
    close_icons: [...r.querySelectorAll('.el-dialog__headerbtn, .el-drawer__close-btn, .el-message-box__headerbtn, [aria-label=Close], [aria-label=close]')].map(e => clip(e.outerHTML, 300)),
    pager: [...r.querySelectorAll('.el-pagination')].map(e => clip((e.innerText || '').replace(/\s+/g, ' '), 200)),
    inputs: [...r.querySelectorAll('input, textarea, select')].slice(0, 30).map(i => ({type: i.type || '', value: i.value, placeholder: i.getAttribute('placeholder') || ''})),
    tables: tables,
    html: clip(r.outerHTML, 120000)
  };
}
"""


def beep() -> None:
    try:
        import winsound
        for _ in range(3):
            winsound.Beep(1200, 400)
    except Exception:
        print("\a\a\a", end="", flush=True)


def alarm(msg: str) -> None:
    print("\n" + "=" * 60)
    print("!!! " + msg)
    print("=" * 60, flush=True)
    beep()


NONINTERACTIVE = os.environ.get("APEX_NONINTERACTIVE") == "1"
# 登录时自己等（每 2 秒看一次，最多 10 分钟），不用回终端按回车；结束时的「按回车退出」仍是正常的按回车
LOGIN_POLL = NONINTERACTIVE or os.environ.get("APEX_LOGIN_POLL") == "1"


def ask(msg: str) -> str:
    beep()
    if NONINTERACTIVE:
        print(f"[后台模式] {msg} —— 新建 {STOP_FILE} 即继续/退出", flush=True)
        while not os.path.exists(STOP_FILE):
            time.sleep(2)
        return ""
    try:
        return input(msg)
    except EOFError:
        return ""


@dataclass
class RelatedView:
    kind: str           # dialog / tab / route
    page: Any
    site: str

    @property
    def root_sel(self) -> str:
        return '[data-apexban-root="1"]'


class BanBot:
    def __init__(self, cfg: Dict[str, Any], ctx: Any, live_reject: bool, live_ban: bool,
                 calibrate_ban: bool = False, state: Optional[Dict[str, Any]] = None):
        self.cfg = cfg
        self.sel = cfg["selectors"]
        self.txt = cfg["texts"]
        self.ctx = ctx
        self.live_reject = bool(live_reject)
        self.live_ban = bool(live_ban) and bool(cfg.get("ban_calibrated"))
        self.calibrate_ban = bool(calibrate_ban)
        self.calibrated_once = False
        self.related_ok = bool(cfg.get("related_read_calibrated"))
        self.probes_this_run = 0
        self.pages: Dict[str, Any] = {}
        self.visited: Set[str] = set()
        self.problems: List[str] = []
        self.state = state if state is not None else {}
        self.mem_seen: Dict[str, int] = {}          # 只看模式：本次运行里看过的组
        self.last_headers: List[str] = []           # 最近一次读到的主表表头（查缺列用）
        self.uid_pool: Set[str] = set()              # 关联列表弹窗接口返回的完整 UID（每开一组清一次）
        self.main_uid_pool: Set[str] = set()         # 提现订单主列表接口返回的完整 UID
        self.queried_sites: Set[str] = set()
        self.log_dir = os.path.join(HERE, cfg.get("log_dir", "logs"))
        os.makedirs(self.log_dir, exist_ok=True)

    # ---------------- 通用 ----------------
    def _attach(self, page: Any) -> None:
        page.on("pageerror", lambda err: self.problems.append(f"页面脚本错误: {str(err)[:200]}"))

        def on_dialog(d):
            self.problems.append(f"原生弹窗({d.type}): {d.message[:200]}")
            try:
                d.dismiss()          # 一律取消
            except Exception:
                pass
        page.on("dialog", on_dialog)

        def on_response(resp):
            try:
                if "/api/" in resp.url and not any(k in resp.url for k in ("getOnlineUserCount", "getMenu", "getUserInfo")):
                    body = resp.json()
                    if "/api/member/getUserList" in resp.url:
                        self.uid_pool.update(collect_api_uids(body))          # 关联列表弹窗
                    elif "/api/payment/getWithdrawOrderList" in resp.url:
                        self.main_uid_pool.update(collect_api_uids(body))     # 提现订单主列表
                    if os.environ.get("APEX_API_DEBUG"):
                        with open(os.path.join(self.log_dir, "api-debug.jsonl"), "a", encoding="utf-8") as f:
                            f.write(json.dumps({"url": urlparse(resp.url).path, "post": (resp.request.post_data or "")[:300],
                                                "body": json.dumps(body, ensure_ascii=False)[:1500]}, ensure_ascii=False) + "\n")
            except Exception:
                pass                                  # 抓不到就还是用页面上显示的
        page.on("response", on_response)

    def get_page(self, site: str) -> Any:
        if site in self.pages:
            return self.pages[site]
        blanks = [p for p in self.ctx.pages if p.url in ("about:blank", "chrome://newtab/", "") and p not in self.pages.values()]
        page = blanks[0] if blanks else self.ctx.new_page()
        self._attach(page)
        self.pages[site] = page
        return page

    def vis(self, selector: str) -> str:
        return ", ".join(f"{s.strip()}:visible" for s in selector.split(",") if s.strip())

    def visible_texts(self, page: Any, selector: str) -> List[str]:
        return page.evaluate(JS_VISIBLE_TEXTS, selector)

    def check_fatal(self, page: Any) -> None:
        if self.problems:
            msg = "；".join(self.problems)
            self.problems.clear()
            if any("原生弹窗" in p for p in msg.split("；")):
                alarm(f"出现原生弹窗，已取消，停下：{msg}")
                raise FatalStop(msg)
            print(f"  （页面脚本报错，记下继续：{msg[:200]}）", flush=True)
        for t in self.visible_texts(page, self.sel["popups"]):
            if any(w in t for w in self.txt["fatal_popup_words"]):
                alarm(f"出现错误弹窗，停下，我没有点确定：{t[:120]!r}")
                raise FatalStop(f"错误弹窗: {t[:120]}")

    def assert_no_dialog(self, page: Any) -> None:
        self.check_fatal(page)
        shown = [t for t in self.visible_texts(page, self.sel["dialog_root"]) if t]
        if shown:
            self._cancel_all(page)
            time.sleep(0.5)
            shown = [t for t in self.visible_texts(page, self.sel["dialog_root"]) if t]
            if shown:
                alarm(f"页面上有关不掉的弹窗，停下，我没有点确定：{shown[0][:120]!r}")
                raise FatalStop("不认识的弹窗")

    def _cancel_all(self, page: Any) -> None:
        cancel = self.txt["cancel_button"]
        try:
            loc = page.locator(self.vis(self.sel["dialog_root"]))
            for i in range(loc.count()):
                b = loc.nth(i).get_by_role("button", name=cancel, exact=True)
                if b.count():
                    b.first.click(timeout=3000)
        except Exception:
            pass

    def click_button(self, scope: Any, text: str, css: str = "", allow_ban: bool = False) -> None:
        """只点允许的按钮；点前核对文字完全一致。含 没收/封号/通过/重置/启用 一律不点；禁用 只在禁用流程里点。"""
        if any(w in text for w in NEVER_CLICK_WORDS):
            raise FatalStop(f"拒绝点按钮：{text}")
        if "禁用" in text and not allow_ban:
            raise FatalStop(f"拒绝点按钮：{text}（不在禁用流程里）")
        loc = scope.locator(css) if css else scope.get_by_role("button", name=text, exact=True)
        if loc.count() < 1:
            raise SiteSkip(f"找不到按钮「{text}」")
        btn = loc.first
        label = (btn.inner_text() or "").strip()
        if norm_header(label) != norm_header(text):
            alarm(f"按钮文字不对：想点「{text}」，实际是「{label}」，没点。")
            raise FatalStop(f"按钮文字不符 {label!r} != {text!r}")
        if btn.is_disabled():
            raise SiteSkip(f"按钮「{text}」是灰的")
        btn.click(timeout=8000)

    # ---------------- 进站 ----------------
    def _login_visible(self, page: Any) -> bool:
        try:
            return page.locator(self.vis(self.sel["login_indicator"])).count() > 0
        except Exception:
            return False

    def _goto(self, page: Any, site: str) -> None:
        url = site_url(self.cfg, site)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            raise SiteSkip(f"打不开 {url}（{type(e).__name__}）")

    def extract(self, page: Any, root: str = "", must: Optional[str] = None) -> Optional[Dict[str, Any]]:
        s = self.sel
        return page.evaluate(JS_EXTRACT, {
            "root": root, "table": s["table"], "table_header_cells": s["table_header_cells"],
            "table_body_rows": s["table_body_rows"], "row_cells": s["row_cells"],
            "checked": s["row_checkbox_checked"],
            "must": s["table_must_have_header"] if must is None else must,
            "uid_header": (self.cfg["columns"].get("uid") or ["UID"])[0],
        })

    def open_site(self, site: str) -> Any:
        page = self.get_page(site)
        if window_focus_enabled(self.cfg):      # 默认不置顶、不抢焦点（20261211c）
            try:
                page.bring_to_front()
            except Exception:
                pass
        url = site_url(self.cfg, site)
        if site not in self.visited or not host_matches(page.url, self.cfg, site) or "paymentWithdraw" not in page.url:
            self._goto(page, site)
            self.visited.add(site)
        for _ in range(4):
            deadline = time.time() + 15
            while time.time() < deadline:
                if not host_matches(page.url, self.cfg, site):
                    raise SiteSkip(f"标签页域名不对（{urlparse(page.url).hostname}），不动它。网址 {url}")
                try:
                    if self.extract(page) is not None:
                        self.check_fatal(page)
                        return page
                except Exception:
                    pass
                if self._login_visible(page) or "login" in page.url.lower():
                    break
                time.sleep(0.5)
            if self._login_visible(page) or "login" in page.url.lower():
                alarm(f"{site_short(site)} 需要登录：请在浏览器里自己登录（脚本不会填账号密码）。网址 {page.url}")
                if LOGIN_POLL:
                    t_end = time.time() + 600
                    while time.time() < t_end and (self._login_visible(page) or "login" in page.url.lower()):
                        if stop_requested():
                            raise SiteSkip(f"需要登录，收到停止。网址 {page.url}")
                        time.sleep(2)
                    if self._login_visible(page) or "login" in page.url.lower():
                        raise SiteSkip(f"需要登录，等了 10 分钟没登上。网址 {page.url}")
                else:
                    ans = ask("登录好以后回到这里按回车继续；输入 s 再回车=跳过这个站：")
                    if ans.strip().lower() == "s":
                        raise SiteSkip(f"需要登录，已跳过。网址 {url}")
                if "paymentWithdraw" not in page.url:
                    self._goto(page, site)
                continue
            break
        raise SiteSkip(f"没有看到提现订单表格。网址 {url}")

    # ---------------- 筛选 / 查询 / 读表 ----------------
    def _filters_ok(self, page: Any) -> Tuple[bool, bool]:
        pend = self.txt["pending_status"]
        status_ok = any(pend in t for t in self.visible_texts(page, self.sel["status_select"]))
        sizes = page.evaluate(JS_VISIBLE_INPUT_VALUES, self.sel["page_size_input"])
        return status_ok, any("100" in v for v in sizes)

    def _pick_option(self, page: Any, select_loc: Any, option_text: str) -> bool:
        select_loc.first.click(timeout=5000)
        time.sleep(0.4)
        opts = page.locator(".el-select-dropdown__item:visible").filter(has_text=re.compile(rf"^\s*{re.escape(option_text)}\s*$"))
        if opts.count() < 1:
            page.keyboard.press("Escape")
            return False
        opts.first.click()
        time.sleep(0.4)
        return True

    # ---- 时间筛选（创建时间 / 回调时间 …）：设成「当日」起止 ----
    def platform_date(self) -> str:
        return today_by_cfg(self.cfg)

    def date_filter_labels(self) -> List[str]:
        v = self.cfg.get("date_filter_labels", [])
        return [str(x).strip() for x in v if str(x).strip()] if isinstance(v, (list, tuple)) else []

    def _range_inputs(self, page: Any, label_text: str) -> Any:
        """提现订单页筛选栏里「label_text」的起止框（只认看得见的）。先按标签文字完全匹配，找不到再按「包含」找。"""
        inp = None
        for pat in (re.compile(rf"^\s*{re.escape(label_text)}\s*$"), re.compile(re.escape(label_text))):
            label = page.locator(".el-form-item__label").filter(has_text=pat)
            inp = page.locator(".el-form-item").filter(has=label).locator("input.el-range-input:visible")
            try:
                if inp.count() >= 2:
                    break
            except Exception:
                pass
        return inp

    def _is_datetime_range(self, page: Any, label_text: str) -> bool:
        """这个筛选是「日期时间」选择器（要填 YYYY-MM-DD HH:mm:ss）还是纯「日期」选择器（YYYY-MM-DD）。"""
        try:
            label = page.locator(".el-form-item__label").filter(has_text=re.compile(re.escape(label_text)))
            ed = page.locator(".el-form-item").filter(has=label).locator(".el-date-editor--datetimerange")
            return ed.count() >= 1
        except Exception:
            return False

    def _dates_state(self, page: Any, today: str) -> Tuple[List[str], List[str], List[str]]:
        """返回 (已经是当日的, 要设的, 页面上找不到框的) 三组标签。"""
        ok: List[str] = []
        todo: List[str] = []
        missing: List[str] = []
        for lab in self.date_filter_labels():
            try:
                inp = self._range_inputs(page, lab)
                n = inp.count()
            except Exception:
                n = 0
            if n < 2:
                missing.append(lab)
                continue
            try:
                vals = [inp.nth(i).input_value().strip() for i in range(2)]
            except Exception:
                vals = []
            (ok if len(vals) >= 2 and vals[0].startswith(today) and vals[1].startswith(today) else todo).append(lab)
        return ok, todo, missing

    def _set_date_range(self, page: Any, label_text: str, today: str) -> None:
        inp = self._range_inputs(page, label_text)
        if inp.count() < 2:
            raise SiteSkip(f"找不到「{label_text}」的起止日期框")
        if self._is_datetime_range(page, label_text):
            start, end = f"{today} 00:00:00", f"{today} 23:59:59"
        else:
            start = end = today
        inp.nth(0).click()
        inp.nth(0).fill(start)
        inp.nth(1).click()
        inp.nth(1).fill(end)
        inp.nth(1).press("Enter")
        time.sleep(0.5)
        page.keyboard.press("Escape")

    def ensure_filters(self, page: Any, site: str, res: Optional[SiteBan] = None) -> None:
        """每次查询前：状态=待审核、每页 100 条（筛选经常被重置，要重新选）。
        date_filter_labels=[]（默认，用户 2026-12-09 定：不筛时间、看全部待审核）时完全不碰任何日期框。"""
        today = self.platform_date()
        labels = self.date_filter_labels()
        # 筛选框可能还没渲染出来：等一等再下结论
        _, _, missing = self._dates_state(page, today) if labels else ([], [], [])
        if missing:
            t_end = time.time() + float(self.cfg.get("date_box_wait_s", 3))
            while time.time() < t_end and missing:
                time.sleep(0.3)
                _, _, missing = self._dates_state(page, today)
        noted = getattr(res, "_nodate_noted", set()) if res is not None else set()
        for attempt in range(3):
            status_ok, size_ok = self._filters_ok(page)
            _, todo, missing = self._dates_state(page, today) if labels else ([], [], [])
            if status_ok and size_ok and not todo:
                if res is not None:
                    for lab in missing:
                        if lab not in noted:
                            noted.add(lab)
                            res.notes.append(f"⚠ 页面上找不到「{lab}」起止框（已等 {self.cfg.get('date_box_wait_s', 3)} 秒），没法设成当日，按页面当前筛选扫；请截图给我")
                    res._nodate_noted = noted  # type: ignore[attr-defined]
                return
            if res is not None and attempt == 0 and not status_ok and site in self.queried_sites:
                res.notes.append("筛选被重置过，已重新选「待审核」")
            try:
                if not status_ok:
                    label = page.locator(".el-form-item__label").filter(has_text=re.compile(r"^\s*状态\s*$"))
                    item = page.locator(".el-form-item").filter(has=label)
                    self._pick_option(page, item.locator(".el-select"), self.txt["pending_status"])
                for lab in todo:
                    self._set_date_range(page, lab, today)
                if not size_ok:
                    self._pick_option(page, page.locator(".el-pagination__sizes .el-select:visible"), "100条/页")
            except SiteSkip:
                raise
            except Exception as e:
                print(f"  自动设筛选失败：{type(e).__name__}: {str(e)[:120]}", flush=True)
        if labels:
            raise SiteSkip(f"状态/时间（{'、'.join(labels)}={today}）/每页条数设不上（待审核 + 当日 + 100条/页）")
        raise SiteSkip("状态/每页条数设不上（待审核 + 100条/页）")

    def query(self, page: Any, site: str, res: Optional[SiteBan] = None) -> None:
        self.ensure_filters(page, site, res)
        self.queried_sites.add(site)
        self.click_button(page, "查询", self.sel.get("btn_query", ""))
        try:
            page.locator(self.sel["loading_mask"]).first.wait_for(state="hidden", timeout=int(self.cfg["query_timeout_s"] * 1000))
        except Exception:
            pass
        time.sleep(0.5)
        self.check_fatal(page)

    def _orders_from_raw(self, raw: Dict[str, Any]) -> List[Order]:
        """原始表 -> 订单；页面上缩写的 UID 用主列表接口抓到的完整 UID 补全。"""
        orders = parse_orders(raw["headers"], [r["cells"] for r in raw["rows"]], self.cfg["columns"],
                              data_row_infos(raw["headers"], raw["rows"]))
        for o in orders:
            if uid_is_abbreviated(o.uid):
                o.uid = resolve_uid_from_pool(o.uid, self.main_uid_pool)
        return orders

    def read_orders(self, page: Any) -> Tuple[List[Order], Dict[str, Any]]:
        raw = self.extract(page)
        if raw is None:
            raise SiteSkip("读不到表格")
        self.last_headers = list(raw["headers"])
        return self._orders_from_raw(raw), raw

    def _pager_total(self, page: Any) -> Optional[int]:
        for t in self.visible_texts(page, self.sel["pager_total"]):
            n = BR.parse_number(t)
            if n is not None:
                return int(n)
        return None

    def read_stable(self, page: Any) -> Tuple[List[Order], Dict[str, Any]]:
        """读第 1 页；关联数显示「-」或有不是待审核的行就等一下重读。"""
        orders, raw = self.read_orders(page)
        pend = self.txt["pending_status"]
        for _ in range(3):
            if all(o.ip is not None and o.device is not None and o.cpf is not None for o in orders) \
                    and all(pend in o.status for o in orders):
                break
            time.sleep(2)
            orders, raw = self.read_orders(page)
        if any(pend not in o.status for o in orders):
            raise SiteSkip("列表里有不是「待审核」的行，列表不稳定，没动")
        return orders, raw

    def read_all_pages(self, page: Any, res: SiteBan) -> List[Order]:
        orders, _ = self.read_stable(page)
        self._first_page_n = len(orders)          # 第 1 页有几行：后面驳回/禁用/开组只处理第 1 页
        total = self._pager_total(page)
        pages_read = 1
        while total is not None and len(orders) < total and pages_read < 30:
            nxt = page.locator(self.sel["pager_next"])
            if nxt.count() < 1 or nxt.first.is_disabled():
                break
            nxt.first.click()
            pages_read += 1
            time.sleep(1.0)
            more, _ = self.read_stable(page)
            if not more:
                break
            orders.extend(more)
        if pages_read > 1:
            prev = page.locator(self.sel["pager_prev"])
            for _ in range(pages_read - 1):
                if prev.count() < 1 or prev.first.is_disabled():
                    break
                prev.first.click()
                time.sleep(1.0)
            res.notes.append(f"待审核有 {total} 条、不止一页；驳回只处理第 1 页上的单")
        return orders

    # ---------------- 勾选（按 订单号+UID+金额 认单）----------------
    def _row_loc(self, page: Any, raw: Dict[str, Any], dom_index: int, root: str = "") -> Any:
        base = page.locator(root) if root else page
        return base.locator(self.sel["table"]).nth(raw["table_index"]).locator(self.sel["table_body_rows"]).nth(dom_index)

    def _find_order(self, raw: Dict[str, Any], key: str) -> Tuple[Optional[int], Optional[Order]]:
        orders = self._orders_from_raw(raw)
        data = [r for r in raw["rows"] if len(r["cells"]) >= len(raw["headers"]) - 2]
        for o, d in zip(orders, data):
            if o.key == key:
                return d["dom_index"], o
        return None, None

    def checked_order_keys(self, page: Any) -> List[str]:
        raw = self.extract(page)
        if raw is None:
            raise SiteSkip("读不到表格")
        orders = self._orders_from_raw(raw)
        data = [r for r in raw["rows"] if len(r["cells"]) >= len(raw["headers"]) - 2]
        return [o.key for o, d in zip(orders, data) if d["checked"]]

    def uncheck_all(self, page: Any, root: str = "", must: Optional[str] = None, box_sel: Optional[str] = None) -> None:
        box_sel = box_sel or self.sel["row_checkbox"]
        for _ in range(300):
            raw = self.extract(page, root, must)
            if raw is None:
                return
            target = next((r for r in raw["rows"] if r["checked"]), None)
            if target is None:
                return
            self._row_loc(page, raw, target["dom_index"], root).locator(box_sel).first.click()
        raise FatalStop("取消勾选一直不成功")

    # ---------------- 驳回（一单一单）----------------
    def _form_input(self, dlg: Any, label: str) -> Optional[Any]:
        item = dlg.locator(self.sel["form_item"], has_text=label)
        if item.count() < 1:
            return None
        inp = item.first.locator(self.sel["form_item_input"])
        return inp.first if inp.count() else None

    def _set_multiplier(self, dlg: Any) -> bool:
        """倍数框：全选清空，输入 2，必须显示 2.00；不对就再来一次，还不对返回 False。"""
        inp = self._form_input(dlg, self.txt["multiplier_label"])
        if inp is None:
            return False
        accept = [a.strip() for a in self.txt["multiplier_accept"]]
        for _ in range(2):
            inp.click()
            inp.fill("")
            inp.fill("2")
            inp.press("Tab")
            if inp.input_value().strip() in accept:
                return True
        return False

    def _remark_empty(self, dlg: Any) -> bool:
        item = dlg.locator(self.sel["form_item"], has_text=self.txt["remark_label"])
        if item.count():
            f = item.first.locator("input, textarea")
            if f.count():
                return f.first.input_value().strip() == ""
        return True

    def reject_one(self, page: Any, site: str, o: Order, res: SiteBan) -> bool:
        """勾这一单 -> 复核(禁用+待审核) -> 批量拒绝 -> 弹框 1 笔、倍数 2.00、备注空 -> 确认拒绝。返回是否点了确认。"""
        if not self.live_reject:
            raise FatalStop("内部错误：只看模式下不应该驳回")
        title = self.txt["title_reject"]

        def skip(msg: str) -> bool:
            res.notes.append(f"UID {o.uid} 驳回没提交：{msg}")
            print(f"  [{site_short(site)}] UID {o.uid} 驳回没提交：{msg}", flush=True)
            return False

        self.assert_no_dialog(page)
        self.uncheck_all(page)
        raw = self.extract(page)
        if raw is None:
            return skip("读不到表格")
        idx, cur = self._find_order(raw, o.key)
        if idx is None or cur is None:
            return skip("勾选时单子已经不在列表里")
        if not BR.is_disabled(cur.acct_status) or self.txt["pending_status"] not in cur.status:
            return skip(f"复核不对：账号状态「{cur.acct_status}」、状态「{cur.status}」")
        if BR.is_influencer(cur) or cur.uid in getattr(self, "_influencer_uids", set()):
            return skip("网红（用户类型或备注含「网红」），一律不动，留给人工")
        self._row_loc(page, raw, idx).locator(self.sel["row_checkbox"]).first.click()
        got = self.checked_order_keys(page)
        if got != [o.key]:
            self.uncheck_all(page)
            return skip(f"勾上的单不对（勾了 {len(got)} 笔）")
        raw = self.extract(page)
        idx2, cur2 = self._find_order(raw, o.key) if raw else (None, None)
        if cur2 is None or not BR.is_disabled(cur2.acct_status) or self.txt["pending_status"] not in cur2.status:
            self.uncheck_all(page)
            return skip("提交前复核不对")
        if BR.is_influencer(cur2):
            self.uncheck_all(page)
            return skip("网红（用户类型或备注含「网红」），一律不动，留给人工")

        self.check_fatal(page)
        self.click_button(page, title, self.sel.get("btn_batch_reject", ""))
        dlg_loc = page.locator(self.vis(self.sel["dialog_root"]))
        try:
            dlg_loc.first.wait_for(state="visible", timeout=5000)
        except Exception:
            self.uncheck_all(page)
            return skip("点了批量拒绝但没弹框")
        if dlg_loc.count() != 1:
            self._cancel_all(page)
            alarm(f"弹框数量不对（{dlg_loc.count()} 个），已点取消，停下。")
            raise FatalStop("弹框数量不对")
        dlg = dlg_loc.first
        titles = list(dict.fromkeys(t.strip() for t in dlg.locator(self.sel["dialog_title"]).all_inner_texts() if t.strip()))
        if titles != [title]:
            self._cancel_all(page)
            alarm(f"弹框标题不对：{titles}，已点取消，停下。")
            raise FatalStop(f"弹框标题不对 {titles}")
        body = " ".join(dlg.locator(self.sel["dialog_body"]).all_inner_texts())
        m = re.search(r"(\d+)\s*笔", body)
        if not m or int(m.group(1)) != 1:
            self._cancel_all(page)
            self.uncheck_all(page)
            return skip(f"弹框笔数 {m.group(1) if m else '读不到'}，不是 1，已取消")
        if not self._set_multiplier(dlg):
            self._cancel_all(page)
            self.uncheck_all(page)
            return skip("倍数框不是 2.00，已取消")
        if not self._remark_empty(dlg):
            self._cancel_all(page)
            self.uncheck_all(page)
            return skip("备注框不是空的，已取消")
        confirm = self.txt["reject_confirm_button"]
        btn = dlg.get_by_role("button", name=confirm, exact=True)
        if btn.count() != 1:
            self._cancel_all(page)
            self.uncheck_all(page)
            return skip(f"找不到唯一的「{confirm}」，已取消")
        btn.first.click()               # 不重复提交
        try:
            page.locator(self.vis(self.sel["dialog_root"])).first.wait_for(state="hidden", timeout=CONFIRM_CLOSE_WAIT_MS)
        except Exception as e:
            if is_closed_error(e):
                raise                      # 浏览器/页面被关：交给外面的浏览器自动恢复
            self._stuck_confirm(page, site, res, f"UID {o.uid} 驳回", ban=False)
        print(f"  [{site_short(site)}] 已确认驳回 UID {o.uid}", flush=True)
        return True

    def reject_disabled(self, page: Any, site: str, res: SiteBan, orders: Sequence[Order]) -> List[Order]:
        """驳回本人禁用的待审核单——单遍：用 do_site 开头那一次 查询+读表 读到的单，逐个提交一次，
        不再点查询核对、不再多轮循环、不再收尾重扫。漏掉的（含本圈刚禁用账号名下的待审核单）留到下一圈。
        每单提交前 reject_one 仍会重新读表按 订单号+UID+金额 认单、复核；失败不重复提交。返回已点确认的单。"""
        protect = bool(self.cfg.get("protect_wanghong_and_350"))
        pend = self.txt["pending_status"]
        failed: Set[str] = set(getattr(res, "_failed", set()))
        submitted: List[Order] = []
        for o in [c for c in BR.reject_candidates(orders, pend, protect) if c.key not in failed]:
            if stop_requested():
                break
            if self.reject_one(page, site, o, res):
                submitted.append(o)
                res.rejected.append((o.uid, o.order_no))
            else:
                failed.add(o.key)
        res._failed = failed      # type: ignore[attr-defined]
        return submitted

    # ---------------- 关联账号列表 ----------------
    def open_related(self, page: Any, site: str, o: Order, col: str, cnt: int, res: SiteBan) -> Optional[RelatedView]:
        raw = self.extract(page)
        if raw is None:
            raise SiteSkip("读不到表格")
        idx, cur = self._find_order(raw, o.key)
        if idx is None or cur is None:
            res.notes.append(f"UID {o.uid} 打开分组前单子已经不在列表里")
            return None
        cur_cnt = getattr(cur, col)
        if cur_cnt is None or int(cur_cnt) != cnt:
            res.notes.append(f"UID {o.uid} 的{BR.col_label(col)}从 {cnt} 变成了 {cur_cnt}，这圈不开")
            return None
        cmap = build_column_map(raw["headers"], self.cfg["columns"], MAIN_REQUIRED, MAIN_OPTIONAL)
        s = self.sel
        mark = page.evaluate(JS_MARK_COUNT, {"table": s["table"], "ti": raw["table_index"], "body_rows": s["table_body_rows"],
                                             "dom_index": idx, "row_cells": s["row_cells"], "ci": cmap[col],
                                             "text": str(cnt), "click": s["count_click"]})
        if not mark or mark.get("err"):
            res.notes.append(f"UID {o.uid} 的{BR.col_label(col)}数字点不到（{mark}）")
            return None
        self.assert_no_dialog(page)
        self.uid_pool.clear()                        # 每开一组先清
        before_pages = list(self.ctx.pages)
        before_url = page.url
        target = page.locator('[data-apexban-count="1"]').first
        try:
            target.click(timeout=5000)
        except Exception:
            try:
                target.dispatch_event("click")
            except Exception as e:
                res.notes.append(f"UID {o.uid} 点{BR.col_label(col)}数字出错：{type(e).__name__}")
                return None
        self._last_count_mark = mark
        deadline = time.time() + float(self.cfg.get("related_open_timeout_s", 10))
        root_info = None
        view: Optional[RelatedView] = None
        while time.time() < deadline:
            new = [p for p in self.ctx.pages if p not in before_pages]
            if new:
                p2 = new[0]
                self._attach(p2)
                try:
                    p2.wait_for_load_state("domcontentloaded", timeout=10000)
                except Exception:
                    pass
                view = RelatedView("tab", p2, site)
                break
            if page.url != before_url:
                view = RelatedView("route", page, site)
                break
            root_info = page.evaluate(JS_MARK_ROOT, self._root_cfg(body=False))
            if root_info and root_info.get("has_table") and not root_info.get("loading"):
                return RelatedView("dialog", page, site)
            time.sleep(0.4)
        if view is not None:
            t_end = time.time() + 10
            while time.time() < t_end:
                info = view.page.evaluate(JS_MARK_ROOT, self._root_cfg(body=True))
                if info and info.get("has_table") and not info.get("loading"):
                    break
                time.sleep(0.5)
            return view
        if root_info:
            return RelatedView("dialog", page, site)      # 弹出来了但没看到表格：也交给调用方记录/关闭
        res.notes.append(f"UID {o.uid} 点了{BR.col_label(col)} {cnt} 以后 {self.cfg.get('related_open_timeout_s', 10)} 秒没出列表（卡住）")
        return None

    def _root_cfg(self, body: bool) -> Dict[str, Any]:
        s = self.sel
        return {"body": body, "sel": s["related_root"], "table": s["table"], "header_cells": s["table_header_cells"],
                "loading": s["loading_mask"]}

    def _dump_cfg(self, root: str) -> Dict[str, Any]:
        s = self.sel
        return {"root": root, "table": s["table"], "header_cells": s["table_header_cells"],
                "body_rows": s["table_body_rows"], "row_cells": s["row_cells"]}

    def read_related(self, view: RelatedView) -> Tuple[Optional[List[Account]], Optional[int], str, Optional[Dict[str, Any]]]:
        """-> (账号, 列表分页共 N 条, 读不成的原因, raw)"""
        raw = self.extract(view.page, view.root_sel, must="")
        if raw is None:
            return None, None, "关联列表里没找到表格", None
        try:
            accs = parse_related(raw["headers"], [r["cells"] for r in raw["rows"]], self.cfg["related_columns"],
                                 data_row_infos(raw["headers"], raw["rows"]))
        except HeaderError as e:
            return None, None, f"关联列表表头对不上：{e}", raw
        for a in accs:
            if uid_is_abbreviated(a.uid):
                a.uid = resolve_uid_from_pool(a.uid, self.uid_pool)
        total = None
        try:
            texts = view.page.locator(view.root_sel).locator(self.vis(self.sel["related_pager_total"])).all_inner_texts()
            for t in texts:
                n = BR.parse_number(t)
                if n is not None:
                    total = int(n)
                    break
        except Exception:
            pass
        return accs, total, "", raw

    def close_related(self, view: RelatedView, site: str) -> None:
        if view.kind == "tab":
            try:
                view.page.close()          # 只关脚本自己点出来的新标签页
            except Exception:
                pass
            return
        if view.kind == "route":
            self._goto(view.page, site)
            return
        page = view.page
        root = page.locator(view.root_sel)
        for attempt in range(4):
            try:
                if root.count() == 0 or not root.first.is_visible():
                    return
            except Exception:
                return
            try:
                if attempt == 0:
                    icon = root.locator(self.vis(self.sel["related_close"]))
                    if icon.count():
                        icon.first.click(timeout=3000)
                elif attempt == 1:
                    for t in self.txt.get("close_button_texts", []):
                        if any(w in t for w in NEVER_CLICK_WORDS) or "禁用" in t:
                            continue
                        b = root.get_by_role("button", name=t, exact=True)
                        if b.count():
                            b.first.click(timeout=3000)
                            break
                else:
                    page.keyboard.press("Escape")
            except Exception:
                pass
            t_end = time.time() + 3
            while time.time() < t_end:
                try:
                    if root.count() == 0 or not root.first.is_visible():
                        return
                except Exception:
                    return
                time.sleep(0.3)
        self.visited.discard(site)          # 下次进这个站重新打开页面
        raise SiteSkip("关联列表关不掉，这个站这圈先跳过")

    def _write_log(self, prefix: str, info: Dict[str, Any]) -> str:
        path = os.path.join(self.log_dir, f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False, indent=1, default=str)
        except Exception as e:
            return f"(写日志失败 {e})"
        return path

    def _probe_logs(self) -> int:
        try:
            return len([n for n in os.listdir(self.log_dir) if n.startswith("related-probe-")])
        except OSError:
            return 0

    def handle_group(self, page: Any, site: str, o: Order, col: str, cnt: int, res: SiteBan, probe: bool) -> Optional[List[str]]:
        """打开一组 -> 读 -> 判断 ->（真禁/校准）-> 关。返回组里所有 UID（同一圈里别的单在这组里就不用再开）。"""
        rec = GroupRecord(site, o.uid, col, cnt, probe=probe)
        res.groups.append(rec)
        view = self.open_related(page, site, o, col, cnt, res)
        if view is None:
            rec.note = "关联列表没打开"
            return None
        uids: Optional[List[str]] = None
        try:
            if probe:
                dump = view.page.evaluate(JS_DUMP, self._dump_cfg(view.root_sel))
                dump.update({"site": site, "trigger_uid": o.uid, "col": col, "count": cnt, "kind": view.kind,
                             "count_cell": getattr(self, "_last_count_mark", None)})
            accs, total, err, _raw = self.read_related(view)
            if accs is None:
                rec.note = err
            else:
                uids = [a.uid for a in accs]
                rec.decision = BR.evaluate_group(accs, expected_count=cnt, list_total=total,
                                                 count_must_match=bool(self.cfg.get("related_count_must_match", True)),
                                                 diff_limit=Decimal(str(self.cfg.get("diff_limit", 50))),
                                                 count_threshold=Decimal(str(self.cfg.get("count_threshold", 3))))
                print(f"  [{site_short(site)}] 组 UID {o.uid} {BR.col_label(col)} {cnt}：{rec.decision.action} "
                      f"充值 {_amounts_text(rec.decision)} {rec.decision.reason}", flush=True)
            if probe:
                dump["parsed"] = {"accounts": [a.__dict__ for a in accs] if accs else None, "list_total": total,
                                  "error": err, "decision": rec.decision.__dict__ if rec.decision else None}
                print(f"  [校准] 关联列表结构已记到 {self._write_log(f'related-probe-{site_short(site)}', dump)}", flush=True)
            d = rec.decision
            if d is not None and d.zero_excluded and not rec.zero_skipped:
                rec.zero_skipped = list(d.zero_excluded)
            if d is not None and d.action == BR.BAN:
                # 判定阶段已经把 0 充值账号当不存在剔掉了（人数/差值/to_ban 都不含它们）；这里再保险剔一次
                targets, zs = BR.split_zero_deposit(d.to_ban, accs or [])
                rec.zero_skipped = list(dict.fromkeys(list(d.zero_excluded) + zs))
                targets, infl = self._drop_influencers(targets, accs or [])
                if infl:
                    rec.influencer_skipped = list(infl)
                    rec.note = (rec.note + "；" if rec.note else "") + f"网红 {len(infl)} 个不禁，跳过：{'、'.join(infl)}"
                    print(f"  [{site_short(site)}] 组 UID {o.uid}：网红 {len(infl)} 个不禁，跳过：{'、'.join(infl)}", flush=True)
                rec.ban_targets = list(targets)
                if not targets:
                    rec.note = (rec.note + "；" if rec.note else "") + "剔除网红后没有要禁的账号，未禁"
                elif self.live_ban:
                    self.ban_accounts(view, site, targets, rec, res)
                elif self.calibrate_ban and not self.calibrated_once:
                    self.ban_calibrate(view, site, targets, rec, res)
            elif (self.calibrate_ban and not self.calibrated_once and not self.live_ban
                  and d is not None and accs):
                # 校准专用：这一圈没有「该禁」的组，就拿任意一组里第 1 个启用的账号：只勾上看看（关联列表里的批量禁用点了即生效，校准绝不点它）。
                # 校准模式永远只读（run() 里 readonly=True -> live_ban=False），确认框只取消、不点确定。
                en = [a.uid for a in accs if not a.disabled and not uid_is_abbreviated(a.uid)]
                if en:
                    self.ban_calibrate(view, site, en[:1], rec, res)
        finally:
            stuck = sys.exc_info()[0]
            stuck = stuck is not None and issubclass(stuck, ConfirmPopupStuck)
            try:
                self.close_related(view, site)
            except SiteSkip:
                if not stuck:          # 确认框没关已经要跳过这个站了，别让「关联列表关不掉」盖掉原因
                    raise
        # 记住看过的组（只看模式只记在内存里，真跑时还会重新判断）
        k = BR.group_key(site, col, o.uid)
        if rec.decision is not None and rec.decision.action != BR.UNREADABLE:
            done = rec.decision.action != BR.BAN or (self.live_ban and rec.banned == len(rec.ban_targets))
            if done and self.live_ban:
                self.state.setdefault("groups", {})[k] = cnt
            self.mem_seen[k] = cnt
        return uids

    # ---------------- 禁用（只在 live_ban + ban_calibrated 时）----------------
    def _rel_uid(self, r: Dict[str, Any], uid_col: int) -> str:
        u = row_uid(r, uid_col)
        return resolve_uid_from_pool(u, self.uid_pool) if uid_is_abbreviated(u) else u

    def _tick_accounts(self, view: RelatedView, uids: Sequence[str]) -> Optional[str]:
        page, root = view.page, view.root_sel
        box = self.sel["related_row_checkbox"]
        self.uncheck_all(page, root, "", box)
        for u in uids:
            raw = self.extract(page, root, "")
            if raw is None:
                return "关联列表读不到"
            cmap = build_column_map(raw["headers"], self.cfg["related_columns"], RELATED_REQUIRED)
            hit = [r for r in raw["rows"] if cmap["uid"] < len(r["cells"]) and self._rel_uid(r, cmap["uid"]) == u]
            if len(hit) != 1:
                return f"UID {u} 在关联列表里找到 {len(hit)} 行"
            st = hit[0]["cells"][cmap["acct_status"]]
            if BR.is_disabled(st):
                return f"UID {u} 已经是禁用，不该勾"
            self._row_loc(page, raw, hit[0]["dom_index"], root).locator(box).first.click()
        raw = self.extract(page, root, "")
        cmap = build_column_map(raw["headers"], self.cfg["related_columns"], RELATED_REQUIRED)
        got = sorted(self._rel_uid(r, cmap["uid"]) for r in raw["rows"] if r["checked"])
        if got != sorted(uids):
            return f"勾上的账号和要禁的不一致（勾了 {len(got)} 个，要禁 {len(uids)} 个）"
        return None

    def _open_ban_confirm(self, view: RelatedView) -> Tuple[Optional[Dict[str, Any]], str]:
        page = view.page
        root = page.locator(view.root_sel)
        self.click_button(root, self.txt["ban_button_text"], allow_ban=True)
        t_end = time.time() + 5
        while time.time() < t_end:
            info = page.evaluate(JS_MARK_CONFIRM, self.sel["dialog_root"])
            if info:
                return info, ""
            time.sleep(0.3)
        try:   # 没认出确认框：把当前所有可见的浮层记下来，方便对选择器
            self.last_confirm_diag = page.evaluate("""() => {
              const vis = e => { const s = getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden' && e.getClientRects().length > 0; };
              return [...document.querySelectorAll('.el-overlay, .el-popper, .el-message-box, .el-dialog, .el-drawer, .el-message, .el-notification, [role=dialog], [role=alertdialog], [role=tooltip]')]
                .filter(vis).map(e => ({tag: e.tagName, cls: String(e.className).slice(0, 160), role: e.getAttribute('role'),
                   text: (e.innerText || '').replace(/\\s+/g, ' ').slice(0, 300), buttons: [...e.querySelectorAll('button')].map(b => (b.innerText || '').trim())}));
            }""")
            page.screenshot(path=os.path.join(self.log_dir, f"confirm-missing-{datetime.now():%H%M%S}.png"))
        except Exception:
            pass
        return None, "点了批量禁用但没弹确认框"

    def _confirm_ok(self, info: Dict[str, Any], n: int) -> str:
        text = info.get("text", "")
        if self.txt["ban_dialog_must_contain"] not in text:
            return f"确认框里没有「{self.txt['ban_dialog_must_contain']}」"
        bad = [w for w in BAN_DIALOG_FORBIDDEN_WORDS if w in text]
        if bad:
            return f"确认框里有「{'、'.join(bad)}」"
        nums = re.findall(r"数量\s*[:：]\s*(\d+)", text) or re.findall(r"(\d+)\s*(?:个|笔|条|位|名|人|账号|用户)", text)
        if nums and int(nums[0]) != n:
            return f"确认框数量 {nums[0]} 和要禁的 {n} 个不一致"
        if self.txt["ban_confirm_button"] not in info.get("buttons", []):
            return f"确认框里没有「{self.txt['ban_confirm_button']}」按钮"
        return ""

    def _cancel_confirm(self, page: Any) -> None:
        c = page.locator('[data-apexban-confirm="1"]')
        try:
            b = c.get_by_role("button", name=self.txt["cancel_button"], exact=True)
            if b.count():
                b.first.click(timeout=3000)
            else:
                page.keyboard.press("Escape")
        except Exception:
            page.keyboard.press("Escape")

    def ban_calibrate(self, view: RelatedView, site: str, uids: Sequence[str], rec: GroupRecord, res: SiteBan) -> None:
        """校准：勾上 -> 点批量禁用 -> 记下确认框 -> 点取消（不真禁）。"""
        self.calibrated_once = True
        page = view.page
        err = self._tick_accounts(view, uids)
        info: Dict[str, Any] = {"site": site, "trigger_uid": rec.trigger_uid, "col": rec.col, "to_ban": list(uids), "tick_error": err}
        if not err and not self.cfg.get("related_ban_needs_confirm", False):
            # 2026-12-08 实测：关联列表弹窗里的「批量禁用」点一下就直接生效（没有确认框）。所以这里绝不点它，
            # 只核对：勾上以后按钮变成可点、勾的就是要禁的那几个。
            try:
                b = page.locator(view.root_sel).get_by_role("button", name=self.txt["ban_button_text"], exact=True)
                info["ban_button_enabled_after_tick"] = bool(b.count() == 1 and b.first.is_enabled())
            except Exception as e:
                info["ban_button_enabled_after_tick"] = f"查不到：{type(e).__name__}"
            info["note"] = "关联列表弹窗的批量禁用无确认框、点了即生效：校准只勾选不点"
        elif not err:
            confirm, err2 = self._open_ban_confirm(view)
            info["confirm"] = confirm
            info["open_error"] = err2
            info["overlays_seen"] = getattr(self, "last_confirm_diag", None)
            if confirm:
                info["confirm_dump"] = page.evaluate(JS_DUMP, self._dump_cfg('[data-apexban-confirm="1"]'))
                info["check_result"] = self._confirm_ok(confirm, len(uids)) or "OK"
                self._cancel_confirm(page)
        time.sleep(0.5)
        try:
            self.uncheck_all(page, view.root_sel, "", self.sel["related_row_checkbox"])
        except Exception:
            pass
        path = self._write_log(f"ban-calib-{site_short(site)}", info)
        rec.note = (f"校准：只勾选、没点批量禁用（弹窗里点了就直接禁，没有确认框）（记录 {os.path.basename(path)}）"
                    if not self.cfg.get("related_ban_needs_confirm", False) else
                    f"校准：点了批量禁用看确认框，然后点了取消，没有真禁（记录 {os.path.basename(path)}）")
        print(f"  [校准] {rec.note}", flush=True)

    def _drop_influencers(self, uids: Sequence[str], accs: Sequence[BR.Account]) -> Tuple[List[str], List[str]]:
        """网红最高优先级（2026-12-12）：从要禁的 UID 里剔除网红。
        网红 = 关联列表里这一行的 用户类型/备注 含「网红」（列表有这两列时），或这个 UID 在本站待审核列表里是网红。"""
        known = set(getattr(self, "_influencer_uids", set()) or set())
        for a in accs:
            if a.uid and BR.is_influencer(a):
                known.add(a.uid)
        keep = [u for u in uids if u not in known]
        drop = [u for u in uids if u in known]
        return keep, drop

    def ban_accounts(self, view: RelatedView, site: str, uids: Sequence[str], rec: GroupRecord, res: SiteBan) -> None:
        if not self.live_ban:
            raise FatalStop("内部错误：禁用没开却进了禁用流程")
        page = view.page
        before = self.read_related(view)[0] or []
        uids = list(uids)
        uids, infl_now = self._drop_influencers(uids, before)
        if infl_now:
            rec.influencer_skipped = list(dict.fromkeys(list(getattr(rec, "influencer_skipped", [])) + infl_now))
        zero_now: List[str] = []
        if before:
            # 按禁用前最新读到的充值再剔一次「充值 = 0」（只减不加：判定时已剔除的不会被加回来）
            uids, zero_now = BR.split_zero_deposit(uids, before)
            for z in zero_now:
                if z not in rec.zero_skipped:
                    rec.zero_skipped.append(z)
        rec.ban_targets = list(uids)
        rec.zero_checked = True
        thr = int(self.cfg.get("count_threshold", 3))
        if before and zero_now:
            # 禁用前重读发现有账号变成了 0 充值：按「0 充值完全当不存在」重新数充过值的账号，不足 3 个就不禁
            nz = sum(1 for a in before if a.deposit is not None and a.deposit != 0)
            if nz < thr:
                try:
                    self.uncheck_all(page, view.root_sel, "", self.sel["related_row_checkbox"])
                except Exception:
                    pass
                rec.ban_targets = []
                rec.note = f"禁用前重读：剔除 0 充值后只剩 {nz} 个充过值的，不足 {thr} 个，未禁"
                return
        if not uids:
            rec.note = "没有要禁的账号（剔除 0 充值后为空），未禁"
            return
        err = self._tick_accounts(view, uids)
        if err:
            try:
                self.uncheck_all(page, view.root_sel, "", self.sel["related_row_checkbox"])
            except Exception:
                pass
            rec.note = f"禁用没做：{err}"
            return
        if not self.cfg.get("related_ban_needs_confirm", False):
            # 关联列表弹窗的批量禁用：点一下就生效、没有确认框（2026-12-08 实测）。勾选已逐个核对过，只点这一下。
            self.click_button(page.locator(view.root_sel), self.txt["ban_button_text"], allow_ban=True)
            time.sleep(1.5)
            odd = page.evaluate(JS_MARK_CONFIRM, self.sel["dialog_root"])
            if odd:
                self._cancel_confirm(page)
                self._write_log(f"ban-odd-{site_short(site)}", {"unexpected_dialog": odd})
                alarm("关联列表点批量禁用后跳出了没见过的确认框，已点取消，停下。")
                raise FatalStop("关联列表出现了没见过的确认框")
            after = self.read_related(view)[0] or []
            now_dis = {a.uid for a in after if a.disabled}
            rec.banned = sum(1 for u in uids if u in now_dis)
            en_before = sum(1 for a in before if not a.disabled)
            en_after = sum(1 for a in after if not a.disabled)
            if rec.banned != len(uids):
                rec.note = f"禁后核对：要禁 {len(uids)} 个，列表上显示禁用的只有 {rec.banned} 个（启用 {en_before}→{en_after}）"
            return
        confirm, err = self._open_ban_confirm(view)
        if not confirm:
            rec.note = f"禁用没做：{err}"
            return
        bad = self._confirm_ok(confirm, len(uids))
        if bad:
            self._cancel_confirm(page)
            self._write_log(f"ban-odd-{site_short(site)}", {"confirm": confirm, "why": bad})
            rec.note = f"禁用确认框不对（{bad}），已点取消"
            return
        c = page.locator('[data-apexban-confirm="1"]')
        btn = c.get_by_role("button", name=self.txt["ban_confirm_button"], exact=True)
        if btn.count() != 1:
            self._cancel_confirm(page)
            rec.note = "禁用确认框里确认按钮不唯一，已取消"
            return
        btn.first.click()
        try:
            c.first.wait_for(state="hidden", timeout=CONFIRM_CLOSE_WAIT_MS)
        except Exception as e:
            if is_closed_error(e):
                raise                      # 浏览器/页面被关：交给外面的浏览器自动恢复
            rec.note = f"点了禁用确认后 30 秒确认框还没关：这批不算禁成功（不知道禁没禁上），下一圈再看"
            self._stuck_confirm(page, site, res, f"组 UID {rec.trigger_uid} 禁用", ban=True)
        time.sleep(1.5)
        after = self.read_related(view)[0] or []
        now_dis = {a.uid for a in after if a.disabled}
        rec.banned = sum(1 for u in uids if u in now_dis)
        en_before = sum(1 for a in before if not a.disabled)
        en_after = sum(1 for a in after if not a.disabled)
        if rec.banned != len(uids):
            rec.note = f"禁后核对：要禁 {len(uids)} 个，列表上显示禁用的只有 {rec.banned} 个（启用 {en_before}→{en_after}）"

    # ---------------- ②：主列表里直接禁用（只在 live_ban + ban_calibrated 时真点）----------------
    def direct_candidates(self, orders: Sequence[Order], res: SiteBan) -> List[BR.DirectBan]:
        """渠道黑名单、规则②、「总代 0 / 渠道 0」三条并列的直接禁规则 -> 该直接禁的单（按 UID 去重，渠道黑名单在前）。
        缺列就记一笔异常、那条规则不跑。"""
        nu_cfg = dict(self.cfg.get("new_user_rule") or {})
        z_cfg = dict(self.cfg.get("zero_agent_channel_rule") or {})
        k_cfg = dict(self.cfg.get("kill_channel_rule") or {})
        if self.last_headers:
            if k_cfg.get("enabled", True):
                miss = missing_columns(self.last_headers, self.cfg["columns"], KILL_CHANNEL_COLUMNS)
                if miss:
                    k_cfg["enabled"] = False
                    res.notes.append(f"「渠道黑名单」规则没跑：表里找不到列 {'、'.join(miss)}")
            if nu_cfg.get("enabled", True):
                miss = missing_columns(self.last_headers, self.cfg["columns"], RULE2_COLUMNS)
                if miss:
                    nu_cfg["enabled"] = False
                    res.notes.append(f"规则②（新用户充提比）没跑：表里找不到列 {'、'.join(miss)}")
            if z_cfg.get("enabled", True):
                miss = missing_columns(self.last_headers, self.cfg["columns"], ZERO_RULE_COLUMNS)
                if miss:
                    z_cfg["enabled"] = False
                    res.notes.append(f"「总代 0 / 渠道 0」规则没跑：表里找不到列 {'、'.join(miss)}")
        pend = self.txt["pending_status"]
        # 渠道黑名单最先放（不看金额/类型，命中就禁，UID 去重时不会被别的规则盖掉）
        out = BR.site_channel_ban_candidates(orders, site_short(res.site), pend, k_cfg)
        have = {d.order.uid for d in out}
        out.extend(d for d in BR.direct_ban_candidates(orders, pend, nu_cfg) if d.order.uid not in have)
        have = {d.order.uid for d in out}
        out.extend(d for d in BR.zero_agent_channel_ban_candidates(orders, pend, z_cfg) if d.order.uid not in have)
        return out

    def direct_ban_main(self, page: Any, site: str, cands: Sequence[BR.DirectBan], res: SiteBan,
                        calibrate: bool = False) -> None:
        """勾上主列表里这些单（认 订单号+UID+金额，逐个复核规则）-> 批量禁用 -> 确认框核对 -> 确定。
        calibrate=True：只点开确认框记下来，然后点取消，不真禁。成功的从 res.direct_planned 挪到 res.direct_banned。"""
        if not calibrate and not self.live_ban:
            raise FatalStop("内部错误：禁用没开却进了直接禁用流程")
        short = site_short(site)
        pend = self.txt["pending_status"]

        def skip(msg: str) -> None:
            res.notes.append(f"直接禁用没做：{msg}")
            print(f"  [{short}] 直接禁用没做：{msg}", flush=True)

        self.assert_no_dialog(page)
        self.uncheck_all(page)
        ticked: List[BR.DirectBan] = []
        for c in list(cands)[:50]:
            raw = self.extract(page)
            if raw is None:
                return skip("读不到表格")
            idx, cur = self._find_order(raw, c.order.key)
            if idx is None or cur is None:
                res.notes.append(f"UID {c.order.uid} 该直接禁，但不在当前页（或单子已不在列表里），这圈没禁")
                continue
            if BR.is_disabled(cur.acct_status) or pend not in cur.status:
                continue
            if BR.is_influencer(cur) or cur.uid in getattr(self, "_influencer_uids", set()):
                res.notes.append(f"UID {cur.uid} 网红（用户类型或备注含「网红」），一律不动，没勾")
                continue
            again = self.direct_candidates([cur], SiteBan(site))        # 勾之前再按规则核对一遍
            if not any(a.tag == c.tag for a in again):
                res.notes.append(f"UID {c.order.uid} 勾选前复核不满足规则，没勾")
                continue
            self._row_loc(page, raw, idx).locator(self.sel["row_checkbox"]).first.click()
            ticked.append(c)
        if not ticked:
            return
        got = sorted(self.checked_order_keys(page))
        if got != sorted(c.order.key for c in ticked):
            self.uncheck_all(page)
            return skip(f"勾上的单和要禁的不一致（勾了 {len(got)} 笔，要禁 {len(ticked)} 笔）")
        self.check_fatal(page)
        self.click_button(page, self.txt["ban_button_text"], self.sel.get("btn_batch_ban", ""), allow_ban=True)
        info: Optional[Dict[str, Any]] = None
        t_end = time.time() + 5
        while time.time() < t_end:
            info = page.evaluate(JS_MARK_CONFIRM, self.sel["dialog_root"])
            if info:
                break
            time.sleep(0.3)
        if not info:
            self.uncheck_all(page)
            return skip("点了批量禁用但没弹确认框")
        bad = self._confirm_ok(info, len(ticked))
        if calibrate:
            self.calibrated_once = True
            dump = {"site": site, "kind": "main-list direct ban", "confirm": info, "check_result": bad or "OK",
                    "uids": [c.order.uid for c in ticked], "confirm_dump": page.evaluate(JS_DUMP, self._dump_cfg('[data-apexban-confirm="1"]'))}
            self._cancel_confirm(page)
            time.sleep(0.5)
            self.uncheck_all(page)
            path = self._write_log(f"ban-calib-main-{short}", dump)
            res.notes.append(f"校准：主列表点了批量禁用看确认框，然后点了取消，没有真禁（记录 {os.path.basename(path)}）")
            return
        if bad:
            self._cancel_confirm(page)
            self._write_log(f"ban-odd-main-{short}", {"confirm": info, "why": bad})
            time.sleep(0.5)
            self.uncheck_all(page)
            return skip(f"禁用确认框不对（{bad}），已点取消")
        c_loc = page.locator('[data-apexban-confirm="1"]')
        btn = c_loc.get_by_role("button", name=self.txt["ban_confirm_button"], exact=True)
        if btn.count() != 1:
            self._cancel_confirm(page)
            self.uncheck_all(page)
            return skip("禁用确认框里确认按钮不唯一，已取消")
        btn.first.click()                          # 不重复提交
        try:
            c_loc.first.wait_for(state="hidden", timeout=CONFIRM_CLOSE_WAIT_MS)
        except Exception as e:
            if is_closed_error(e):
                raise                      # 浏览器/页面被关：交给外面的浏览器自动恢复
            self._stuck_confirm(page, site, res, "主列表直接禁用", ban=True)
        time.sleep(1.5)
        # 禁后核对：重新查询，看这些 UID 的账号状态是不是「禁用」了
        self.query(page, site, res)
        orders_now, _ = self.read_stable(page)
        now_dis = {o.uid for o in orders_now if BR.is_disabled(o.acct_status)}
        for c in ticked:
            if c.order.uid in now_dis:
                res.direct_banned.append(c)
                res.direct_planned = [p for p in res.direct_planned if p.order.uid != c.order.uid]
            else:
                res.notes.append(f"UID {c.order.uid} 点了禁用确认，查询后账号状态还不是禁用（没重复提交）")

    def _stuck_confirm(self, page: Any, site: str, res: SiteBan, what: str, ban: bool) -> None:
        """点了确认后 30 秒弹框还没关：收拾页面、跳过这个站这一圈，整个脚本不停。绝不第二次点确认。"""
        short = site_short(site)
        print(f"  [{short}] 点了确认后 30 秒弹框还没关，可能后台慢；不重复提交，本圈跳过这个站，下一圈再审", flush=True)
        note = f"{what}：点了确认后 30 秒弹框还没关，确认后弹框没关，已跳过，下一圈再审"
        if note not in res.notes:
            res.notes.append(note)
        self._cleanup_after_stuck_confirm(page, site, ban)
        raise ConfirmPopupStuck("确认后弹框没关，已跳过，下一圈再审")

    def _cleanup_after_stuck_confirm(self, page: Any, site: str, ban: bool) -> None:
        """只点「取消」（绝不点确认/确定/禁用），再重新打开这个站的提现页。
        驳回弹框：只有页面上可见的弹框都是「批量拒绝」时才点取消。
        禁用确认框：只在脚本标记的那个确认框里点取消（不按 Esc，免得把别的框当成确认）。
        下一圈进站时会照常刷新、重新读表、重新判断：单还在就再审，不在就说明已经交上去了。"""
        try:
            if ban:
                c = page.locator('[data-apexban-confirm="1"]')
                if c.count():
                    b = c.first.get_by_role("button", name=self.txt["cancel_button"], exact=True)
                    if b.count() == 1:
                        b.first.click(timeout=3000)
            else:
                loc = page.locator(self.vis(self.sel["dialog_root"]))
                n = loc.count()
                titles = []
                for i in range(n):
                    titles += [t.strip() for t in loc.nth(i).locator(self.sel["dialog_title"]).all_inner_texts() if t.strip()]
                if n and titles and all(t == self.txt["title_reject"] for t in titles):
                    self._cancel_all(page)
        except Exception as e:
            if is_closed_error(e):
                raise
        self.visited.discard(site)          # 下次进这个站重新打开页面
        try:
            main = self.pages.get(site) or page
            main.goto(site_url(self.cfg, site), wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            if is_closed_error(e):
                raise
            print(f"  [{site_short(site)}] 收拾页面时重新打开没成功（{type(e).__name__}），下一圈进站时会照常重新打开", flush=True)
        if page is not self.pages.get(site):
            try:
                page.close()                # 关联列表开在脚本自己点出来的新标签页：关掉它
            except Exception:
                pass

    # ---------------- 一个站 ----------------
    def do_site(self, site: str) -> SiteBan:
        res = SiteBan(site)
        self.cur = res
        page = self.open_site(site)
        self.assert_no_dialog(page)
        self.query(page, site, res)                          # 1. 待审核 + 查询
        all_orders = self.read_all_pages(page, res)          # 只读这一次（查询 + 读表），后面不再点查询核对
        orders = all_orders[:getattr(self, "_first_page_n", len(all_orders))]   # 能点的只有第 1 页上的单
        protect = bool(self.cfg.get("protect_wanghong_and_350"))
        pend = self.txt["pending_status"]
        disabled_keys = {o.key for o in BR.reject_candidates(all_orders, pend, False)}
        # 网红最高优先级（2026-12-12）：用户类型或备注含「网红」的号一律不动；记下这些 UID，同号组里也不禁它们
        self._influencer_uids = BR.influencer_uids(all_orders)
        infl_orders = [o for o in orders if BR.is_influencer(o)]
        if infl_orders:
            res.influencer_skipped = list(dict.fromkeys(f"{o.uid}" for o in infl_orders))
            print(f"  [{site_short(site)}] 网红 {len(res.influencer_skipped)} 个号一律不动，留给人工："
                  f"{'、'.join(res.influencer_skipped)}", flush=True)

        # 2. 先驳回 本人禁用的（单遍：只用上面读到的这一份，提交一次就往下走，不再查询核对）
        if self.live_reject:
            done = self.reject_disabled(page, site, res, orders)
            if stop_requested():
                return res
            gone = {o.key for o in done}
            orders = [o for o in orders if o.key not in gone]
        else:
            res.planned_rejects = [(o.uid, o.order_no) for o in BR.reject_candidates(orders, pend, protect)]

        # 2b. 脚本一 规则②（新用户充提比）+「总代 0 / 渠道 0」：主列表里直接禁（两条并列）
        direct = self.direct_candidates(orders, res)
        res.direct_planned = list(direct)
        if direct and not stop_requested():
            if self.live_ban:
                self.direct_ban_main(page, site, direct, res)
            elif self.calibrate_ban and not self.calibrated_once:
                self.direct_ban_main(page, site, direct, res, calibrate=True)
        disabled_keys |= {d.order.key for d in direct}      # 已经要直接禁的号，不再当同号组的触发单

        # 3. 开组判断禁用
        thr = Decimal(str(self.cfg.get("count_threshold", 3)))
        covered: Dict[str, Set[str]] = {c: set() for c, _ in BR.COUNT_COLUMNS}
        seen = self.state.setdefault("groups", {})
        for o, col, cnt in BR.group_triggers([x for x in orders if x.key not in disabled_keys], thr, pend):
            if stop_requested():
                break
            k = BR.group_key(site, col, o.uid)
            if BR.should_skip_group(seen, site, col, o.uid, cnt) or self.mem_seen.get(k) == cnt:
                res.seen_skipped += 1
                continue
            if o.uid in covered[col]:
                continue
            probe = False
            if not self.related_ok:
                if self.probes_this_run >= 1 or self._probe_logs() >= int(self.cfg.get("related_probe_max_logs", 6)):
                    res.unopened += 1
                    continue
                probe = True
                self.probes_this_run += 1
            uids = self.handle_group(page, site, o, col, cnt, res, probe)
            if uids:
                covered[col].update(uids)
            self.check_fatal(page)

        # 单遍结束：不做结尾重扫，直接去下一个站；本圈漏掉的（含刚禁用账号名下的待审核单）留到下一圈
        return res


def decide_live(cfg: Dict[str, Any], args: argparse.Namespace) -> Tuple[bool, bool, bool]:
    """-> (live_once, 这一次会不会真点驳回, 这一次会不会真点禁用)。
    --once 默认永远只看；只有 config 里 live_once_with_config=true（实禁版）才让 --once 按开关走。
    --readonly 和 --calibrate-ban 永远只看。"""
    live_once = ((bool(getattr(args, "once", False)) or bool(getattr(args, "readonly", False)))
                 and bool(cfg.get("live_once_with_config"))
                 and not bool(getattr(args, "readonly", False)) and not bool(getattr(args, "calibrate_ban", False)))
    readonly = (((bool(getattr(args, "once", False)) or bool(getattr(args, "readonly", False))) and not live_once)
                or bool(getattr(args, "calibrate_ban", False)))
    live_reject = bool(cfg.get("live_reject")) and not readonly
    live_ban = bool(cfg.get("live_ban")) and bool(cfg.get("ban_calibrated")) and not readonly
    return live_once, live_reject, live_ban


def window_focus_enabled(cfg: Any) -> bool:
    """是否允许脚本把浏览器窗口拉到最前面（抢键盘鼠标焦点）。
    默认 False：绝不抢焦点。只有 config.json 里明确写 "bring_window_to_front": true 才会置顶。"""
    try:
        v = (cfg or {}).get("bring_window_to_front", False)
    except Exception:
        return False
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return v is True


def show_browser_windows(ctx: Any, cfg: Any = None) -> None:
    """默认什么都不做（不置顶、不改窗口状态、不抢键盘鼠标焦点）。
    只有 config.json 里写了 "bring_window_to_front": true 才把 Chromium 拉到前台并最大化。"""
    if not window_focus_enabled(cfg):
        return
    for page in list(getattr(ctx, "pages", []) or []):
        try:
            page.bring_to_front()
            cdp = ctx.new_cdp_session(page)
            wid = (cdp.send("Browser.getWindowForTarget") or {}).get("windowId")
            if wid is not None:
                cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
                cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "maximized"}})
        except Exception:
            pass


def set_profile_browser_zoom(user_data_dir: str, percent: float, hosts: Sequence[str] = ()) -> str:
    import math
    if not percent or abs(percent - 100) < 0.01:
        return "不缩放（100%）"
    level = math.log(percent / 100.0) / math.log(1.2)
    pref_dir = os.path.join(user_data_dir, "Default")
    os.makedirs(pref_dir, exist_ok=True)
    path = os.path.join(pref_dir, "Preferences")
    prefs: Dict[str, Any] = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                prefs = json.load(f)
        except Exception:
            return "Preferences 读不了，没设缩放"
    part = prefs.setdefault("partition", {})
    part.setdefault("default_zoom_level", {})["x"] = level
    per_host = part.setdefault("per_host_zoom_levels", {}).setdefault("x", {})
    for h in hosts:
        per_host[h] = {"zoom_level": level, "last_modified": str(int((time.time() + 11644473600) * 1e6))}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(prefs, f, ensure_ascii=False, separators=(",", ":"))
    return f"浏览器缩放设为 {percent:g}%"


def write_round_log(bot: BanBot, day: str, round_no: int, results: Sequence[SiteBan], report: str) -> str:
    data = {"day": day, "round": round_no, "report": report, "sites": [
        {"site": r.site, "skipped": r.skipped, "rejected": r.rejected, "planned_rejects": r.planned_rejects,
         "notes": r.notes, "groups": [{"trigger_uid": g.trigger_uid, "col": g.col, "count": g.count, "banned": g.banned,
                                       "note": g.note, "probe": g.probe,
                                       "decision": g.decision.__dict__ if g.decision else None} for g in r.groups]}
        for r in results]}
    return bot._write_log(f"round-{day}-{round_no}", data)


def run_one_site(bot: "BanBot", site: str) -> Tuple[SiteBan, Optional[str], str]:
    """跑一个站，把原来循环里的出错处理原样搬过来。
    返回 (结果, 要整个停下的原因或 None, 种类)：种类 ok / no_table / closed / skip / fatal。"""
    closed = False
    try:
        res = bot.do_site(site)
        kind = "ok"
    except ConfirmPopupStuck as e:
        cur = getattr(bot, "cur", None)
        res = cur if (cur is not None and cur.site == site) else SiteBan(site)
        if not any("确认后弹框没关" in str(n) for n in res.notes):
            res.notes.append("确认后弹框没关，已跳过，下一圈再审")
        print(f"  跳过这个站剩下的，去下一个站：{e}", flush=True)
        kind = "skip"
    except SiteSkip as e:
        cur = getattr(bot, "cur", None)
        res = cur if (cur is not None and cur.site == site) else SiteBan(site)
        res.skipped = str(e) if not (res.rejected or res.groups) else None
        if res.skipped is None:
            res.notes.append(f"中途跳过：{e}")
        print(f"  跳过：{e}", flush=True)
        kind = "no_table" if NO_TABLE_TEXT in str(e) else "skip"
    except FatalStop as e:
        cur = getattr(bot, "cur", None)
        res = cur if (cur is not None and cur.site == site) else SiteBan(site)
        res.notes.append(f"出错后整个脚本停下：{e}")
        return res, str(e), "fatal"
    except Exception as e:
        if type(e).__module__.startswith("playwright"):
            res = SiteBan(site, skipped=f"页面操作出错 {type(e).__name__}: {str(e)[:120]}")
            print(f"  跳过：{res.skipped}", flush=True)
            closed = is_closed_error(e)
            kind = "skip"
        else:
            raise
    cur = getattr(bot, "cur", None)
    rec = cur if (cur is not None and cur.site == site) else res
    acted = bool(rec.rejected or rec.groups or getattr(rec, "direct_banned", None)
                 or res.rejected or res.groups or getattr(res, "direct_banned", None))   # 这个站这圈已经驳回/禁过
    if kind != "no_table":
        texts = [res.skipped or ""] + [str(n) for n in (getattr(res, "notes", None) or [])]
        if any(NO_TABLE_TEXT in t for t in texts):
            kind = "no_table"
    if not closed:
        texts = [res.skipped or ""] + [str(n) for n in (getattr(res, "notes", None) or [])]
        closed = any(text_says_closed(t) for t in texts)
    if not closed and kind != "ok" and not acted:
        # 被关掉的错误可能在里面被吞掉、变成别的跳过原因：直接看看浏览器/这个站的标签页还在不在。
        # 这个站已经禁过/驳回过的，不再重试，免得重复操作。
        if not browser_alive(bot.ctx):
            closed = True
        else:
            pg = bot.pages.get(site)
            if pg is not None and not page_alive(pg):
                closed = True
    if closed:
        kind = "skip" if acted else "closed"     # 已经驳回/禁过的站不重试，下一圈再来
    return res, None, kind


# ---------------------------------------------------------------------------
# 浏览器自动恢复（20261209h）：浏览器/窗口被关掉后自动重新打开，不再一直空转
# 只处理「出错之后怎么办」，不改任何禁用/驳回规则、阈值和点哪些按钮。
# ---------------------------------------------------------------------------
NO_TABLE_TEXT = "没有看到提现订单表格"
NO_TABLE_STREAK_LIMIT = 5          # 连续这么多个站都「没有看到提现订单表格」→ 当作浏览器坏了/掉登录，重开一次
RELAUNCH_ATTEMPTS = 3              # 重新打开浏览器最多试几次
RELAUNCH_RETRY_WAIT_S = 3.0
RESTART_DEFAULT_EVERY_ROUNDS = 5   # 圈间自动重启浏览器：默认每审完 5 圈重启一次（config 里 browser_restart_every_rounds，0=关闭）
RESTART_SETTLE_S = 1.5             # 关掉旧浏览器后等一下，让它的进程和资料夹锁释放干净再重开


def is_closed_error(e: BaseException) -> bool:
    """是不是「页面/浏览器/窗口被关掉了」这类错误。"""
    if type(e).__name__ == "TargetClosedError":
        return True
    msg = str(e)
    return ("has been closed" in msg or "Target closed" in msg
            or "Failed to open a new tab" in msg or "Browser closed" in msg)


def text_says_closed(text: Any) -> bool:
    t = str(text or "")
    return ("TargetClosedError" in t or "has been closed" in t or "Target closed" in t
            or "Failed to open a new tab" in t)


def browser_alive(ctx: Any) -> bool:
    """浏览器（持久窗口）还活着吗。注意：浏览器进程被杀时 page.is_closed() 和 browser.is_connected()
    都可能还是「正常」，但 ctx.pages 会变成空的；所以再用一次很轻的 evaluate 探一下。"""
    if ctx is None:
        return False
    try:
        b = getattr(ctx, "browser", None)
        if b is not None and not b.is_connected():
            return False
    except Exception as e:
        if is_closed_error(e):
            return False
    try:
        pages = list(ctx.pages)
    except Exception:
        return False
    if not pages:
        return False
    for pg in pages:
        try:
            if pg.is_closed():
                continue
            pg.evaluate("1")
            return True
        except Exception as e:
            if is_closed_error(e):
                continue
            return True                      # 别的错误（比如正在跳转），不当成浏览器死了
    return False


def page_alive(page: Any) -> bool:
    if page is None:
        return False
    try:
        if page.is_closed():
            return False
        page.evaluate("1")
        return True
    except Exception as e:
        return not is_closed_error(e)


def remove_stale_profile_locks(udd: str) -> List[str]:
    """只删「已经没有进程在用」的 SingletonLock/Socket/Cookie。有浏览器在用这个资料夹就不删。"""
    removed: List[str] = []
    lock = os.path.join(udd, "SingletonLock")
    if not os.path.lexists(lock):
        return removed
    try:
        target = os.readlink(lock)
    except OSError:
        return removed
    m = re.search(r"-(\d+)$", target)
    host = target[:m.start()] if m else ""
    if m and (not host or host == os.uname().nodename):
        try:
            os.kill(int(m.group(1)), 0)
            return removed                   # 那个进程还在，锁不是旧的
        except ProcessLookupError:
            pass
        except PermissionError:
            return removed
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        path = os.path.join(udd, name)
        try:
            if os.path.lexists(path):
                os.remove(path)
                removed.append(name)
        except OSError:
            pass
    return removed


def restart_every_rounds(cfg: Dict[str, Any]) -> int:
    """config 里 browser_restart_every_rounds：每审完几圈在圈与圈之间重启一次浏览器释放内存。
    没写 = 默认 5；写 0（或负数）= 关闭；写得看不懂 = 按默认 5。"""
    v = cfg.get("browser_restart_every_rounds", RESTART_DEFAULT_EVERY_ROUNDS)
    if v is None or isinstance(v, bool):
        return RESTART_DEFAULT_EVERY_ROUNDS
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return RESTART_DEFAULT_EVERY_ROUNDS
    return max(0, n)


def need_scheduled_restart(rounds_since_restart: int, every_rounds: int, will_continue: bool, stop_now: bool = False) -> bool:
    """这一圈全部审完之后，要不要在下一圈开始前重启浏览器：
    设置了圈数（>0）、已经连续审满这么多圈、而且还要继续下一圈、没收到停止信号，才重启。"""
    return bool(every_rounds and every_rounds > 0 and rounds_since_restart >= every_rounds
                and will_continue and not stop_now)


class BrowserKeeper:
    """记住怎么开浏览器；浏览器被关掉时用同样的设置、同一个资料夹重新打开。"""

    def __init__(self, p: Any, cfg: Dict[str, Any], sites: Sequence[str], bot: Optional["BanBot"] = None):
        self.p = p
        self.cfg = cfg
        self.sites = list(sites)
        self.bot = bot
        self.relaunches = 0
        self.restarts = 0                # 圈间定时重启过几次

    def launch(self) -> Any:
        kwargs: Dict[str, Any] = dict(headless=False, no_viewport=True, args=["--start-maximized"])
        if self.cfg.get("browser_channel"):
            kwargs["channel"] = self.cfg["browser_channel"]
        udd = os.path.join(HERE, self.cfg["user_data_dir"])
        print("缩放：" + set_profile_browser_zoom(udd, float(self.cfg.get("browser_zoom_percent", 100) or 100),
                                              [site_host(self.cfg, x) for x in self.sites]), flush=True)
        return self.p.chromium.launch_persistent_context(udd, **kwargs)

    def _drop_dead_site_page(self, site: str) -> None:
        """浏览器还活着，只是这个站的标签页被关了：丢掉这个站记下的标签页，下次给它开一个新标签页。"""
        bot = self.bot
        if bot is None:
            return
        bot.pages.pop(site, None)
        bot.visited.discard(site)

    def relaunch(self, site: Optional[str] = None, allow_drop_tab: bool = True, quiet_alive: bool = False) -> bool:
        """浏览器死了就整个重开；浏览器还活着只是这个站的标签页没了，就只换这个站的标签页。返回是否处理了。
        quiet_alive=True：浏览器还活着时什么都不动、不打印（连续看不到表格的保险用）。"""
        bot = self.bot
        old = bot.ctx if bot is not None else None
        if browser_alive(old):
            if quiet_alive:
                return False
            if site is not None and allow_drop_tab:
                self._drop_dead_site_page(site)
                print("  这个站的标签页被关掉了（浏览器还在），已给它开新标签页重试", flush=True)
                return True
            return False
        udd = os.path.join(HERE, self.cfg["user_data_dir"])
        try:
            if old is not None:
                old.close()
        except Exception:
            pass
        last_err: Optional[BaseException] = None
        for attempt in range(RELAUNCH_ATTEMPTS):
            try:
                ctx = self.launch()
            except Exception as e:
                last_err = e
                removed = remove_stale_profile_locks(udd)
                if removed:
                    print(f"  清掉了没人用的旧锁：{'、'.join(removed)}", flush=True)
                if attempt + 1 < RELAUNCH_ATTEMPTS:
                    time.sleep(RELAUNCH_RETRY_WAIT_S)
                continue
            show_browser_windows(ctx, self.cfg)
            if bot is not None:
                bot.ctx = ctx
                bot.pages.clear()
                bot.visited.clear()
            self.relaunches += 1
            print("浏览器被关掉了，已自动重新打开", flush=True)
            return True
        print(f"浏览器被关掉了，但自动重新打开失败（试了 {RELAUNCH_ATTEMPTS} 次）："
              f"{type(last_err).__name__}: {str(last_err)[:120]}。下一圈再试。", flush=True)
        return False


    def scheduled_restart(self, round_no: int) -> bool:
        """圈间定时重启：一整圈全部审完、下一圈还没开始时，关掉旧浏览器再用同一个 browser-profile 重新打开。
        登录保存在 browser-profile 里，不会掉；旧浏览器的内存整个释放。
        关旧浏览器出错只记一句、继续；重开失败不退出，浏览器标记成已关，下一圈开头会走「浏览器被关掉」的自动重开。"""
        bot = self.bot
        old = bot.ctx if bot is not None else None
        udd = os.path.join(HERE, self.cfg["user_data_dir"])
        print(f"已完成第 {round_no} 圈，按设置自动重启浏览器释放内存...", flush=True)
        if bot is not None:
            bot.pages.clear()
            bot.visited.clear()
        try:
            if old is not None:
                old.close()
        except Exception as e:
            print(f"  关闭旧浏览器时出错（已忽略，继续重开）：{type(e).__name__}: {str(e)[:100]}", flush=True)
        time.sleep(RESTART_SETTLE_S)
        last_err: Optional[BaseException] = None
        for attempt in range(RELAUNCH_ATTEMPTS):
            try:
                ctx = self.launch()
            except Exception as e:
                last_err = e
                removed = remove_stale_profile_locks(udd)
                if removed:
                    print(f"  清掉了没人用的旧锁：{'、'.join(removed)}", flush=True)
                if attempt + 1 < RELAUNCH_ATTEMPTS:
                    time.sleep(RELAUNCH_RETRY_WAIT_S)
                continue
            show_browser_windows(ctx, self.cfg)
            if bot is not None:
                bot.ctx = ctx
                bot.pages.clear()
                bot.visited.clear()
            self.restarts += 1
            print("浏览器重启完成，继续下一圈。", flush=True)
            return True
        print(f"浏览器重启失败（试了 {RELAUNCH_ATTEMPTS} 次）：{type(last_err).__name__}: {str(last_err)[:120]}。"
              f"下一圈开头会按「浏览器被关掉」再自动重开。", flush=True)
        return False


class NoTableWatch:
    """连续多个站都「没有看到提现订单表格」的保险：到 5 个就重开一次浏览器；重开后还是看不到就提示可能掉登录。"""

    def __init__(self, limit: int = NO_TABLE_STREAK_LIMIT):
        self.limit = limit
        self.streak = 0
        self.relaunched = False          # 这一段连续看不到表格里，已经重开过一次

    def site_ok(self) -> None:
        self.streak = 0
        self.relaunched = False

    def no_table(self) -> str:
        """返回 'relaunch'（该重开）、'warn'（重开后仍看不到，提示一次）、''（什么都不做）。"""
        self.streak += 1
        if self.streak < self.limit:
            return ""
        self.streak = 0
        if not self.relaunched:
            self.relaunched = True
            return "relaunch"
        return "warn"


def run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    sites, bad = load_sites(cfg)
    if bad:
        print("sites.txt 里这些行看不懂，跳过：" + "；".join(bad))
    if args.sites:
        sites = [s for s in args.sites.split(",") if s in sites]
    if not sites:
        print("sites.txt 里没有要跑的站。")
        ask("按回车退出：")
        return 1
    live_once, live_reject, live_ban = decide_live(cfg, args)
    tz = make_tz(cfg["timezone"])
    state_path = os.path.join(HERE, cfg["state_file"])
    state = load_json(state_path)

    print("站点（按顺序）：" + " → ".join(site_short(s) for s in sites))
    print(f"驳回：{'真点' if live_reject else '只看'}；禁用：{'真点' if live_ban else '只看'}；"
          f"关联列表：{'已校准' if cfg.get('related_read_calibrated') else '未校准（每次最多点开 1 个记结构）'}"
          + ("；实禁版：--once 跑一圈会真驳回+真禁符合规则的" if (live_ban or live_reject) and live_once else "")
          + ("；本次是「批量禁用」弹窗校准：点开后只点取消" if args.calibrate_ban else ""), flush=True)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        keeper = BrowserKeeper(p, cfg, sites)
        ctx = keeper.launch()
        show_browser_windows(ctx, cfg)
        bot = BanBot(cfg, ctx, live_reject, live_ban, calibrate_ban=args.calibrate_ban, state=state)
        keeper.bot = bot
        watch = NoTableWatch()
        rounds_done = 0
        restart_every = restart_every_rounds(cfg)
        rounds_since_restart = 0
        seen_relaunches = 0
        try:
            while True:
                now = datetime.now(tz)
                today = now.strftime("%Y-%m-%d")
                st = load_json(state_path)
                round_no = next_round_number(st, today)
                bot.state["date"], bot.state["round"] = today, round_no
                save_json(state_path, bot.state)
                print(f"\n===== 第{round_no}圈开始 {now:%H:%M:%S}（亚美尼亚时间）=====", flush=True)
                if not args.once and not args.calibrate_ban:
                    sites, bad = load_sites(cfg)          # 每圈重新读 sites.txt
                    if args.sites:
                        sites = [s for s in args.sites.split(",") if s in sites]
                results: List[SiteBan] = []
                fatal: Optional[str] = None
                for site in sites:
                    if stop_requested():
                        break
                    print(f"-- {site_short(site)} ...", flush=True)
                    res, fatal, kind = run_one_site(bot, site)
                    if fatal is None and kind == "closed":
                        # 浏览器/标签页被关掉了：重新打开后，这个站再试一次
                        if keeper.relaunch(site):
                            print(f"-- {site_short(site)} 重新打开后再试一次 ...", flush=True)
                            res, fatal, kind = run_one_site(bot, site)
                    if fatal is None:
                        if kind == "no_table":
                            act = watch.no_table()
                            if act == "relaunch":
                                print(f"  连续 {watch.limit} 个站都「{NO_TABLE_TEXT}」，当作浏览器坏了或掉登录，重新打开一次浏览器", flush=True)
                                if keeper.relaunch(site, quiet_alive=True) and browser_alive(bot.ctx):
                                    print(f"-- {site_short(site)} 重新打开后再试一次 ...", flush=True)
                                    res, fatal, kind = run_one_site(bot, site)
                                    if fatal is None and kind == "ok":
                                        watch.site_ok()
                                    elif fatal is None:
                                        print("浏览器恢复后仍看不到表格，可能掉登录", flush=True)
                                else:
                                    print("浏览器恢复后仍看不到表格，可能掉登录", flush=True)
                            elif act == "warn":
                                print("浏览器恢复后仍看不到表格，可能掉登录", flush=True)
                        elif kind == "ok":
                            watch.site_ok()
                    results.append(res)
                    if fatal is not None:
                        break
                    if args.calibrate_ban and bot.calibrated_once:
                        break
                end = datetime.now(tz)
                rounds_done += 1
                will_continue = (not fatal and not args.once and not args.calibrate_ban and not stop_requested()
                                 and not (args.max_rounds and rounds_done >= args.max_rounds))
                extra = []
                if args.calibrate_ban and not bot.calibrated_once:
                    extra.append("这圈没有碰到该禁用的组，批量禁用弹窗还没校准")
                report = format_report(round_no, now, end, results, live_reject, live_ban, will_continue, extra)
                print("\n" + report, flush=True)
                print("日志：", write_round_log(bot, today, round_no, results, report))
                print("桌面报告：", append_report_txt(resolve_report_txt_path(cfg), report), flush=True)
                save_json(state_path, bot.state)
                if fatal:
                    alarm(f"已停止：{fatal}。浏览器保持打开，请手动检查。")
                    ask("检查好后按回车退出（会关闭浏览器）：")
                    return 2
                if not will_continue:
                    if stop_requested():
                        print("收到停止（stop.txt），退出。")
                        return 0
                    ask("按回车退出（会关闭浏览器）：")
                    return 0
                if keeper.relaunches != seen_relaunches:     # 这一圈里浏览器因为被关已经重开过：内存已清，重新数
                    seen_relaunches = keeper.relaunches
                    rounds_since_restart = 0
                else:
                    rounds_since_restart += 1
                if need_scheduled_restart(rounds_since_restart, restart_every, will_continue, stop_requested()):
                    if keeper.scheduled_restart(round_no):
                        rounds_since_restart = 0
                    else:
                        rounds_since_restart = restart_every - 1     # 没重开成功：下一圈结束再试
                    seen_relaunches = keeper.relaunches
                time.sleep(max(0, float(cfg.get("round_delay_s", 5))))
        except KeyboardInterrupt:
            print("\n手动停止。")
            return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="APEX 同号禁用（默认只看）")
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--once", action="store_true", help="跑一圈就停（默认只看；实禁版 config 里 live_once_with_config=true 时按开关实驳回/实禁）")
    ap.add_argument("--loop", action="store_true", help="一直循环（驳回/禁用按 config 开关）")
    ap.add_argument("--readonly", action="store_true", help="强制只看：不管 config 开关，绝不驳回、绝不禁用")
    ap.add_argument("--calibrate-ban", action="store_true", help="批量禁用弹窗校准：找到第一组该禁的，点批量禁用看弹窗，再点取消")
    ap.add_argument("--max-rounds", type=int, default=0)
    ap.add_argument("--sites", default="", help="只跑这几个站（逗号分隔，必须在 sites.txt 里）")
    ap.add_argument("--check-config", action="store_true", help="只检查配置和 sites.txt，不开浏览器")
    args = ap.parse_args(argv)
    try:
        return _main(args)
    except ConfigMissing as e:
        print(str(e))
        print("脚本已停止，没有做任何操作。")
        return 2


def _main(args: argparse.Namespace) -> int:
    if args.check_config:
        cfg = load_config(args.config)
        sites, bad = load_sites(cfg)
        print("配置 OK。")
        print(f"驳回={'开' if cfg.get('live_reject') else '关'} 禁用={'开' if cfg.get('live_ban') and cfg.get('ban_calibrated') else '关'} "
              f"关联列表校准={'是' if cfg.get('related_read_calibrated') else '否'}")
        nu = cfg.get("new_user_rule") or {}
        print(f"规则②（新用户充提比直接禁）={'开' if nu.get('enabled', True) else '关'}；集合 {nu.get('amounts')}；"
              f"今日充值次数={nu.get('today_count')}；总提现 ≥ 总充值×{nu.get('ratio')}")
        zr = cfg.get("zero_agent_channel_rule") or {}
        print(f"「总代 0 / 渠道 0」直接禁={'开' if zr.get('enabled', True) else '关'}；集合 {zr.get('amounts')}")
        kr = cfg.get("kill_channel_rule") or {}
        print(f"「渠道黑名单」立即禁用+驳回{kr.get('reject_multiplier', 2.0)}倍={'开' if kr.get('enabled', True) else '关'}；名单 {BR.kill_channel_map(kr)}")
        print(f"时间筛选 {cfg.get('date_filter_labels', ['创建时间'])} 要设成当日；日期来源 {cfg.get('date_source', 'local')}"
              f"（local=本机本地日期；utc_offset=UTC{float(cfg.get('platform_utc_offset_hours', 0)):+g}）；今天 {today_by_cfg(cfg)}")
        print(f"站点数 {len(sites)}")
        for s in sites:
            print("  ", site_url(cfg, s))
        for b in bad:
            print("  看不懂：", b)
        return 0
    if not (args.once or args.loop or args.calibrate_ban):
        args.once = True
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
