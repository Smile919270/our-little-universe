# -*- coding: utf-8 -*-
"""Fetch global sub-national boundaries (GADM 4.1, non-commercial use) and build
compact offline assets for the globe map:

  web/assets/world_admin1.json         first-level divisions (states / provinces / prefectures ...)
  web/assets/world_admin2/{ISO3}.json  second-level divisions (counties / districts / municipalities ...)

Only countries/territories present in world.json are fetched; China (incl. HK/Macao/Taiwan)
is excluded because it already has its own detailed AMap DataV layers.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import re
import sys
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent / "web" / "assets"
CACHE = Path(__file__).resolve().parent / ".geo_cache"
GADM_CACHE = CACHE / "gadm"
GADM_CACHE.mkdir(parents=True, exist_ok=True)
OUT2 = BASE / "world_admin2"
OUT2.mkdir(parents=True, exist_ok=True)

# Natural Earth ADM0_A3 -> GADM ISO3 (only where they differ)
ISO_ALIAS = {
    "SDS": "SSD",   # South Sudan
    "KOS": "XKO",   # Kosovo
    "PSX": "PSE",   # Palestine
    "SAH": "ESH",   # Western Sahara
    "ATC": "AUS",   # Ashmore and Cartier Is. (covered by Australia)
    "IOA": "AUS",   # Indian Ocean Territories
}
SKIP_ISO = {"CHN", "HKG", "MAC", "TWN", "ATA"}

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def is_cjk(s: str) -> bool:
    return bool(CJK_RE.search(s or ""))


def pick_name(name: str, nl: str) -> str:
    """Prefer the native name when it is written in CJK (readable for Chinese users)."""
    name = (name or "").strip()
    nl = (nl or "").strip()
    if name.upper() in ("NA", "N/A"):
        name = ""
    if nl.upper() in ("NA", "N/A"):
        nl = ""
    if nl and is_cjk(nl):
        return nl
    return name


_CJK_SUFFIX = ("都", "府", "県", "縣", "省", "市", "区", "區", "郡", "町", "村", "州", "盟", "旗")
_LATIN_PREFIX = ("State of ", "Region of ", "Province of ", "Department of ", "County of ",
                 "Municipality of ", "Prefecture of ", "Republic of ")
_LATIN_SUFFIX = (" Prefecture", " Province", " State", " Region", " Department", " County",
                 " District", " Governorate", " Canton", " Voivodeship", " Autonomous Region",
                 " Oblast", " Krai", " Republic", " Parish", " Commune", " Arrondissement",
                 " Municipality", " Subprefecture", " Division", " Governorate", " Rayon",
                 " Wilaya", " Province", " Regency", " City")


def short_name(name: str) -> str:
    n = (name or "").strip()
    if not n:
        return n
    if is_cjk(n):
        if len(n) > 2 and n.endswith(_CJK_SUFFIX):
            s = n[:-1]
            if len(s) >= 2:
                return s
        return n
    s = n
    for p in _LATIN_PREFIX:
        if s.startswith(p) and len(s) > len(p) + 1:
            s = s[len(p):]
            break
    changed = True
    while changed:
        changed = False
        for suf in _LATIN_SUFFIX:
            if s.endswith(suf) and len(s) > len(suf) + 1:
                s = s[: -len(suf)].strip()
                changed = True
                break
    return s or n


# ── geometry helpers ─────────────────────────────────────────
def ring_area(ring):
    s = 0.0
    for i in range(len(ring) - 1):
        s += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    return s / 2.0


def ring_centroid(ring):
    a = 0.0
    cx = cy = 0.0
    for i in range(len(ring) - 1):
        x0, y0 = ring[i][0], ring[i][1]
        x1, y1 = ring[i + 1][0], ring[i + 1][1]
        f = x0 * y1 - x1 * y0
        a += f
        cx += (x0 + x1) * f
        cy += (y0 + y1) * f
    if abs(a) < 1e-12:
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        return [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2]
    a *= 0.5
    return [cx / (6 * a), cy / (6 * a)]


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
        if b <= a + 1:
            continue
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
    out = [ring[i] for i in range(n) if keep[i]]
    return out if len(out) >= 4 else ring


def geom_bbox(geom):
    minx = miny = math.inf
    maxx = maxy = -math.inf

    def walk(c):
        nonlocal minx, miny, maxx, maxy
        if isinstance(c[0], (int, float)):
            x, y = c[0], c[1]
            if x < minx:
                minx = x
            if x > maxx:
                maxx = x
            if y < miny:
                miny = y
            if y > maxy:
                maxy = y
            return
        for it in c:
            walk(it)

    walk(geom["coordinates"])
    return minx, miny, maxx, maxy


def largest_centroid(geom):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    best_a = -1.0
    best = None
    for poly in polys:
        if not poly:
            continue
        ring = poly[0]
        a = abs(ring_area(ring))
        if a > best_a:
            best_a = a
            best = ring
    if not best:
        return None
    return ring_centroid(best)


def simplify_geom(geom, tol, decimals, min_frac=0.003, min_abs=6e-6):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    ring_areas = []
    total = 0.0
    for poly in polys:
        for ring in poly:
            a = abs(ring_area(ring))
            ring_areas.append(a)
            total += a
    min_area = max(min_abs, total * min_frac)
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


def fetch_gadm(giso: str, level: int) -> dict | None:
    jpath = GADM_CACHE / f"{giso}_{level}.json"
    if jpath.exists():
        try:
            return json.loads(jpath.read_text(encoding="utf-8"))
        except Exception:
            pass
    url = f"https://geodata.ucdavis.edu/gadm/gadm4.1/json/gadm41_{giso}_{level}.json.zip"
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=90) as r:
                raw = r.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                names = [n for n in zf.namelist() if n.lower().endswith(".json")]
                if not names:
                    raise RuntimeError("zip has no json")
                data = zf.read(names[0])
            jpath.write_bytes(data)
            return json.loads(data.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", None)
            if code == 404:
                return None
            last = exc
            time.sleep(0.8 + attempt)
    print(f"  WARN {giso} L{level} failed: {last}", flush=True)
    return None


def build_admin1(giso: str, country_zh: str, raw: dict):
    feats = []
    for f in raw.get("features", []):
        pr = f.get("properties", {})
        geom = f.get("geometry")
        if not geom:
            continue
        if "waterbody" in ((pr.get("TYPE_1") or "") + " " + (pr.get("ENGTYPE_1") or "")).lower():
            continue
        name = pick_name(pr.get("NAME_1"), pr.get("NL_NAME_1"))
        if not name:
            continue
        minx, miny, maxx, maxy = geom_bbox(geom)
        w, h = maxx - minx, maxy - miny
        diag = max(w, h)
        tol = min(0.05, max(0.004, diag * 0.006))
        decimals = 2 if tol >= 0.012 else 3
        g = simplify_geom(geom, tol, decimals, min_frac=0.002, min_abs=8e-6)
        if g is None:
            continue
        ctr = largest_centroid(geom) or [(minx + maxx) / 2, (miny + maxy) / 2]
        gid = pr.get("GID_1") or f"{giso}.{len(feats)}"
        feats.append({
            "id": gid,
            "i": giso,
            "n": name,
            "s": short_name(name),
            "c": country_zh,
            "ctr": [round(ctr[0], 3), round(ctr[1], 3)],
            "r": round(max(w, h) / 2.0, 3),
            "g": g,
        })
    return feats


def build_admin2(giso: str, raw: dict, parent_names: dict):
    feats = []
    for f in raw.get("features", []):
        pr = f.get("properties", {})
        geom = f.get("geometry")
        if not geom:
            continue
        if "waterbody" in ((pr.get("TYPE_2") or "") + " " + (pr.get("ENGTYPE_2") or "")).lower():
            continue
        name = pick_name(pr.get("NAME_2"), pr.get("NL_NAME_2"))
        if not name:
            continue
        minx, miny, maxx, maxy = geom_bbox(geom)
        w, h = maxx - minx, maxy - miny
        diag = max(w, h)
        tol = min(0.02, max(0.002, diag * 0.02))
        decimals = 2 if tol >= 0.006 else 3
        g = simplify_geom(geom, tol, decimals, min_frac=0.01, min_abs=1e-5)
        if g is None:
            continue
        ctr = largest_centroid(geom) or [(minx + maxx) / 2, (miny + maxy) / 2]
        gid1 = pr.get("GID_1") or ""
        p1 = parent_names.get(gid1) or pick_name(pr.get("NAME_1"), pr.get("NL_NAME_1"))
        feats.append({
            "id": pr.get("GID_2") or f"{giso}.{len(feats)}",
            "n": name,
            "s": short_name(name),
            "p": p1,
            "ctr": [round(ctr[0], 3), round(ctr[1], 3)],
            "r": round(max(w, h) / 2.0, 3),
            "g": g,
        })
    return feats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iso", default="", help="comma separated ISO3 list for a quick test")
    ap.add_argument("--out", default="", help="test output directory")
    args = ap.parse_args()

    world = json.loads((BASE / "world.json").read_text(encoding="utf-8"))["features"]
    countries = []
    seen = set()
    for f in world:
        iso = (f.get("i") or "").strip()
        if not iso or iso in SKIP_ISO:
            continue
        giso = ISO_ALIAS.get(iso, iso)
        if giso in seen:
            continue
        seen.add(giso)
        countries.append((giso, iso, f.get("n") or f.get("e") or iso))
    if args.iso:
        want = set(args.iso.split(","))
        countries = [c for c in countries if c[0] in want or c[1] in want]
    print("countries:", len(countries), flush=True)

    out_base = Path(args.out) if args.out else BASE
    out2 = out_base / "world_admin2"
    out2.mkdir(parents=True, exist_ok=True)

    def work(item):
        giso, ne_iso, zh = item
        raw1 = fetch_gadm(giso, 1)
        if not raw1:
            return giso, zh, [], None, 0
        a1 = build_admin1(giso, zh, raw1)
        parent = {f["id"]: f["n"] for f in a1}
        raw2 = fetch_gadm(giso, 2)
        a2 = []
        if raw2:
            a2 = build_admin2(giso, raw2, parent)
            if a2:
                doc = {"i": giso, "c": zh, "features": a2}
                (out2 / f"{giso}.json").write_text(
                    json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return giso, zh, a1, (len(a2) if a2 else 0), len(a2)

    all1 = []
    total2 = 0
    files2 = 0
    has2 = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=8) as ex:
        for giso, zh, a1, _, n2 in ex.map(work, countries):
            all1.extend(a1)
            if n2:
                total2 += n2
                files2 += 1
                has2.append(giso)
            print(f"  {giso} {zh}: L1={len(a1)} L2={n2}", flush=True)

    # country order: big features first for nicer border overlaps
    all1.sort(key=lambda x: -x["r"])
    out1 = out_base / "world_admin1.json"
    out1.write_text(json.dumps({"features": all1, "c2": sorted(has2)}, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8")
    size1 = out1.stat().st_size / 1024 / 1024
    size2 = sum(p.stat().st_size for p in out2.glob("*.json")) / 1024 / 1024
    print(f"done in {time.time() - t0:.1f}s  admin1: {len(all1)} features {size1:.2f} MB  "
          f"admin2: {total2} features in {files2} files {size2:.2f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
