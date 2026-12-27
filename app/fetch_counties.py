# -*- coding: utf-8 -*-
"""Fetch county-level (区县) boundaries for every prefecture from AMap DataV GeoAtlas.

Source: https://geo.datav.aliyun.com/areas_v3/bound/{prefecture_adcode}_full.json
Output: web/assets/counties/{prefecture_adcode}.json
  {"p": prefectureAdcode, "n": 桂林市, "pn": 广西壮族自治区,
   "features": [{"a": 450321, "n": "阳朔县", "s": "阳朔", "ctr": [lng, lat], "r": radiusDeg,
                 "g": {"t": "M"|"P", "c": [[[[lng,lat], ...]]]}}]}

Municipalities / SARs are skipped: their prefecture-level features already ARE districts.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent / "web" / "assets"
OUT_DIR = BASE / "counties"
CACHE = Path(__file__).resolve().parent / ".geo_cache" / "county"
CACHE.mkdir(parents=True, exist_ok=True)
OUT_DIR.mkdir(parents=True, exist_ok=True)

SKIP_PROVINCES = {"北京市", "天津市", "上海市", "重庆市", "香港特别行政区", "澳门特别行政区", "台湾省"}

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
    if n.endswith(("地区", "林区", "新区", "堂区")):
        return n[:-2]
    if n.endswith(("盟", "省", "市", "区", "县", "旗")):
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
            time.sleep(0.6 + attempt * 0.8)
    raise RuntimeError(f"fetch {adcode} failed: {last}")


def ring_area(ring):
    s = 0.0
    for i in range(len(ring) - 1):
        s += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    return s / 2.0


def simplify_ring(ring, tol):
    n = len(ring)
    if n <= 4 or tol <= 0:
        return ring
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    tol2 = tol * tol
    while stack:
        a, b = stack.pop()
        ax, ay = ring[a]
        bx, by = ring[b]
        dx, dy = bx - ax, by - ay
        den = dx * dx + dy * dy
        md, mi = -1.0, -1
        for i in range(a + 1, b):
            px, py = ring[i]
            if den == 0:
                d2 = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / den
                t = 0.0 if t < 0 else (1.0 if t > 1 else t)
                qx, qy = ax + t * dx, ay + t * dy
                d2 = (px - qx) ** 2 + (py - qy) ** 2
            if d2 > md:
                md, mi = d2, i
        if md > tol2 and mi > 0:
            keep[mi] = True
            stack.append((a, mi))
            stack.append((mi, b))
    return [ring[i] for i in range(n) if keep[i]]


def geom_bbox(geom):
    minx = miny = float("inf")
    maxx = maxy = float("-inf")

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
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    ring_areas = []
    total = 0.0
    for poly in polys:
        for ring in poly:
            a = abs(ring_area(ring))
            ring_areas.append(a)
            total += a
    min_area = max(0.000006, total * 0.003)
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
    if len(out_polys) == 1:
        return {"t": "P", "c": out_polys[0]}
    return {"t": "M", "c": out_polys}


def build_feature(cf):
    cp = cf.get("properties", {})
    name = (cp.get("name") or "").strip()
    adcode = cp.get("adcode")
    geom = cf.get("geometry")
    if not name or not adcode or not geom:
        return None
    minx, miny, maxx, maxy = geom_bbox(geom)
    w, h = maxx - minx, maxy - miny
    diag = max(w, h)
    # adaptive tolerance: counties are small, keep them detailed enough to recognise shapes
    tol = min(0.012, max(0.0008, diag * 0.010))
    decimals = 3 if tol >= 0.0025 else 4
    g = simplify_geom(geom, tol, decimals)
    if g is None:
        return None
    center = cp.get("center") or cp.get("centroid")
    if not center:
        center = [(minx + maxx) / 2.0, (miny + maxy) / 2.0]
    return {
        "a": int(adcode),
        "n": name,
        "s": short_name(name),
        "ctr": [round(center[0], 4), round(center[1], 4)],
        "r": round(max(w, h) / 2.0, 3),
        "g": g,
    }


def main():
    prefs = json.loads((BASE / "prefectures.json").read_text(encoding="utf-8"))["features"]
    # prefecture-level divisions that can have county children
    targets = {}
    for f in prefs:
        if f["p"] in SKIP_PROVINCES:
            continue
        if f["a"] != f["c"]:
            continue
        targets[int(f["a"])] = (f["n"], f["p"])
    print("prefecture targets:", len(targets))

    def work(item):
        ad, (pname, prov) = item
        try:
            data = fetch_raw(ad)
        except Exception as exc:  # noqa: BLE001
            return ad, None, str(exc)
        feats = []
        for cf in data.get("features", []):
            feat = build_feature(cf)
            if feat:
                feats.append(feat)
        if not feats:
            return ad, None, "no children"
        feats.sort(key=lambda x: x["a"])
        return ad, {"p": ad, "n": pname, "pn": prov, "features": feats}, None

    total_feats = 0
    total_bytes = 0
    missing = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for ad, doc, err in ex.map(work, list(targets.items())):
            if doc is None:
                missing.append((ad, targets[ad][0], err))
                continue
            out = OUT_DIR / f"{ad}.json"
            out.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            total_feats += len(doc["features"])
            total_bytes += out.stat().st_size

    print(f"files: {len(list(OUT_DIR.glob('*.json')))}  counties: {total_feats}  size: {total_bytes / 1024 / 1024:.2f} MB")
    print("skipped:", [(a, n, e) for a, n, e in missing])
    # sanity: 桂林 -> 阳朔
    gl = json.loads((OUT_DIR / "450300.json").read_text(encoding="utf-8"))
    print("桂林 children:", [(f["n"], f["s"], f["a"], f["ctr"]) for f in gl["features"]])
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
