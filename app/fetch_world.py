# -*- coding: utf-8 -*-
"""Fetch world country boundaries (Natural Earth 50m, public domain) and build world.json.

Output: web/assets/world.json — compact features for the 3D globe base layer:
  {"features": [{"n": 中文名, "e": English name, "c": [lng, lat] label point,
                 "r": label radius (deg), "k": label rank,
                 "g": {"t": "M"|"P", "c": [[[[lng,lat], ...]]]}}]}
"""
from __future__ import annotations

import json
import math
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent / "web" / "assets"
CACHE = Path(__file__).resolve().parent / ".geo_cache"
CACHE.mkdir(parents=True, exist_ok=True)

SOURCES = [
    ("50m", "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson"),
    ("110m", "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson"),
]
ZH_FIX = {"中华人民共和国": "中国"}


def fetch(name: str, url: str) -> dict:
    cache = CACHE / f"ne_{name}_countries.geojson"
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            pass
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    cache.write_bytes(raw)
    return json.loads(raw.decode("utf-8"))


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


def densify(ring, max_step=2.5):
    out = [ring[0]]
    for p in ring[1:]:
        q = out[-1]
        dx, dy = p[0] - q[0], p[1] - q[1]
        steps = int(max(abs(dx), abs(dy)) / max_step)
        if steps >= 1 and not (abs(dx) > 180 or abs(dy) > 90):
            for i in range(1, steps + 1):
                t = i / (steps + 1)
                out.append([q[0] + dx * t, q[1] + dy * t])
        out.append(p)
    return out


def simplify_geom(geom, tol, decimals, max_step=2.5):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    ring_areas = []
    total = 0.0
    for poly in polys:
        for ring in poly:
            a = abs(ring_area(ring))
            ring_areas.append(a)
            total += a
    min_area = max(0.0004, total * 0.0008)
    out_polys = []
    idx = 0
    for poly in polys:
        out_rings = []
        for ring in poly:
            a = ring_areas[idx]
            idx += 1
            if a < min_area and a < total * 0.4:
                continue
            simp = simplify_ring(ring, tol)
            if len(simp) < 4:
                continue
            simp = densify(simp, max_step)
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


def bbox_of(geom):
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


def main():
    src = None
    for name, url in SOURCES:
        try:
            src = fetch(name, url)
            print("source:", name, "features:", len(src["features"]))
            break
        except Exception as exc:  # noqa: BLE001
            print("fetch failed", name, exc)
    if not src:
        raise SystemExit("no world data")

    feats = []
    pts = 0
    for f in src["features"]:
        pr = f.get("properties", {})
        geom = f.get("geometry")
        if not geom:
            continue
        name_zh = (pr.get("NAME_ZH") or "").strip()
        name_en = (pr.get("NAME") or pr.get("ADMIN") or "").strip()
        name = ZH_FIX.get(name_zh, name_zh) or name_en
        minx, miny, maxx, maxy = bbox_of(geom)
        w, h = maxx - minx, maxy - miny
        diag = max(w, h)
        tol = min(0.12, max(0.02, diag * 0.006))
        decimals = 2 if tol >= 0.05 else 3
        g = simplify_geom(geom, tol, decimals, max_step=2.5)
        if g is None:
            continue
        lx = pr.get("LABEL_X")
        ly = pr.get("LABEL_Y")
        if lx is None or ly is None:
            lx, ly = (minx + maxx) / 2, (miny + maxy) / 2
        # some label points fall outside the polygon; fall back to bbox center
        if not (minx - 2 <= lx <= maxx + 2 and miny - 2 <= ly <= maxy + 2):
            lx, ly = (minx + maxx) / 2, (miny + maxy) / 2
        feats.append({
            "n": name, "e": name_en,
            "i": (pr.get("ADM0_A3") or pr.get("ISO_A3") or "").strip(),
            "c": [round(lx, 3), round(ly, 3)],
            "r": round(max(w, h) / 2.0, 3),
            "k": int(pr.get("LABELRANK") or 6),
            "g": g,
        })

        def cnt(c):
            nonlocal pts
            if isinstance(c[0], (int, float)):
                pts += 1
                return
            for it in c:
                cnt(it)

        cnt(g["c"])

    # big countries first for nicer border overlaps
    feats.sort(key=lambda x: -x["r"])
    out = BASE / "world.json"
    out.write_text(json.dumps({"features": feats}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"features: {len(feats)}  points: {pts}  size: {out.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
