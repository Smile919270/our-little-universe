# -*- coding: utf-8 -*-
"""Fetch city-level data from AMap DataV GeoAtlas and build cities.json."""
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent / "web" / "assets"
BASE.mkdir(parents=True, exist_ok=True)

_src = Path(__file__).resolve().parent.parent / "preview" / "china.json"
if not _src.exists():
    _src = BASE / "china.json"
china = json.loads(_src.read_text(encoding="utf-8"))
(BASE / "china.json").write_text(json.dumps(china, ensure_ascii=False), encoding="utf-8")

MUNICIPAL = {"北京市", "天津市", "上海市", "重庆市", "香港特别行政区", "澳门特别行政区", "台湾省"}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


provs = []
for f in china["features"]:
    p = f["properties"]
    name = p.get("name") or ""
    adcode = p.get("adcode")
    if not name or not adcode:
        continue
    provs.append((name, adcode, p.get("center") or p.get("centroid")))


def get_children(item):
    name, adcode, center = item
    out = []
    if name in MUNICIPAL:
        out.append({"name": name.replace("特别行政区", "").replace("市", "") if name not in ("香港特别行政区", "澳门特别行政区", "台湾省") else name.replace("特别行政区", "").replace("省", ""), "province": name, "lng": round(center[0], 4), "lat": round(center[1], 4), "adcode": adcode})
        return out
    try:
        data = fetch(f"https://geo.datav.aliyun.com/areas_v3/bound/{adcode}_full.json")
    except Exception as e:
        print("FAIL", name, adcode, e)
        return out
    for cf in data.get("features", []):
        cp = cf.get("properties", {})
        cname = cp.get("name") or ""
        ccenter = cp.get("center") or cp.get("centroid")
        cad = cp.get("adcode")
        if not cname or not ccenter:
            continue
        if "直辖县级行政区划" in cname and cad:
            try:
                sub = fetch(f"https://geo.datav.aliyun.com/areas_v3/bound/{cad}_full.json")
                for sf in sub.get("features", []):
                    sp = sf.get("properties", {})
                    sc = sp.get("center") or sp.get("centroid")
                    if sp.get("name") and sc:
                        out.append({"name": sp["name"], "province": name, "lng": round(sc[0], 4), "lat": round(sc[1], 4), "adcode": sp.get("adcode")})
            except Exception as e:
                print("SUBFIAL", cname, e)
            continue
        out.append({"name": cname, "province": name, "lng": round(ccenter[0], 4), "lat": round(ccenter[1], 4), "adcode": cad})
    return out


cities = []
with ThreadPoolExecutor(max_workers=8) as ex:
    for res in ex.map(get_children, provs):
        cities.extend(res)

# de-dup by (name, province)
seen = set()
uniq = []
for c in cities:
    key = (c["name"], c["province"])
    if key in seen:
        continue
    seen.add(key)
    uniq.append(c)

prov_order = [p[0] for p in provs]
uniq.sort(key=lambda c: (prov_order.index(c["province"]) if c["province"] in prov_order else 99, c["name"]))
(BASE / "cities.json").write_text(json.dumps({"cities": uniq}, ensure_ascii=False), encoding="utf-8")
print("provinces:", len(provs), "cities:", len(uniq))
for c in uniq[:12]:
    print(c)
print("...")
for c in uniq[-8:]:
    print(c)
