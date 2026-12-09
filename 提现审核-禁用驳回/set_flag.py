# -*- coding: utf-8 -*-
"""改 config.json 里的开关：python set_flag.py live_reject=true live_ban=false ..."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ALLOWED = {"live_reject", "live_ban", "ban_calibrated", "related_read_calibrated", "related_count_must_match", "protect_wanghong_and_350"}
path = os.path.join(HERE, "config.json")
with open(path, encoding="utf-8-sig") as f:
    cfg = json.load(f)
for arg in sys.argv[1:]:
    k, _, v = arg.partition("=")
    if k not in ALLOWED or v.lower() not in ("true", "false"):
        print("不认识：", arg)
        sys.exit(1)
    cfg[k] = v.lower() == "true"
with open(path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=1)
print("现在的开关：" + "，".join(f"{k}={cfg.get(k)}" for k in sorted(ALLOWED)))
