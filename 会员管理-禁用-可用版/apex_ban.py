# -*- coding: utf-8 -*-
"""
apex_ban.py —— 脚本二：APEX 7x「会员管理 → IP和设备」页 同号禁用。Python + Playwright，自己的浏览器配置，
可以和脚本一（提现订单页）、审核脚本同时开着，互不影响。

规则（2026-12-08 定稿，细节在 ban_rules.py）：
  * 注册时间筛 当天~当天（巴西站，页面显示 UTC-3：date_source=utc_offset + platform_utc_offset_hours=-3；local=本机日期），每页 100；
    点查询后必须确认筛选真生效（框里=当天 + 接口请求带当天），没确认就跳过这个标签、不读不禁。
  * 四个标签挨个看：同注册IP / 同设备 / 同手机号 / 同CPF。某一项数量 >= 3（正好 3 也查）-> 点开该组「查看用户」。
  * 组内充值金额完全一致，或 最高-最低 <= 50（含 50）-> 把组里「启用」的账号整组全禁。
  * 保护：单个账号充值 >= 500（含 500）不禁，列进报表（config 里 protect_mode 可改成整组保护）。
  * 差值 > 50、或金额空/暂无数据 -> 只记录；差值 50~120 的区间组在播报里写出来，红字。
  * 差值按全组算（已禁用的也算）。播报用完整 UID（读不到完整的会注明）。
  * 网红最高优先级（2026-12-12）：「查看用户」列表里 用户类型 或 备注（可选列）含「网红」的账号一律不禁、跳过，
    日志和报告里写明。
  永远不点：通过、没收、封号、解封、重置、启用。其他弹窗一律取消。

安全开关（config.json）：
  live_ban=false 或 ban_calibrated=false -> 不点 禁用（默认只看）。
  related_read_calibrated=false -> 关联列表还没对过：每次运行最多点开 1 个，记下页面结构到 logs\，然后关掉。
  --once（只看一圈）永远是只看。--calibrate-ban：点开批量禁用的确认框记下来再点取消，不真禁。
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
from urllib.parse import unquote_plus, urlparse

import ban_rules as BR
from ban_rules import Account, GroupDecision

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


class HeaderError(SiteSkip):
    pass


class FilterNotApplied(SiteSkip):
    """注册时间筛选没能确认生效：这个标签这圈跳过（不读列表、不禁号）。"""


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
    """弹窗用户列表接口（/api/member/getUserList）返回 JSON -> 里面的完整 user_id 列表。"""
    out: List[str] = []
    try:
        lst = (body or {}).get("data", {}).get("list") or []
    except AttributeError:
        return out
    for it in lst:
        if isinstance(it, dict):
            v = str(it.get("user_id") or it.get("uid") or it.get("id") or "").strip()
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


def resolve_row_uid(r: Dict[str, Any], uid_col: int, pool: Iterable[str], targets: Sequence[str] = ()) -> str:
    """勾选/核对阶段读一行的 UID，用的规则和「读关联列表判断」阶段(read_related)完全一样：
    先取页面里的完整 UID 候选(uid_info)，还是缩写就用接口抓到的完整 UID 池还原；
    池里没有时，再看要禁的完整 UID 里「前后缀对得上缩写」的且只有一个，才算它。对不上/不唯一 -> 保持缩写原样（不会被当成任何人）。"""
    u = row_uid(r, uid_col)
    if not uid_is_abbreviated(u):
        return u
    pool = list(pool)
    u2 = resolve_uid_from_pool(u, pool)
    if not uid_is_abbreviated(u2):
        return u2
    hits = {t for t in targets if uid_matches_shown(t, u)}
    return next(iter(hits)) if len(hits) == 1 else u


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


RELATED_REQUIRED = ("uid", "deposit", "acct_status")
# 网红保护用的可选列：列表里有就读，没有不影响运行
RELATED_OPTIONAL = ("user_type", "remark")
DEFAULT_OPTIONAL_ALIASES: Dict[str, List[str]] = {"user_type": ["用户类型"], "remark": ["备注"]}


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
            if len(idxs) > 1 and logical in RELATED_OPTIONAL and logical not in required:
                break                    # 可选列重名：当作没找到，不让整组因此读不成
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
# ---------------------------------------------------------------------------
# 「IP和设备」页：组行、记录、汇报
# ---------------------------------------------------------------------------
IPDEVICE_PATH_PART = "ipDevice"
RED_MARK = "【红】"                 # 汇报里要用户看的行，纯文本里用这个标记，控制台和 html 里显示红色
GROUP_REQUIRED = ("key", "count")


def tab_columns_cfg(cfg: Dict[str, Any], tab: str) -> Dict[str, Any]:
    t = (cfg.get("tabs") or {}).get(tab) or {}
    return {"key": t.get("key") or [], "count": t.get("count") or [], "update_time": t.get("update_time") or [],
            "_update_time_filter": str(t.get("date_filter") or "register_time").strip().lower() == "update_time"}


def tab_filter_mode(cfg: Dict[str, Any], tab: str) -> str:
    """这个标签按什么筛当天：register_time（页面上的注册时间起止框）或 update_time（列表「更新数据时间」列，客户端逐行筛）。"""
    t = (cfg.get("tabs") or {}).get(tab) or {}
    return str(t.get("date_filter") or "register_time").strip().lower()


def update_time_page_all_older(rows: Sequence[BR.GroupRow], today: str) -> bool:
    """同CPF（update_time 模式）翻页提前停的判断：这一页【至少有一行组】，并且【每一行组】的「更新数据时间」
    都能读出日期、而且日期都早于当天（< 当天）-> True，可以不再往后翻（列表按更新数据时间从新到旧排，后面只会更旧）。
    以下任一情况 -> False（不提前停，照原逻辑继续翻页）：
      * 这一页没有组行（空页，不能据此判断后面的页）；
      * 任何一行「更新数据时间」读不出日期（None）——读不出不等于非当天，不能误判漏禁；
      * 任何一行是当天；
      * 任何一行日期比当天还新（比如时区/时钟问题）：它在更旧的行前面出现，说明排序不一定严格，不据此停。
    """
    if not rows:
        return False
    for r in rows:
        if BR.update_time_is_today(r.update_time_raw, today) is not False:   # None=读不出，True=当天
            return False
        if BR.extract_date(r.update_time_raw) >= today:                    # 比当天还新
            return False
    return True


def parse_group_rows(headers: Sequence[str], raw_rows: Sequence[Sequence[str]], tab_cfg: Dict[str, Any], tab: str) -> List[BR.GroupRow]:
    """某个标签的表格 -> 组行（组的 IP/设备号/手机号/CPF + 数量）。表头对不上 -> HeaderError。"""
    use_upd = bool(tab_cfg.get("_update_time_filter"))
    cmap = build_column_map(headers, tab_cfg, GROUP_REQUIRED, ("update_time",) if use_upd else ())
    out: List[BR.GroupRow] = []
    for _, cells in _data_rows(headers, raw_rows):
        key = re.sub(r"\s+", "", cells[cmap["key"]]) if cmap["key"] < len(cells) else ""
        cnt = BR.parse_number(cells[cmap["count"]]) if cmap["count"] < len(cells) else None
        upd = ""
        if "update_time" in cmap and cmap["update_time"] < len(cells):
            upd = cells[cmap["update_time"]].strip()
        out.append(BR.GroupRow(tab=tab, key=key, count=cnt, update_time_raw=upd))
    # dom_index 按数据行顺序补回（_data_rows 过滤掉了展开行，所以这里再对一遍原始下标）
    for gr, (i, _c) in zip(out, _data_rows(headers, raw_rows)):
        gr.dom_index = i
    return out


@dataclass
class GroupRecord:
    site: str
    tab: str
    key: str
    count: int
    decision: Optional[GroupDecision] = None
    uids: List[str] = field(default_factory=list)       # 这一组里所有账号的 UID（尽量完整）
    banned: int = 0                 # 真禁成功的个数（禁后核对过）
    en_before: int = -1             # 禁前 列表里 启用 / 禁用 的个数（-1=没做过禁用流程）
    dis_before: int = -1
    en_after: int = -1              # 禁后 重新读列表得到的 启用 / 禁用 个数
    dis_after: int = -1
    note: str = ""                  # 异常/说明
    probe: bool = False             # 校准时点开的（只记结构）
    zero_skipped: List[str] = field(default_factory=list)   # 要禁的里因「充值 = 0」剔除、没禁的 UID
    zero_checked: bool = False      # 禁用流程里按最新读到的充值核对过 0 充值剔除
    ban_targets: List[str] = field(default_factory=list)    # 剔除 0 充值后真正去勾选/禁用的 UID
    influencer_skipped: List[str] = field(default_factory=list)   # 要禁的里因「网红」剔除、没禁的 UID

    @property
    def trigger_uid(self) -> str:   # 给校准日志用：这一组的 IP/设备/手机号/CPF
        return self.key

    @property
    def col(self) -> str:
        return self.tab

    @property
    def would_ban(self) -> int:
        if not (self.decision and self.decision.action == BR.BAN):
            return 0
        return (len(self.ban_targets) if self.zero_checked or self.zero_skipped or self.influencer_skipped
                else len(self.decision.to_ban))


@dataclass
class SiteBan:
    site: str
    skipped: Optional[str] = None
    groups: List[GroupRecord] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    seen_skipped: int = 0           # 之前看过、没变的组
    unopened: int = 0               # 关联列表还没校准，这圈没打开的组
    platform_date: str = ""         # 这一圈筛的平台日期

    @property
    def banned(self) -> int:
        return sum(g.banned for g in self.groups)


def report_abbreviated_uids(r: "SiteBan") -> Set[str]:
    uids: List[str] = []
    for g in r.groups:
        uids += g.uids
        if g.decision is not None:
            uids += list(g.decision.to_ban) + [u for u, _ in g.decision.protected]
    return {u for u in uids if u and uid_is_abbreviated(u)}


def _amounts_text(d: GroupDecision) -> str:
    return "、".join(BR.fmt_dec(a) for a in d.amounts)


def _group_head(name: str, g: GroupRecord) -> str:
    return f"{name} {BR.tab_label(g.tab)}「{g.key}」{g.count} 个"


def _zero_text(d: "BR.GroupDecision") -> str:
    return f"因 0 充值剔除 {len(d.zero_excluded)} 个（UID {'、'.join(d.zero_excluded)}）"


def format_report(round_no: int, start: datetime, end: datetime, results: Sequence[SiteBan],
                  live_ban: bool, next_started: bool, extra: Sequence[str] = (), cfg: Optional[Dict[str, Any]] = None) -> str:
    cfg = cfg or {}
    dl = Decimal(str(cfg.get("diff_limit", 50)))
    pmin = Decimal(str(cfg.get("protect_min", 500)))
    L = [f"第{round_no}圈：{start:%H:%M}–{end:%H:%M}（亚美尼亚时间）"]
    dates = sorted({r.platform_date for r in results if r.platform_date})
    if dates:
        L.append(f"平台日期（注册时间筛的）：{'、'.join(dates)}")
    if not live_ban:
        L.append("【只看模式：禁用没有真点，下面「该禁」的是按规则该做的】")
    tb = 0
    for r in results:
        name = site_short(r.site)
        if r.skipped:
            L.append(f"- {name}：这圈跳过（{r.skipped}）")
            continue
        tb += r.banned
        line = f"- {name}：禁了 {r.banned} 个号"
        if not live_ban:
            wb = sum(g.would_ban for g in r.groups)
            if wb:
                line += f"（只看：该禁 {wb} 个号）"
        L.append(line)
    L.append(f"合计：禁了 {tb} 个号。")

    ban_lines, prot_lines, range_lines, far, empty, odd, zero_lines = [], [], [], 0, [], [], []
    for r in results:
        name = site_short(r.site)
        for g in r.groups:
            d = g.decision
            head = _group_head(name, g)
            tag = "（校准试读）" if g.probe else ""
            if d is None:
                odd.append(f"{head}：{g.note or '关联列表没读成'}")
                continue
            if d.action == BR.BAN:
                if g.banned or live_ban:
                    tail = f"新禁 {g.banned} 个（{d.already_disabled} 个原来就禁用）"
                    if g.en_before >= 0 and g.en_after >= 0:
                        tail += f"，禁前 启用 {g.en_before}/禁用 {g.dis_before}，禁后核对 启用 {g.en_after}/禁用 {g.dis_after}"
                else:
                    tail = f"该禁 {len(d.to_ban)} 个，没点（{d.already_disabled} 个原来就禁用）"
                if d.zero_excluded:
                    tail += f"，{_zero_text(d)}后剩 {d.nonzero_count} 个充过值的，按这 {d.nonzero_count} 个判定"
                ban_lines.append(f"- {head}{tag}：全组充值 {_amounts_text(d)}，差值 {BR.fmt_dec(d.diff)}，{tail}；UID {'、'.join(d.to_ban)}"
                                 + (f"；{g.note}" if g.note else ""))
            if g.influencer_skipped:
                odd.append(f"{head}{tag}：网红 {len(g.influencer_skipped)} 个不禁，跳过：{'、'.join(g.influencer_skipped)}")
            if d.protected:
                for u, a in d.protected:
                    prot_lines.append(f"{RED_MARK}- {head}{tag}：UID {u} 充值 {BR.fmt_dec(a)} ≥ {BR.fmt_dec(pmin)}，保护没禁")
            if d.action == BR.PROTECTED and not d.protected:
                prot_lines.append(f"{RED_MARK}- {head}{tag}：{d.reason}")
            elif d.action == BR.RANGE:
                range_lines.append(f"{RED_MARK}- {head}{tag}：全组充值 {_amounts_text(d)}，差值 {BR.fmt_dec(d.diff)}（> {BR.fmt_dec(dl)}），"
                                   f"没禁；UID {'、'.join(g.uids)}")
            elif d.action == BR.TOO_FAR:
                far += 1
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
    if ban_lines:
        L.append("禁用：")
        L.extend(ban_lines)
    if prot_lines:
        L.append(f"{RED_MARK}保护没禁（单个账号充值 ≥ {BR.fmt_dec(pmin)}，请你看）：")
        L.extend(prot_lines)
    if range_lines:
        L.append(f"{RED_MARK}区间组（差值 {BR.fmt_dec(dl)}~{cfg.get('range_report_max', 120)}，只记录没禁，请你看）：")
        L.extend(range_lines)
    if far:
        L.append(f"差值更大的组（> {cfg.get('range_report_max', 120)}）：{far} 组，只记录。")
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
            odd.append(f"{name}：{r.seen_skipped} 组之前查过、数量没变，跳过")
    odd.extend(extra)
    L.append("异常：" + ("；".join(odd) + "。" if odd else "无。"))
    if next_started:
        L.append("")
        L.append(f"第{round_no + 1}圈已经开始了。")
    return "\n".join(L)


def report_to_console(report: str) -> str:
    """控制台：红字行用 ANSI 红色。"""
    out = []
    for ln in report.split("\n"):
        out.append(f"\x1b[31m{ln}\x1b[0m" if ln.startswith(RED_MARK) or RED_MARK in ln[:2] else ln)
    return "\n".join(out)


def report_to_html(report: str) -> str:
    import html as _h
    rows = []
    for ln in report.split("\n"):
        t = _h.escape(ln.replace(RED_MARK, "", 1) if ln.startswith(RED_MARK) else ln)
        rows.append(f'<div style="color:#d00;font-weight:bold">{t}</div>' if ln.startswith(RED_MARK) else f"<div>{t or '&nbsp;'}</div>")
    return '<div style="font-family:Consolas,monospace;margin-bottom:24px;border-bottom:1px solid #999">' + "\n".join(rows) + "</div>\n"


def append_report_html(txt_path: str, report: str) -> str:
    """红字版报告：和 txt 同名的 .html，追加；用浏览器/Edge 打开能看到红字。失败不抛。"""
    path = os.path.splitext(txt_path)[0] + ".html"
    try:
        new_file = not (os.path.exists(path) and os.path.getsize(path) > 0)
        with open(path, "w" if new_file else "a", encoding="utf-8") as f:
            if new_file:
                f.write('<!doctype html><html><head><meta charset="utf-8"><title>APEX 7x 同号禁用报告</title></head><body>\n')
            f.write(report_to_html(report))
        return path
    except Exception as e:
        return f"（没写上 html 报告：{type(e).__name__}: {e}）"


def write_round_log(bot: "BanBot", day: str, round_no: int, results: Sequence[SiteBan], report: str) -> str:
    data = {"day": day, "round": round_no, "report": report, "sites": [
        {"site": r.site, "skipped": r.skipped, "notes": r.notes, "platform_date": r.platform_date,
         "groups": [{"tab": g.tab, "key": g.key, "count": g.count, "banned": g.banned, "note": g.note, "probe": g.probe,
                     "uids": g.uids, "zero_skipped": g.zero_skipped, "ban_targets": g.ban_targets,
                     "decision": g.decision.__dict__ if g.decision else None} for g in r.groups]}
        for r in results]}
    return bot._write_log(f"round-{day}-{round_no}", data)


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
    return os.path.join(desktop, "APEX7x同号禁用报告.txt")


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

# 在表的某一行里，找文字正好是「查看用户」的最里层可点元素，打上标记（之后只点它）
JS_MARK_VIEW = r"""
(cfg) => {
  document.querySelectorAll('[data-apexban-count]').forEach(e => e.removeAttribute('data-apexban-count'));
  const t = document.querySelectorAll(cfg.table)[cfg.ti]; if (!t) return {err: 'no_table'};
  const tr = t.querySelectorAll(cfg.body_rows)[cfg.dom_index]; if (!tr) return {err: 'no_row'};
  const norm = s => String(s || '').replace(/\s+/g, '');
  const cands = [...tr.querySelectorAll('button, a, span, div, .el-button, .el-link')].filter(e => norm(e.innerText) === cfg.text);
  const el = cands.find(e => !cands.some(o => o !== e && e.contains(o)));
  if (!el) return {err: 'no_view_button', row_text: norm(tr.innerText).slice(0, 200)};
  el.setAttribute('data-apexban-count', '1');
  return {tag: el.tagName.toLowerCase(), cls: String(el.className || '')};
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


def today_by_cfg(cfg: Dict[str, Any]) -> str:
    """注册时间要筛的「今天」。date_source=local（默认）：用这台电脑的本地日期（电脑时区和平台显示一致）；
    date_source=utc_offset：老办法，UTC + platform_utc_offset_hours。"""
    src = str(cfg.get("date_source", "local")).strip().lower()
    if src == "utc_offset":
        return BR.platform_today(datetime.now(timezone.utc), float(cfg.get("platform_utc_offset_hours", 0)))
    return datetime.now().strftime("%Y-%m-%d")


def day_tz_by_cfg(cfg: Dict[str, Any]):
    """「今天」是按哪个时区算的（用来把请求里的时间戳换成日期）。"""
    if str(cfg.get("date_source", "local")).strip().lower() == "utc_offset":
        return timezone(timedelta(hours=float(cfg.get("platform_utc_offset_hours", 0))))
    return datetime.now().astimezone().tzinfo


_DATE_TOKEN_RE = re.compile(r"(\d{4})[-/.](\d{2})[-/.](\d{2})(?P<time>[T ]\d{2}:\d{2})?")
_EPOCH_RE = re.compile(r"(?<!\d)(1[5-9]\d{8}|1[5-9]\d{11})(?!\d)")


def request_dates(text: str, tz: Any) -> List[Tuple[str, bool]]:
    """请求（网址+body）里出现的日期 -> [(YYYY-MM-DD, 带不带时间)]。支持 2026-12-08 / 2026/12/08 / ISO 时间 / 10 位或 13 位时间戳。"""
    t = unquote_plus(text or "")
    out: List[Tuple[str, bool]] = []
    for m in _DATE_TOKEN_RE.finditer(t):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 2000 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            out.append((f"{y:04d}-{mo:02d}-{d:02d}", bool(m.group("time"))))
    for m in _EPOCH_RE.finditer(t):
        v = int(m.group(1))
        if len(m.group(1)) == 13:
            v //= 1000
        try:
            out.append((datetime.fromtimestamp(v, tz).strftime("%Y-%m-%d"), False))
        except (OverflowError, OSError, ValueError):
            pass
    return out


def filter_evidence(requests: Sequence[Dict[str, Any]], today: str, tz: Any) -> Tuple[bool, str]:
    """查询点下去之后，页面发出的接口请求里有没有「只筛今天」的证据。
    只要有一个请求：起止两个日期都带了、其中有今天，并且没有出现别的日子（带时间的写法允许前后差一天，因为可能按 UTC 写）-> 算筛选生效。
    一个都没有（没发请求 / 请求里没带日期 / 日期是别的天或范围太宽）-> 没确认生效。"""
    try:
        t0 = datetime.strptime(today, "%Y-%m-%d")
    except ValueError:
        return False, f"今天的日期格式不对：{today}"
    near = {(t0 + timedelta(days=k)).strftime("%Y-%m-%d") for k in (-1, 0, 1)}
    if not requests:
        return False, "点查询后没抓到任何接口请求"
    seen_any = False
    for r in requests:
        toks = request_dates(f"{r.get('url', '')} {r.get('body', '')}", tz)
        if not toks:
            continue
        seen_any = True
        ok = all((d == today) or (has_time and d in near) for d, has_time in toks)
        if ok and len(toks) >= 2 and any(d == today for d, _ in toks):      # 起、止两个日期都要带上（只带一个 = 没填全）
            return True, ""
    return False, ("接口请求里的日期不是只筛今天" if seen_any else "接口请求里没有带注册时间日期")


class BanBot:
    def __init__(self, cfg: Dict[str, Any], ctx: Any, live_ban: bool,
                 calibrate_ban: bool = False, state: Optional[Dict[str, Any]] = None):
        self.cfg = cfg
        self.sel = cfg["selectors"]
        self.txt = cfg["texts"]
        self.ctx = ctx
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
        self.tab_dumped: Set[str] = set()
        self.uid_pool: Set[str] = set()              # 弹窗「查看用户」接口返回的完整 UID
        self.req_log: List[Dict[str, str]] = []      # 点「查询」之后页面发出的 xhr/fetch 请求（只记网址和 body，不记 cookie/token）
        self._cap_on = False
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
                if re.search(r"/api/member/get\w*User\w*List", resp.url) and "UserCount" not in resp.url:
                    self.uid_pool.update(collect_api_uids(resp.json()))
            except Exception:
                pass                                  # 抓不到就还是用页面上显示的
        page.on("response", on_response)

        def on_request(req):
            if not self._cap_on:
                return
            try:
                if req.resource_type not in ("xhr", "fetch"):
                    return
                try:
                    body = req.post_data or ""
                except Exception:
                    body = ""
                self.req_log.append({"method": req.method, "url": req.url[:600], "body": body[:1500]})
            except Exception:
                pass
        page.on("request", on_request)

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

    def _pager_total(self, page: Any) -> Optional[int]:
        for t in self.visible_texts(page, self.sel["pager_total"]):
            n = BR.parse_number(t)
            if n is not None:
                return int(n)
        return None

    def _row_loc(self, page: Any, raw: Dict[str, Any], dom_index: int, root: str = "") -> Any:
        base = page.locator(root) if root else page
        return base.locator(self.sel["table"]).nth(raw["table_index"]).locator(self.sel["table_body_rows"]).nth(dom_index)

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

    # ---------------- 进站 / 标签 / 筛选 ----------------
    def open_site(self, site: str) -> Any:
        page = self.get_page(site)
        if window_focus_enabled(self.cfg):      # 默认不置顶、不抢焦点（20261211c）
            try:
                page.bring_to_front()
            except Exception:
                pass
        url = site_url(self.cfg, site)
        if site not in self.visited or not host_matches(page.url, self.cfg, site) or IPDEVICE_PATH_PART not in page.url:
            self._goto(page, site)
            self.visited.add(site)
        for _ in range(4):
            deadline = time.time() + 15
            while time.time() < deadline:
                if not host_matches(page.url, self.cfg, site):
                    raise SiteSkip(f"标签页域名不对（{urlparse(page.url).hostname}），不动它。网址 {url}")
                try:
                    if page.locator(self.vis(self.sel["tab_item"])).count() > 0 and self.extract(page, must="") is not None:
                        self.check_fatal(page)
                        return page
                except Exception:
                    pass
                if self._login_visible(page) or "login" in page.url.lower():
                    break
                time.sleep(0.5)
            if self._login_visible(page) or "login" in page.url.lower():
                alarm(f"{site_short(site)} 需要登录：请在浏览器里自己登录（脚本不会填账号密码）。网址 {page.url}")
                if NONINTERACTIVE:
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
                if IPDEVICE_PATH_PART not in page.url:
                    self._goto(page, site)
                continue
            break
        raise SiteSkip(f"没有看到「IP和设备」页的标签和表格。网址 {url}")

    def platform_date(self) -> str:
        return today_by_cfg(self.cfg)

    def select_tab(self, page: Any, label: str) -> None:
        tab = page.locator(self.vis(self.sel["tab_item"])).filter(has_text=re.compile(rf"^\s*{re.escape(label)}\s*$"))
        if tab.count() < 1:
            raise SiteSkip(f"找不到标签「{label}」")
        if "is-active" not in (tab.first.get_attribute("class") or ""):
            tab.first.click(timeout=5000)
            time.sleep(0.8)
            try:
                page.locator(self.sel["loading_mask"]).first.wait_for(state="hidden", timeout=int(self.cfg["query_timeout_s"] * 1000))
            except Exception:
                pass
        if "is-active" not in (tab.first.get_attribute("class") or ""):
            raise SiteSkip(f"点了标签「{label}」但没切过去")

    def _range_inputs(self, page: Any) -> Any:
        """当前标签下「注册时间」的起止框（只认看得见的）。先按标签文字完全匹配，找不到再按「包含」找。"""
        name = self.txt['register_time_label']
        inp = None
        for pat in (re.compile(rf"^\s*{re.escape(name)}\s*$"), re.compile(re.escape(name))):
            label = page.locator(".el-form-item__label").filter(has_text=pat)
            inp = page.locator(".el-form-item").filter(has=label).locator("input.el-range-input:visible")
            try:
                if inp.count() >= 2:
                    break
            except Exception:
                pass
        return inp

    def _has_date_box(self, page: Any) -> bool:
        try:
            return self._range_inputs(page).count() >= 2
        except Exception:
            return False

    def _filters_ok(self, page: Any, today: str) -> Tuple[bool, bool]:
        try:
            inp = self._range_inputs(page)
            n = inp.count()
        except Exception:
            n = 0
        if n == 0:
            date_ok = True  # 页面上确实没有「注册时间」框（ensure_filters 已等过并记了异常），视为不适用
        else:
            try:
                vals = [inp.nth(i).input_value().strip() for i in range(n)]
            except Exception:
                vals = []
            date_ok = len(vals) >= 2 and vals[0].startswith(today) and vals[1].startswith(today)
        sizes = page.evaluate(JS_VISIBLE_INPUT_VALUES, self.sel["page_size_input"])
        return date_ok, any("100" in v for v in sizes)

    def ensure_filters(self, page: Any, site: str, today: str, res: Optional[SiteBan] = None, label: str = "",
                       force: bool = False) -> None:
        """每次查询前：注册时间=平台当天~平台当天、每页 100 条（筛选切标签后会被重置，要重新设）。"""
        no_date = not self._has_date_box(page)
        if no_date:      # 刚切标签，筛选框可能还没出来：等一等再下结论（四个标签都要设当日，含 同CPF）
            t_end = time.time() + float(self.cfg.get("date_box_wait_s", 3))
            while time.time() < t_end and no_date:
                time.sleep(0.3)
                no_date = not self._has_date_box(page)
        for attempt in range(3):
            date_ok, size_ok = self._filters_ok(page, today)
            if force and attempt == 0 and self._has_date_box(page):
                date_ok = False          # 重试：不管框里现在显示什么，重新填一遍（有时只是显示了文字、没真正提交）
            if date_ok and size_ok:
                if no_date and res is not None and f"__nodate_noted:{label}" not in getattr(res, "_flags", set()):
                    if not hasattr(res, "_flags"): res._flags = set()
                    res._flags.add(f"__nodate_noted:{label}")
                    where = f"标签「{label}」" if label else "这个标签"
                    res.notes.append(f"⚠ {where}页面上找不到「{self.txt['register_time_label']}」起止框（已等 {self.cfg.get('date_box_wait_s', 3)} 秒），没法设成当日，按页面当前筛选扫；请截图给我")
                return
            try:
                if not date_ok:
                    inp = self._range_inputs(page)
                    if inp.count() < 2:
                        raise SiteSkip(f"找不到「{self.txt['register_time_label']}」的起止日期框")
                    inp.nth(0).click()
                    inp.nth(0).fill(today)
                    if force:
                        inp.nth(0).press("Enter")
                    inp.nth(1).click()
                    inp.nth(1).fill(today)
                    inp.nth(1).press("Enter")
                    time.sleep(0.5)
                    if force:        # 重试用另一种提交方式：点一下筛选区的标签让输入框失焦、提交
                        try:
                            page.locator(".el-form-item__label").filter(
                                has_text=re.compile(re.escape(self.txt['register_time_label']))).first.click(timeout=2000)
                        except Exception:
                            pass
                    page.keyboard.press("Escape")
                if not size_ok:
                    self._pick_option(page, page.locator(".el-pagination__sizes .el-select:visible"), "100条/页")
            except SiteSkip:
                raise
            except Exception as e:
                print(f"  自动设筛选失败：{type(e).__name__}: {str(e)[:120]}", flush=True)
        raise SiteSkip(f"注册时间（{today}）/ 每页 100 条设不上")

    def query_no_register_filter(self, page: Any) -> None:
        """页面上没有注册时间筛选项的标签（同CPF）：只点「查询」刷新列表，不填日期；当天筛在列表的「更新数据时间」列上做。"""
        self.click_button(page, "查询", self.sel.get("btn_query", ""))
        try:
            page.locator(self.sel["loading_mask"]).first.wait_for(state="hidden", timeout=int(self.cfg["query_timeout_s"] * 1000))
        except Exception:
            pass
        time.sleep(0.5)
        self.check_fatal(page)

    def confirm_filter_applied(self, page: Any, today: str) -> Tuple[bool, str]:
        """点完「查询」之后，确认「注册时间=今天」真的生效了（不是只在框里写了字）。三条都要满足：
        ① 页面上有注册时间起止框；② 查询之后框里还是今天（没被页面改回去）；
        ③ 查询时发出的接口请求里带的就是今天（filter_confirm=strict；input_only 只看前两条，仅供排查）。"""
        try:
            page.wait_for_timeout(300)          # 让 Playwright 把刚才的请求事件收进来
        except Exception:
            pass
        try:
            inp = self._range_inputs(page)
            n = inp.count()
        except Exception:
            n = 0
        if n < 2:
            return False, f"页面上找不到「{self.txt['register_time_label']}」起止框"
        try:
            vals = [inp.nth(i).input_value().strip() for i in range(2)]
        except Exception:
            return False, "读不到起止框里的日期"
        if not (vals[0].startswith(today) and vals[1].startswith(today)):
            return False, f"查询后框里的日期是 {vals[0]!r}~{vals[1]!r}，不是 {today}"
        mode = str(self.cfg.get("filter_confirm", "strict")).strip().lower()
        if mode == "input_only":
            return True, ""
        return filter_evidence(self.req_log, today, day_tz_by_cfg(self.cfg))

    def query(self, page: Any, site: str, today: str, res: Optional[SiteBan] = None, label: str = "") -> None:
        why = ""
        for attempt in range(2):
            self.ensure_filters(page, site, today, res, label, force=attempt > 0)
            self.req_log.clear()
            self._cap_on = True
            try:
                self.click_button(page, "查询", self.sel.get("btn_query", ""))
                try:
                    page.locator(self.sel["loading_mask"]).first.wait_for(state="hidden", timeout=int(self.cfg["query_timeout_s"] * 1000))
                except Exception:
                    pass
                time.sleep(0.5)
                self.check_fatal(page)
                ok, why = self.confirm_filter_applied(page, today)
            finally:
                self._cap_on = False
            if ok:
                return
            print(f"  [{site_short(site)}] {label} 注册时间筛选没确认生效（{why}）" + ("，再试一次" if attempt == 0 else ""), flush=True)
        self._write_log(f"filter-unconfirmed-{site_short(site)}", {
            "site": site, "tab": label, "today": today, "why": why,
            "date_source": self.cfg.get("date_source"), "requests": list(self.req_log)[:20]})
        raise FilterNotApplied(f"注册时间（{today}）筛选没能确认生效（{why}），已跳过：不读列表、不禁任何号，详情见 logs 里的 filter-unconfirmed 文件")

    def _pager_total(self, page: Any) -> Optional[int]:
        for t in self.visible_texts(page, self.sel["pager_total"]):
            n = BR.parse_number(t)
            if n is not None:
                return int(n)
        return None

    def read_groups(self, page: Any, tab: str, site: str) -> Tuple[List[BR.GroupRow], Dict[str, Any]]:
        raw = self.extract(page, must="")
        if raw is None:
            raise SiteSkip(f"读不到「{BR.tab_label(tab)}」的表格")
        self._dump_tab_once(site, tab, raw)
        rows = parse_group_rows(raw["headers"], [r["cells"] for r in raw["rows"]], tab_columns_cfg(self.cfg, tab), tab)
        # parse_group_rows 的 dom_index 是原始下标；这里换成 extract 的 dom_index
        data = [r for r in raw["rows"] if len(r["cells"]) >= len(raw["headers"]) - 2]
        for gr, d in zip(rows, data):
            gr.dom_index = d["dom_index"]
        return rows, raw

    def _dump_tab_once(self, site: str, tab: str, raw: Dict[str, Any]) -> None:
        """每次运行每个标签记一次表头和前 3 行（校准用：看真实页面的列名）。"""
        k = f"{site}|{tab}"
        if k in self.tab_dumped:
            return
        self.tab_dumped.add(k)
        self._write_log(f"tab-structure-{site_short(site)}-{tab}", {
            "site": site, "tab": tab, "headers": raw.get("headers"), "first_rows": [r["cells"] for r in raw.get("rows", [])[:3]],
            "n_rows": len(raw.get("rows", []))})

    def _row_loc(self, page: Any, raw: Dict[str, Any], dom_index: int, root: str = "") -> Any:
        base = page.locator(root) if root else page
        return base.locator(self.sel["table"]).nth(raw["table_index"]).locator(self.sel["table_body_rows"]).nth(dom_index)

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

    # ---------------- 点开一组的「查看用户」----------------
    def open_group(self, page: Any, site: str, tab: str, row: BR.GroupRow, res: SiteBan) -> Optional[RelatedView]:
        raw = self.extract(page, must="")
        if raw is None:
            raise SiteSkip("读不到表格")
        rows = parse_group_rows(raw["headers"], [r["cells"] for r in raw["rows"]], tab_columns_cfg(self.cfg, tab), tab)
        data = [r for r in raw["rows"] if len(r["cells"]) >= len(raw["headers"]) - 2]
        hit = [(gr, d) for gr, d in zip(rows, data) if gr.ident == row.ident]
        label = f"{BR.tab_label(tab)}「{row.key}」"
        if len(hit) != 1:
            res.notes.append(f"{label} 打开前在表里找到 {len(hit)} 行，这圈不开")
            return None
        cur, d = hit[0]
        if cur.count is None or cur.count != row.count:
            res.notes.append(f"{label} 的数量从 {BR.fmt_dec(row.count)} 变成了 {BR.fmt_dec(cur.count)}，这圈不开")
            return None
        s = self.sel
        mark = page.evaluate(JS_MARK_VIEW, {"table": s["table"], "ti": raw["table_index"], "body_rows": s["table_body_rows"],
                                            "dom_index": d["dom_index"], "text": self.txt["view_button_text"]})
        if not mark or mark.get("err"):
            res.notes.append(f"{label} 的「{self.txt['view_button_text']}」按钮点不到（{mark}）")
            return None
        self.assert_no_dialog(page)
        self.uid_pool.clear()                        # 每开一组先清，只用这一组接口返回的完整 UID
        before_pages = list(self.ctx.pages)
        before_url = page.url
        target = page.locator('[data-apexban-count="1"]').first
        try:
            target.click(timeout=5000)
        except Exception:
            try:
                target.dispatch_event("click")
            except Exception as e:
                res.notes.append(f"{label} 点「{self.txt['view_button_text']}」出错：{type(e).__name__}")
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
            return RelatedView("dialog", page, site)
        res.notes.append(f"{label} 点了「{self.txt['view_button_text']}」以后 {self.cfg.get('related_open_timeout_s', 10)} 秒没出列表（卡住）")
        return None

    def _eval_kwargs(self) -> Dict[str, Any]:
        c = self.cfg
        return dict(diff_limit=Decimal(str(c.get("diff_limit", 50))), protect_min=Decimal(str(c.get("protect_min", 500))),
                    protect_inclusive=bool(c.get("protect_inclusive", True)), protect_mode=str(c.get("protect_mode", "account")),
                    range_max=Decimal(str(c.get("range_report_max", 120))),
                    count_threshold=Decimal(str(c.get("count_threshold", 3))))

    def handle_group(self, page: Any, site: str, tab: str, row: BR.GroupRow, res: SiteBan, probe: bool) -> Optional[List[str]]:
        """打开一组 -> 读 -> 判断 ->（真禁/校准）-> 关。"""
        cnt = int(row.count) if row.count is not None else 0
        rec = GroupRecord(site, tab, row.key, cnt, probe=probe)
        res.groups.append(rec)
        view = self.open_group(page, site, tab, row, res)
        if view is None:
            rec.note = "关联列表没打开"
            return None
        uids: Optional[List[str]] = None
        try:
            if probe:
                dump = view.page.evaluate(JS_DUMP, self._dump_cfg(view.root_sel))
                dump.update({"site": site, "tab": tab, "key": row.key, "count": cnt, "kind": view.kind,
                             "count_cell": getattr(self, "_last_count_mark", None)})
            accs, total, err, _raw = self.read_related(view)
            if accs is None:
                rec.note = err
            else:
                uids = [a.uid for a in accs]
                rec.uids = list(uids)
                rec.decision = BR.evaluate_group(accs, expected_count=cnt, list_total=total,
                                                 count_must_match=bool(self.cfg.get("related_count_must_match", True)),
                                                 **self._eval_kwargs())
                print(f"  [{site_short(site)}] {BR.tab_label(tab)}「{row.key}」{cnt}：{rec.decision.action} "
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
                # 网红最高优先级（2026-12-12）：用户类型或备注含「网红」的账号一律不禁
                targets, infl = BR.split_influencer(targets, accs or [])
                if infl:
                    rec.influencer_skipped = list(infl)
                    rec.note = (rec.note + "；" if rec.note else "") + f"网红 {len(infl)} 个不禁，跳过：{'、'.join(infl)}"
                    print(f"  [{site_short(site)}] {BR.tab_label(tab)}「{row.key}」：网红 {len(infl)} 个不禁，跳过：{'、'.join(infl)}",
                          flush=True)
                rec.ban_targets = list(targets)
                if not targets:
                    rec.note = (rec.note + "；" if rec.note else "") + "剔除网红后没有要禁的账号，未禁"
                elif self.live_ban:
                    self.ban_accounts(view, site, targets, rec, res)
                elif self.calibrate_ban and not self.calibrated_once:
                    self.ban_calibrate(view, site, targets, rec, res)
        finally:
            self.close_related(view, site)
        k = BR.seen_key(site, row)
        if rec.decision is not None and rec.decision.action != BR.UNREADABLE:
            done = rec.decision.action != BR.BAN or (self.live_ban and rec.banned == len(rec.ban_targets))
            if done and self.live_ban:
                self.state.setdefault("groups", {})[k] = cnt
            self.mem_seen[k] = cnt
        return uids

    # ---------------- 一个站（IP和设备页）----------------
    def do_site(self, site: str) -> SiteBan:
        res = SiteBan(site)
        self.cur = res
        page = self.open_site(site)
        self.assert_no_dialog(page)
        today = self.platform_date()
        res.platform_date = today
        thr = Decimal(str(self.cfg.get("count_threshold", 3)))
        seen = self.state.setdefault("groups", {})
        max_pages = int(self.cfg.get("max_pages_per_tab", 10))
        covered: Set[str] = set()                 # 本圈里已经看过（并处理）的 UID：别的组完全是这些人就不用再开
        for tab, label in BR.TABS:
            if stop_requested():
                break
            try:
                self.assert_no_dialog(page)
                self.select_tab(page, label)
                if tab_filter_mode(self.cfg, tab) == "update_time":
                    self.query_no_register_filter(page)      # 同CPF：页面上没有注册时间框，按列表「更新数据时间」列筛当天
                else:
                    self.query(page, site, today, res, label)
                for pg in range(max_pages):
                    rows, _raw = self.read_groups(page, tab, site)
                    total = self._pager_total(page)
                    if pg == 0 and total is not None and total > len(rows):
                        res.notes.append(f"{label} 共 {total} 行、不止一页，会翻页读（最多 {max_pages} 页）")
                    for row in BR.group_triggers(rows, thr):
                        if stop_requested():
                            break
                        if tab_filter_mode(self.cfg, tab) == "update_time":
                            upd_today = BR.update_time_is_today(row.update_time_raw, today)
                            if upd_today is None:
                                note = (f"{label}：「更新数据时间」读不出日期（{row.update_time_raw!r}）的组已跳过，请截图"
                                        if row.update_time_raw else f"{label}：没读到「更新数据时间」列的组已跳过（表头可能对不上），请截图")
                                if note not in res.notes:
                                    res.notes.append(note)
                                continue
                            if upd_today is False:
                                continue                     # 更新数据时间不是当天 -> 静默跳过
                         # 「更新数据时间」不是当天（或读不出）-> 静默跳过
                        k = BR.seen_key(site, row)
                        if BR.should_skip_group(seen, site, row) or self.mem_seen.get(k) == int(row.count):
                            res.seen_skipped += 1
                            continue
                        probe = False
                        if not self.related_ok:
                            if self.probes_this_run >= 1 or self._probe_logs() >= int(self.cfg.get("related_probe_max_logs", 6)):
                                res.unopened += 1
                                continue
                            probe = True
                            self.probes_this_run += 1
                        uids = self.handle_group(page, site, tab, row, res, probe)
                        if uids:
                            covered.update(uids)
                        self.check_fatal(page)
                    if tab_filter_mode(self.cfg, tab) == "update_time" and update_time_page_all_older(rows, today):
                        # 同CPF：整页都能读出「更新数据时间」且都早于当天 -> 后面的页只会更旧，提前停（register_time 标签不走这里）
                        res.notes.append(f"{label}：第 {pg + 1} 页整页「更新数据时间」都早于当天（列表按更新时间从新到旧），不再往后翻")
                        break
                    nxt = page.locator(self.sel["pager_next"])
                    if stop_requested() or nxt.count() < 1 or nxt.first.is_disabled() or pg + 1 >= max_pages:
                        break
                    nxt.first.click()
                    time.sleep(1.0)
            except HeaderError as e:
                res.notes.append(f"{label}：{e}（这个标签这圈跳过；校准看 logs 里的 tab-structure 文件，再改 config.json 的 tabs）")
            except SiteSkip as e:
                res.notes.append(f"{label}：{e}（这个标签这圈跳过）")
        return res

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

    def _tick_accounts(self, view: RelatedView, uids: Sequence[str]) -> Optional[str]:
        page, root = view.page, view.root_sel
        box = self.sel["related_row_checkbox"]
        targets = list(uids)
        self.uncheck_all(page, root, "", box)
        for u in targets:
            hit: List[Dict[str, Any]] = []
            for attempt in range(3):               # 列表可能还在刷新：没找到就等一下再读，最多 3 次
                raw = self.extract(page, root, "")
                if raw is None:
                    return "关联列表读不到"
                cmap = build_column_map(raw["headers"], self.cfg["related_columns"], RELATED_REQUIRED)
                # 和判断阶段(read_related)同一套：页面 UID 是缩写时用接口完整 UID 池还原，再按 UID 匹配
                hit = [r for r in raw["rows"] if cmap["uid"] < len(r["cells"])
                       and resolve_row_uid(r, cmap["uid"], self.uid_pool, targets) == u]
                if len(hit) == 1:
                    break
                time.sleep(1.0)
            if len(hit) != 1:
                shown = [str(r["cells"][cmap["uid"]]) for r in raw["rows"] if cmap["uid"] < len(r["cells"])]
                return (f"UID {u} 在关联列表里找到 {len(hit)} 行（页面上现在 {len(shown)} 行：{'、'.join(shown[:8])}；"
                        f"完整UID池 {len(self.uid_pool)} 个）")
            st = hit[0]["cells"][cmap["acct_status"]]
            if BR.is_disabled(st):
                return f"UID {u} 已经是禁用，不该勾"
            self._row_loc(page, raw, hit[0]["dom_index"], root).locator(box).first.click()
        raw = self.extract(page, root, "")
        cmap = build_column_map(raw["headers"], self.cfg["related_columns"], RELATED_REQUIRED)
        got = sorted(resolve_row_uid(r, cmap["uid"], self.uid_pool, targets) for r in raw["rows"] if r["checked"])
        if got != sorted(targets):
            return f"勾上的账号和要禁的不一致（勾了 {len(got)} 个，要禁 {len(targets)} 个）"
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
        return None, "点了批量禁用但没弹确认框"

    def _confirm_ok(self, info: Dict[str, Any], n: int) -> str:
        text = info.get("text", "")
        if self.txt["ban_dialog_must_contain"] not in text:
            return f"确认框里没有「{self.txt['ban_dialog_must_contain']}」"
        bad = [w for w in BAN_DIALOG_FORBIDDEN_WORDS if w in text]
        if bad:
            return f"确认框里有「{'、'.join(bad)}」"
        nums = re.findall(r"(\d+)\s*(?:个|笔|条|位|名|人|账号|用户)", text)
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
        if not uids:
            rec.note = "校准：剔除 0 充值后没有要禁的账号，没点批量禁用"
            return
        err = self._tick_accounts(view, uids)
        info: Dict[str, Any] = {"site": site, "trigger_uid": rec.trigger_uid, "col": rec.col, "to_ban": list(uids), "tick_error": err}
        if not err:
            confirm, err2 = self._open_ban_confirm(view)
            info["confirm"] = confirm
            info["open_error"] = err2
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
        rec.note = f"校准：点了批量禁用看确认框，然后点了取消，没有真禁（记录 {os.path.basename(path)}）"
        print(f"  [校准] {rec.note}", flush=True)

    def ban_accounts(self, view: RelatedView, site: str, uids: Sequence[str], rec: GroupRecord, res: SiteBan) -> None:
        if not self.live_ban:
            raise FatalStop("内部错误：禁用没开却进了禁用流程")
        page = view.page
        before = self.read_related(view)[0] or []
        rec.en_before = sum(1 for a in before if not a.disabled)
        rec.dis_before = sum(1 for a in before if a.disabled)
        uids = list(uids)
        # 网红最高优先级（2026-12-12）：禁用前按最新读到的列表再剔一次网红
        uids, infl_now = BR.split_influencer(uids, before)
        if infl_now:
            rec.influencer_skipped = list(dict.fromkeys(list(rec.influencer_skipped) + infl_now))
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
            rec.note = "没有要禁的账号（剔除 0 充值/保护后为空），未禁"
            return
        err = self._tick_accounts(view, uids)
        if err:
            try:
                self.uncheck_all(page, view.root_sel, "", self.sel["related_row_checkbox"])
            except Exception:
                pass
            rec.note = f"禁用没做：{err}"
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
            c.first.wait_for(state="hidden", timeout=8000)
        except Exception:
            alarm("点了禁用确认但确认框没关，停下。")
            raise FatalStop("禁用确认框没关")
        time.sleep(1.5)
        after = self.read_related(view)[0] or []
        now_dis = {a.uid for a in after if a.disabled}
        rec.banned = sum(1 for u in uids if u in now_dis)
        en_before, en_after = rec.en_before, sum(1 for a in after if not a.disabled)
        rec.en_after = en_after
        rec.dis_after = sum(1 for a in after if a.disabled)
        if rec.banned != len(uids):
            rec.note = f"禁后核对：要禁 {len(uids)} 个，列表上显示禁用的只有 {rec.banned} 个（启用 {en_before}→{en_after}）"

    # ---------------- ②：主列表里直接禁用（只在 live_ban + ban_calibrated 时真点）----------------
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


def decide_live(cfg: Dict[str, Any], args: argparse.Namespace) -> Tuple[bool, bool]:
    """-> (live_once, 这一次会不会真点禁用)。--once 默认永远只看；只有 config 里 live_once_with_config=true（实禁版）才让 --once 按开关走。"""
    live_once = (bool(getattr(args, "once", False)) and bool(cfg.get("live_once_with_config"))
                 and not bool(getattr(args, "readonly", False)))
    readonly = ((bool(getattr(args, "once", False)) and not live_once) or bool(getattr(args, "calibrate_ban", False))
                or bool(getattr(args, "readonly", False)))
    live_ban = bool(cfg.get("live_ban")) and bool(cfg.get("ban_calibrated")) and not readonly
    return live_once, live_ban


# ---------------------------------------------------------------------------
# 浏览器自动恢复（20261209h）：浏览器/窗口被关掉后自动重新打开，不再一直空转
# 只处理「出错之后怎么办」，不改任何禁用/驳回规则、阈值和点哪些按钮。
# ---------------------------------------------------------------------------
NO_TABLE_TEXTS = ("没有看到「IP和设备」页的标签和表格",)   # 读不到表格时 SiteSkip 里的字
NO_TABLE_LABEL = "没有看到「IP和设备」页的标签和表格"
NO_TABLE_STREAK_LIMIT = 5          # 连续这么多个站都看不到表格 → 当作浏览器坏了/掉登录，重开一次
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

    def __init__(self, p: Any, cfg: Dict[str, Any], sites: Sequence[str], bot: Optional[Any] = None,
                 browser_args: Optional[Sequence[str]] = None):
        self.p = p
        self.cfg = cfg
        self.sites = list(sites)
        self.bot = bot
        self.browser_args = list(browser_args) if browser_args else ["--start-maximized"]
        self.relaunches = 0
        self.restarts = 0                # 圈间定时重启过几次

    def launch(self) -> Any:
        kwargs: Dict[str, Any] = dict(headless=False, no_viewport=True, args=list(self.browser_args))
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


def run_one_site(bot: "BanBot", site: str) -> Tuple[SiteBan, Optional[str], str]:
    """跑一个站，把原来循环里的出错处理原样搬过来。
    返回 (结果, 要整个停下的原因或 None, 种类)：种类 ok / no_table / closed / skip / fatal。"""
    closed = False
    try:
        res = bot.do_site(site)
        kind = "ok"
    except SiteSkip as e:
        cur = getattr(bot, "cur", None)
        res = cur if (cur is not None and cur.site == site) else SiteBan(site)
        res.skipped = str(e) if not res.groups else None
        if res.skipped is None:
            res.notes.append(f"中途跳过：{e}")
        print(f"  跳过：{e}", flush=True)
        kind = "no_table" if any(t in str(e) for t in NO_TABLE_TEXTS) else "skip"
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
    acted = bool((cur if (cur is not None and cur.site == site) else res).groups)   # 这个站这圈已经开过组/禁过
    texts = [res.skipped or ""] + [str(n) for n in (getattr(res, "notes", None) or [])]
    if kind != "no_table" and any(t in x for x in texts for t in NO_TABLE_TEXTS):
        kind = "no_table"
    if not closed:
        closed = any(text_says_closed(t) for t in texts)
    if not closed and kind != "ok" and not acted:
        # 被关掉的错误可能在里面被吞掉、变成别的跳过原因：直接看看浏览器/这个站的标签页还在不在。
        # 这个站已经禁过的，不再重试，免得重复操作。
        if not browser_alive(bot.ctx):
            closed = True
        else:
            pg = bot.pages.get(site)
            if pg is not None and not page_alive(pg):
                closed = True
    if closed:
        if acted:
            kind = "skip"             # 这个站已经开过组/禁过，不重试，下一圈再来
        else:
            kind = "closed"
    return res, None, kind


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
    live_once, live_ban = decide_live(cfg, args)
    tz = make_tz(cfg["timezone"])
    state_path = os.path.join(HERE, cfg["state_file"])
    state = load_json(state_path)

    print("站点（按顺序）：" + " → ".join(site_short(s) for s in sites))
    print(f"禁用：{'真点' if live_ban else '只看'}；"
          f"关联列表：{'已校准' if cfg.get('related_read_calibrated') else '未校准（每次最多点开 1 个记结构）'}"
          + ("；实禁版：--once 跑一圈会真禁符合规则的号" if live_ban and live_once else "")
          + ("；本次是「批量禁用」弹窗校准：点开后只点取消" if args.calibrate_ban else ""), flush=True)

    from playwright.sync_api import sync_playwright

    if os.name == "nt":
        os.system("")                      # 让 Windows 控制台认 ANSI 红色
    with sync_playwright() as p:
        keeper = BrowserKeeper(p, cfg, sites)
        ctx = keeper.launch()
        show_browser_windows(ctx, cfg)
        bot = BanBot(cfg, ctx, live_ban, calibrate_ban=args.calibrate_ban, state=state)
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
                                print(f"  连续 {watch.limit} 个站都「{NO_TABLE_LABEL}」，当作浏览器坏了或掉登录，重新打开一次浏览器", flush=True)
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
                report = format_report(round_no, now, end, results, live_ban, will_continue, extra, cfg)
                print("\n" + report_to_console(report), flush=True)
                print("日志：", write_round_log(bot, today, round_no, results, report))
                _txt = resolve_report_txt_path(cfg)
                print("桌面报告：", append_report_txt(_txt, report), flush=True)
                print("红字版报告：", append_report_html(_txt, report), flush=True)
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
    ap = argparse.ArgumentParser(description="APEX 7x 同号禁用（IP和设备页，默认只看）")
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--once", action="store_true", help="跑一圈就停（默认只看；实禁版 config 里 live_once_with_config=true 时按开关实禁）")
    ap.add_argument("--loop", action="store_true", help="一直循环（禁用按 config 开关）")
    ap.add_argument("--calibrate-ban", action="store_true", help="批量禁用弹窗校准：找到第一组该禁的，点批量禁用看弹窗，再点取消")
    ap.add_argument("--max-rounds", type=int, default=0)
    ap.add_argument("--sites", default="", help="只跑这几个站（逗号分隔，必须在 sites.txt 里）")
    ap.add_argument("--check-config", action="store_true", help="只检查配置和 sites.txt，不开浏览器")
    ap.add_argument("--readonly", action="store_true", help="强制只看：不管 config 开关，绝不禁用")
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
        print(f"禁用={'开' if cfg.get('live_ban') and cfg.get('ban_calibrated') else '关'} "
              f"关联列表校准={'是' if cfg.get('related_read_calibrated') else '否'}")
        print(f"规则：数量 ≥ {cfg.get('count_threshold')} 起查；差值 ≤ {cfg.get('diff_limit')} 整组禁（含 {cfg.get('diff_limit')}）；"
              f"保护：单个账号充值 {'≥' if cfg.get('protect_inclusive', True) else '>'} {cfg.get('protect_min')}（模式 {cfg.get('protect_mode')}）；"
              f"区间组播报到差值 {cfg.get('range_report_max')}；日期来源 {cfg.get('date_source', 'local')}"
              f"（local=本机本地日期；utc_offset=UTC{float(cfg.get('platform_utc_offset_hours', 0)):+g}）；"
              f"注册时间要筛的今天 {today_by_cfg(cfg)}")
        for tab, label in BR.TABS:
            t = (cfg.get("tabs") or {}).get(tab) or {}
            print(f"  标签「{label}」：组列 {t.get('key')}；数量列 {t.get('count')}")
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
