# -*- coding: utf-8 -*-
"""Fetch prefecture-level (地级) boundaries from AMap DataV GeoAtlas and build prefectures.json.

Source: https://geo.datav.aliyun.com/areas_v3/bound/{province_adcode}_full.json
Each province file lists its prefecture-level divisions (地级市 / 自治州 / 地区 / 盟,
plus 省直辖县级行政区 and, for municipalities / SARs, districts) with full geometry.

Output: web/assets/prefectures.json (compact keys, simplified geometry):
  {"features": [{"a": adcode, "n": name, "s": short, "p": provinceName, "pa": provinceAdcode,
                 "c": cityAdcode, "ctr": [lng, lat], "r": labelRadiusDeg,
                 "g": {"t": "M"|"P", "c": [[[ [lng,lat], ... ]]]}}]}
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent / "web" / "assets"
CACHE = Path(__file__).resolve().parent / ".geo_cache"
CACHE.mkdir(parents=True, exist_ok=True)

# province name -> city-level adcode used in cities.json (municipalities & SARs are single "cities")
SPECIAL_CITY = {
    "北京市": 110000,
    "天津市": 120000,
    "上海市": 310000,
    "重庆市": 500000,
    "香港特别行政区": 810000,
    "澳门特别行政区": 820000,
}
# province handled without _full.json (DataV has no 710000_full.json)
WHOLE_PROVINCE = {"台湾省"}

ETHNIC = (
    "蒙古族|蒙古|回族|藏族|维吾尔族|维吾尔|哈萨克族|哈萨克|柯尔克孜族|柯尔克孜|锡伯族|锡伯|塔吉克族|塔吉克|"
    "满族|朝鲜族|土家族|苗族|侗族|瑶族|白族|傣族|彝族|哈尼族|壮族|黎族|傈僳族|佤族|畲族|拉祜族|水族|东乡族|"
    "纳西族|景颇族|达斡尔族|仫佬族|羌族|布朗族|撒拉族|毛南族|仡佬族|普米族|阿昌族|怒族|鄂温克族|德昂族|"
    "保安族|裕固族|京族|独龙族|鄂伦春族|赫哲族|门巴族|珞巴族|基诺族|布依族|各族|族"
)
ETHNIC_RE = re.compile(ETHNIC)


def short_name(name: str) -> str:
    n = name.strip()
    if not n:
        return n
    if n.endswith(("自治州", "自治县", "自治旗")):
        body = n[:-3]
        m = ETHNIC_RE.search(body)
        s = body[: m.start()] if m and m.start() >= 2 else body
        return s or body
    if n.endswith("地区"):
        return n[:-2]
    if n.endswith("林区"):
        return n[:-2]
    if n.endswith("新区"):
        return n[:-2]
    if n.endswith("堂区"):
        return n[:-2]
    if n.endswith("盟"):
        return n[:-1]
    if n.endswith("省"):
        return n[:-1]
    if n.endswith("市"):
        return n[:-1]
    if n.endswith("区"):
        return n[:-1]
    if n.endswith("县"):
        return n[:-1]
    if n.endswith("旗"):
        return n[:-1]
    return n


def fetch_raw(adcode: int) -> dict:
    cache = CACHE / f"{adcode}_full.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            pass
    url = f"https://geo.datav.aliyun.com/areas_v3/bound/{adcode}_full.json"
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=40) as r:
                raw = r.read()
            cache.write_bytes(raw)
            return json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.8 + attempt)
    raise RuntimeError(f"fetch {adcode} failed: {last}")


# ── geometry helpers ─────────────────────────────────────────
def ring_area(ring):
    s = 0.0
    for i in range(len(ring) - 1):
        s += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    return s / 2.0


def simplify_ring(ring, tol):
    """Iterative Douglas-Peucker on an open ring (first == last)."""
    n = len(ring)
    if n <= 4 or tol <= 0:
        return ring
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    tol2 = tol * tol
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        ax, ay = ring[a]
        bx, by = ring[b]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        maxd = -1.0
        idx = -1
        for i in range(a + 1, b):
            px, py = ring[i]
            if seg2 <= 1e-18:
                d2 = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / seg2
                if t < 0:
                    t = 0.0
                elif t > 1:
                    t = 1.0
                qx, qy = ax + t * dx, ay + t * dy
                d2 = (px - qx) ** 2 + (py - qy) ** 2
            if d2 > maxd:
                maxd = d2
                idx = i
        if maxd > tol2 and idx > a:
            keep[idx] = True
            stack.append((a, idx))
            stack.append((idx, b))
    out = [ring[i] for i in range(n) if keep[i]]
    return out if len(out) >= 4 else ring


def geom_bbox(geom):
    minx = miny = math.inf
    maxx = maxy = -math.inf

    def walk(c):
        nonlocal minx, miny, maxx, maxy
        if isinstance(c[0], (int, float)):
            x, y = c[0], c[1]
            if x < minx: minx = x
            if x > maxx: maxx = x
            if y < miny: miny = y
            if y > maxy: maxy = y
            return
        for it in c:
            walk(it)

    walk(geom["coordinates"])
    return minx, miny, maxx, maxy


def simplify_geom(geom, tol, decimals):
    """Return compact geometry dict {"t":"M"|"P","c":[...]}."""
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    # per-feature areas to filter tiny islands relative to the feature size
    ring_areas = []
    total = 0.0
    for poly in polys:
        for ring in poly:
            a = abs(ring_area(ring))
            ring_areas.append(a)
            total += a
    min_area = max(0.000012, total * 0.004)
    out_polys = []
    idx = 0
    for poly in polys:
        out_rings = []
        for ring in poly:
            a = ring_areas[idx]
            idx += 1
            if a < min_area and a < total * 0.5:
                continue
            simp = simplify_ring(ring, tol)
            if len(simp) < 4:
                continue
            rnd = [[round(p[0], decimals), round(p[1], decimals)] for p in simp]
            # drop consecutive duplicates created by rounding
            clean = [rnd[0]]
            for p in rnd[1:]:
                if p != clean[-1]:
                    clean.append(p)
            if len(clean) >= 4 and clean[0] == clean[-1]:
                out_rings.append(clean)
        if out_rings:
            out_polys.append(out_rings)
    if not out_polys:
        return None
    t = "M" if len(out_polys) > 1 else "P"
    if t == "P":
        return {"t": "P", "c": out_polys[0]}
    return {"t": "M", "c": out_polys}


def build_feature(adcode, name, prov_name, prov_adcode, geom, center, city_adcode):
    minx, miny, maxx, maxy = geom_bbox(geom)
    w, h = maxx - minx, maxy - miny
    diag = max(w, h)
    # adaptive tolerance: bigger units get coarser simplification, tiny districts stay detailed
    tol = min(0.03, max(0.0015, diag * 0.011))
    decimals = 3 if tol >= 0.004 else 4
    g = simplify_geom(geom, tol, decimals)
    if g is None:
        return None
    if not center:
        center = [(minx + maxx) / 2.0, (miny + maxy) / 2.0]
    # label radius: half of the larger bbox side (degrees) — used to decide when a label fits
    r = round(max(w, h) / 2.0, 3)
    return {
        "a": adcode,
        "n": name,
        "s": short_name(name),
        "p": prov_name,
        "pa": prov_adcode,
        "c": city_adcode,
        "ctr": [round(center[0], 4), round(center[1], 4)],
        "r": r,
        "g": g,
    }


def main():
    china = json.loads((BASE / "china.json").read_text(encoding="utf-8"))
    cities = json.loads((BASE / "cities.json").read_text(encoding="utf-8"))["cities"]
    city_codes = {int(c["adcode"]) for c in cities if c.get("adcode")}

    provs = []
    for f in china["features"]:
        p = f["properties"]
        name = p.get("name") or ""
        ad = p.get("adcode")
        if not name or not ad:
            continue
        provs.append((name, int(ad), f))

    def work(item):
        name, ad, f = item
        out = []
        if name in WHOLE_PROVINCE:
            props = f["properties"]
            ctr = props.get("center") or props.get("centroid")
            feat = build_feature(ad, name, name, ad, f["geometry"], ctr, ad)
            if feat:
                out.append(feat)
            return out
        try:
            data = fetch_raw(ad)
        except Exception as exc:  # noqa: BLE001
            print("FAIL", name, ad, exc)
            return out
        for cf in data.get("features", []):
            cp = cf.get("properties", {})
            cname = cp.get("name") or ""
            cad = cp.get("adcode")
            geom = cf.get("geometry")
            if not cname or not cad or not geom:
                continue
            ctr = cp.get("center") or cp.get("centroid")
            city_ad = SPECIAL_CITY.get(name, int(cad))
            feat = build_feature(int(cad), cname, name, ad, geom, ctr, city_ad)
            if feat:
                out.append(feat)
        return out

    feats = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for res in ex.map(work, provs):
            feats.extend(res)

    prov_order = {p[0]: i for i, p in enumerate(provs)}
    feats.sort(key=lambda x: (prov_order.get(x["p"], 99), x["a"]))

    # sanity: which city adcodes are not covered by any prefecture?
    covered = {x["c"] for x in feats}
    missing = sorted(c for c in city_codes if c not in covered)
    out_path = BASE / "prefectures.json"
    out_path.write_text(json.dumps({"features": feats}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    size_mb = out_path.stat().st_size / 1024 / 1024
    pts = 0

    def count(c):
        nonlocal pts
        if isinstance(c[0], (int, float)):
            pts += 1
            return
        for it in c:
            count(it)

    for x in feats:
        count(x["g"]["c"])
    print(f"provinces: {len(provs)}  prefectures: {len(feats)}  points: {pts}  size: {size_mb:.2f} MB")
    print("cities not covered by prefectures:", missing[:20], "count", len(missing))
    # distribution per province
    per = {}
    for x in feats:
        per[x["p"]] = per.get(x["p"], 0) + 1
    print("per province:", {k: per.get(k, 0) for k, _, _ in provs})
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
