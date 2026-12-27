# -*- coding: utf-8 -*-
"""Generate shareable footprint poster PNGs with Pillow (global map, theme aware)."""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from store import country_of

W, H = 1080, 1440
HEART_PATH = "M12 21s-7.5-4.8-7.5-10.4A4.1 4.1 0 0 1 12 8a4.1 4.1 0 0 1 7.5 2.6C19.5 16.2 12 21 12 21z"

PALETTES = {
    "rose": {
        "bg": ["#FFF7F2", "#FFEAEE", "#FFDCE8"], "card": "#FFFDFB", "line": "#F6D8D8",
        "ink": "#3B1B2A", "soft": "#6B4450", "muted": "#8A5A68", "rose": "#D62F5C", "deep": "#C92E58",
        "ocean": "#FDF3F7", "land": "#FFFBF8", "land_line": "#E8C3CC",
        "visited": "#FFD2DA", "visited_line": "#EE7F9C", "label": "#5A2A3A", "halo": "#FFFDF9",
        "chip": "#FFFDFB", "chip_line": "#F6D8D8", "blob1": (255, 190, 210, 90), "blob2": (255, 214, 170, 95),
    },
    "peach": {
        "bg": ["#FFF9F0", "#FFEFE0", "#FFE3CE"], "card": "#FFFDF8", "line": "#F8DFC8",
        "ink": "#4A2A1E", "soft": "#7A4E3A", "muted": "#8B6653", "rose": "#C24A1E", "deep": "#B8431A",
        "ocean": "#FFF4E8", "land": "#FFFCF7", "land_line": "#F0D2B8",
        "visited": "#FFD9B8", "visited_line": "#E88A54", "label": "#5A3220", "halo": "#FFFDF8",
        "chip": "#FFFDF8", "chip_line": "#F8DFC8", "blob1": (255, 200, 160, 95), "blob2": (255, 222, 170, 95),
    },
    "dusk": {
        "bg": ["#1B0E17", "#24131E", "#311A29"], "card": "#2E1A26", "line": "#4A2A3A",
        "ink": "#FBEFF2", "soft": "#E3BFCB", "muted": "#B58D9B", "rose": "#FF9DB8", "deep": "#FF9DB8",
        "ocean": "#2B1626", "land": "#3B2233", "land_line": "#5A3348",
        "visited": "#7A3A55", "visited_line": "#FF9DB8", "label": "#FBEFF2", "halo": "#2E1A26",
        "chip": "#2E1A26", "chip_line": "#4A2A3A", "blob1": (120, 40, 80, 80), "blob2": (90, 50, 100, 70),
    },
    "taro": {
        "bg": ["#FAF6FF", "#F3EBFF", "#EADCFA"], "card": "#FFFDFF", "line": "#E8D9F5",
        "ink": "#35254A", "soft": "#5E4A78", "muted": "#756490", "rose": "#8548BC", "deep": "#7B3FB3",
        "ocean": "#F6EEFE", "land": "#FFFCFE", "land_line": "#DEC8EE",
        "visited": "#E6CFF8", "visited_line": "#B47BE0", "label": "#3E2A58", "halo": "#FFFDFF",
        "chip": "#FFFDFF", "chip_line": "#E8D9F5", "blob1": (214, 180, 250, 95), "blob2": (255, 205, 190, 90),
    },
}

FALLBACK_QUOTES = [
    ("喜欢你，是我做过最确定的事。", "阿林"),
    ("世界那么大，我只想和你一起把日子过小。", "小雨"),
    ("和你在一起之后，普通的日子都变得值得纪念。", "阿林"),
]


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _font(size, kind="serif"):
    paths = {
        "serif": [r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\STSONG.TTF"],
        "serifb": [r"C:\Windows\Fonts\simsun.ttc"],
        "sans": [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"],
        "sansb": [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"],
        "kai": [r"C:\Windows\Fonts\simkai.ttf", r"C:\Windows\Fonts\STKAITI.TTF"],
        "script": [r"C:\Windows\Fonts\segoesc.ttf", r"C:\Windows\Fonts\segoepr.ttf"],
    }
    for p in paths.get(kind, paths["serif"]):
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _gradient(w, h, stops):
    stops = [(p, _hex(c)) for p, c in stops]
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        for i in range(len(stops) - 1):
            p0, c0 = stops[i]
            p1, c1 = stops[i + 1]
            if p0 <= t <= p1:
                k = (t - p0) / max(1e-6, p1 - p0)
                col = tuple(int(c0[j] + (c1[j] - c0[j]) * k) for j in range(3))
                d.line([(0, y), (w, y)], fill=col)
                break
        else:
            d.line([(0, y), (w, y)], fill=stops[-1][1])
    return img


def _heart_points(cx, cy, size, n=80):
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * size / 16, cy - y * size / 16))
    return pts


def _draw_heart(d, cx, cy, size, fill, outline=None, width=0):
    pts = _heart_points(cx, cy, size)
    d.polygon(pts, fill=fill)
    if outline:
        d.line(pts + [pts[0]], fill=outline, width=width, joint="curve")


def _merc(lng, lat):
    lat = max(-84.0, min(84.0, lat))
    return math.radians(lng), math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def _dashed_polyline(d, pts, fill, width=5, dash=14, gap=10):
    for i in range(len(pts) - 1):
        x1, y1 = pts[i]
        x2, y2 = pts[i + 1]
        dist = math.hypot(x2 - x1, y2 - y1)
        if dist < 1:
            continue
        ux, uy = (x2 - x1) / dist, (y2 - y1) / dist
        pos = 0.0
        while pos < dist:
            a = pos
            b = min(dist, pos + dash)
            d.line([(x1 + ux * a, y1 + uy * a), (x1 + ux * b, y1 + uy * b)], fill=fill, width=width)
            pos += dash + gap


def _fmt_date(s):
    if not s:
        return ""
    return s.replace("-", ".")


def _wrap_text(d, text, font, max_width, max_lines=2):
    lines, cur = [], ""
    for ch in str(text):
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if d.textlength(cur + ch, font=font) > max_width and cur:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                break
        else:
            cur += ch
    if len(lines) < max_lines and cur:
        lines.append(cur)
    if len(lines) == max_lines and len("".join(lines)) < len(str(text)):
        last = lines[-1]
        while last and d.textlength(last + "…", font=font) > max_width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def _draw_world_map(d, geo, visited, pal, box, proj):
    cx0, cy0, cw, ch = box
    # ocean card
    d.rounded_rectangle([cx0 + 24, cy0 + 62, cx0 + cw - 24, cy0 + ch - 40], radius=26, fill=_hex(pal["ocean"]))
    land, land_line = _hex(pal["land"]), _hex(pal["land_line"])
    vis_fill, vis_line = _hex(pal["visited"]), _hex(pal["visited_line"])
    for f in geo.get("features", []):
        name = f.get("n", "")
        if name in ("南极洲", "Antarctica"):
            continue
        g = f.get("g") or {}
        if g.get("t"):
            polys_raw = g.get("c") if g.get("t") == "M" else [g.get("c")]
        else:
            t = g.get("type")
            c = g.get("coordinates")
            polys_raw = c if t == "MultiPolygon" else ([c] if t == "Polygon" else [])
        is_vis = name in visited
        fill = vis_fill if is_vis else land
        outline = vis_line if is_vis else land_line
        width = 2 if is_vis else 1
        for poly in polys_raw or []:
            for ring in poly or []:
                if not ring or len(ring) < 3:
                    continue
                pts = []
                for p in ring:
                    if not isinstance(p, (list, tuple)) or len(p) < 2:
                        continue
                    lng, lat = p[0], p[1]
                    if lat < -58 or lat > 84:
                        lat = max(-58.0, min(84.0, lat))
                    pts.append(proj(lng, lat))
                if len(pts) >= 3:
                    d.polygon(pts, fill=fill)
                    d.line(pts + [pts[0]], fill=outline, width=width, joint="curve")


def _make_classic(store, geo_path: Path, out_path: Path) -> Path:
    state = store.get_state()
    s = state["settings"]
    cities = state["cities"]
    stats = state["stats"]
    today = state["today"]
    start = s.get("startDate", "")
    d0 = date.fromisoformat(start)
    d1 = date.fromisoformat(today)
    days = (d1 - d0).days + 1
    theme = s.get("theme") or "rose"
    pal = PALETTES.get(theme, PALETTES["rose"])

    img = _gradient(W, H, [(0.0, pal["bg"][0]), (0.42, pal["bg"][1]), (1.0, pal["bg"][2])]).convert("RGBA")
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.ellipse([-140, -160, 360, 320], fill=pal["blob1"])
    ld.ellipse([760, 1180, 1260, 1640], fill=pal["blob2"])
    layer = layer.filter(ImageFilter.GaussianBlur(60))
    img.alpha_composite(layer)

    rose = _hex(pal["rose"])
    deco = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dd = ImageDraw.Draw(deco)
    _draw_heart(dd, 980, 120, 150, (*rose, 22))
    _draw_heart(dd, 80, 1340, 190, (*rose, 20))
    _draw_heart(dd, 985, 720, 60, (*rose, 26))
    img.alpha_composite(deco)

    d = ImageDraw.Draw(img)
    ink, deep, soft, muted = _hex(pal["ink"]), _hex(pal["deep"]), _hex(pal["soft"]), _hex(pal["muted"])
    card, line = _hex(pal["card"]), _hex(pal["line"])

    # ── header ──
    f_names = _font(50, "serif")
    names = f"{s.get('recipient', '')}  &  {s.get('sender', '')}"
    tw = d.textlength(names, font=f_names)
    _draw_heart(d, W / 2 - tw / 2 - 34, 84, 22, rose)
    _draw_heart(d, W / 2 + tw / 2 + 34, 84, 22, rose)
    d.text((W / 2, 84), names, font=f_names, fill=ink, anchor="mm")

    f_scr, f_cn = _font(26, "script"), _font(22, "serif")
    head_l, head_r = "Our Story", "  ·  恋爱日志"
    hw = d.textlength(head_l, font=f_scr) + d.textlength(head_r, font=f_cn)
    hx = W / 2 - hw / 2
    d.text((hx, 132), head_l, font=f_scr, fill=rose, anchor="lm")
    d.text((hx + d.textlength(head_l, font=f_scr), 132), head_r, font=f_cn, fill=rose, anchor="lm")

    f_days = _font(64, "serif")
    days_text = f"在一起第 {days} 天"
    tw = d.textlength(days_text, font=f_days)
    d.text((W / 2 + 8, 208), days_text, font=f_days, fill=deep, anchor="mm")
    _draw_heart(d, W / 2 - tw / 2 - 26, 206, 24, rose)

    f_sub = _font(22, "sans")
    sub = f"从 {_fmt_date(start)} 到 {_fmt_date(today)}  ·  已点亮 {stats['cities']} 座城市  ·  {stats['km']:,} 公里"
    d.text((W / 2, 268), sub, font=f_sub, fill=muted, anchor="mm")

    # ── map card ──
    cx0, cy0, cw, ch, rad = 56, 318, 968, 700, 38
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([cx0, cy0 + 16, cx0 + cw, cy0 + ch + 16], radius=rad, fill=(*rose, 70))
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    img.alpha_composite(shadow)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([cx0, cy0, cx0 + cw, cy0 + ch], radius=rad, fill=card, outline=line, width=2)

    geo = json.loads(Path(geo_path).read_text(encoding="utf-8"))
    # global Mercator projection, cropped to inhabited latitudes
    lon0, lon1 = -180.0, 180.0
    lat0, lat1 = -58.0, 84.0
    x_min, y_min = _merc(lon0, lat0)[0], _merc(0, lat0)[1]
    x_max, y_max = _merc(lon1, lat1)[0], _merc(0, lat1)[1]
    pad_x, pad_y = 56, 92
    scale = min((cw - 2 * pad_x) / (x_max - x_min), (ch - 2 * pad_y) / (y_max - y_min))
    off_x = cx0 + (cw - (x_max - x_min) * scale) / 2
    off_y = cy0 + 52 + (ch - 52 - 36 - (y_max - y_min) * scale) / 2

    def proj(lng, lat):
        x, y = _merc(lng, lat)
        return off_x + (x - x_min) * scale, off_y + (y_max - y) * scale

    visited_countries = {country_of(c.get("province")) for c in cities if c.get("province")}
    _draw_world_map(d, geo, visited_countries, pal, (cx0, cy0, cw, ch), proj)

    ordered = sorted([c for c in cities if c.get("lng") is not None], key=lambda c: (c.get("date") or "", c.get("id") or 0))
    route_pts = [proj(c["lng"], c["lat"]) for c in ordered]
    if len(ordered) >= 2:
        segs, cur = [], [route_pts[0]]
        for i in range(1, len(route_pts)):
            if abs(route_pts[i][0] - route_pts[i - 1][0]) > cw * 0.5:
                if len(cur) > 1:
                    segs.append(cur)
                cur = [route_pts[i]]
            else:
                cur.append(route_pts[i])
        if len(cur) > 1:
            segs.append(cur)
        for seg in segs:
            _dashed_polyline(d, seg, _hex(pal["halo"]), width=11, dash=16, gap=10)
            _dashed_polyline(d, seg, _hex(pal["rose"]), width=6, dash=16, gap=10)

    f_city = _font(20, "sansb")
    candidates = [(0, 26), (0, -22), (28, 6), (-28, 6), (30, 26), (-30, 26), (30, -20), (-30, -20),
                  (0, 46), (0, -42), (48, 4), (-48, 4), (46, 28), (-46, 28), (46, -24), (-46, -24),
                  (0, 64), (0, -58), (66, 4), (-66, 4)]
    pts = [proj(c["lng"], c["lat"]) for c in ordered]
    placed = [(x - 12, y - 12, x + 12, y + 12) for x, y in pts]
    for i, c in enumerate(ordered):
        x, y = pts[i]
        _draw_heart(d, x, y, 17, _hex(pal["halo"]))
        _draw_heart(d, x, y, 13, rose)
        chosen = None
        for dx, dy in candidates:
            bb = d.textbbox((x + dx, y + dy), c["name"], font=f_city, anchor="mm", stroke_width=4)
            if bb[0] < cx0 + 16 or bb[2] > cx0 + cw - 16 or bb[1] < cy0 + 64 or bb[3] > cy0 + ch - 38:
                continue
            if any(not (bb[2] < b[0] or bb[0] > b[2] or bb[3] < b[1] or bb[1] > b[3]) for b in placed):
                continue
            chosen = (dx, dy, bb)
            break
        if not chosen:
            dx, dy = candidates[i % len(candidates)]
            bb = d.textbbox((x + dx, y + dy), c["name"], font=f_city, anchor="mm", stroke_width=4)
            chosen = (dx, dy, bb)
        placed.append(chosen[2])
        d.text((x + chosen[0], y + chosen[1]), c["name"], font=f_city, fill=_hex(pal["label"]), anchor="mm",
               stroke_width=4, stroke_fill=_hex(pal["halo"]))

    # map header label + attribution
    f_map_t = _font(24, "serif")
    d.text((cx0 + 40, cy0 + 40), "我们的足迹地图", font=f_map_t, fill=ink, anchor="lm")
    d.text((cx0 + 40 + d.textlength("我们的足迹地图", font=f_map_t) + 14, cy0 + 42), "OUR FOOTPRINT MAP",
           font=_font(15, "sans"), fill=muted, anchor="lm")
    d.text((cx0 + cw - 30, cy0 + ch - 22),
           "底图：Natural Earth 全球国家边界 · 高德 DataV.GeoAtlas 中国省 / 地级 / 区县边界 · GADM 4.1 国外行政区",
           font=_font(13, "sans"), fill=muted, anchor="rm")

    # ── stats chips ──
    stats_items = [
        (str(stats["cities"]), "座城市"),
        (str(stats.get("countries", 0)), "个国家"),
        (f"{stats['km']:,}", "公里红线"),
        (str(stats["photos"]), "张照片"),
    ]
    chip_y, chip_h, gap = 1052, 112, 18
    chip_w = (968 - gap * 3) / 4
    f_num, f_lab = _font(46, "serif"), _font(20, "sans")
    for i, (num, lab) in enumerate(stats_items):
        x0 = 56 + i * (chip_w + gap)
        d.rounded_rectangle([x0, chip_y, x0 + chip_w, chip_y + chip_h], radius=26, fill=card, outline=line, width=2)
        d.text((x0 + chip_w / 2, chip_y + 42), num, font=f_num, fill=deep, anchor="mm")
        d.text((x0 + chip_w / 2, chip_y + 84), lab, font=f_lab, fill=muted, anchor="mm")

    # ── quote (latest note, else fallback) ──
    notes = state.get("notes") or []
    if notes and (notes[0].get("text") or "").strip():
        quote, author = notes[0]["text"].strip(), notes[0].get("author") or ""
    else:
        quote, author = FALLBACK_QUOTES[days % len(FALLBACK_QUOTES)]
    f_q = _font(34, "kai")
    qlines = _wrap_text(d, f"“{quote}”", f_q, 880, max_lines=2)
    qy = 1218 if len(qlines) == 1 else 1206
    for i, ql in enumerate(qlines):
        d.text((W / 2, qy + i * 42), ql, font=f_q, fill=_hex(pal["label"]), anchor="mm")
    d.text((W / 2, qy + len(qlines) * 42 + 6), f"— {author} · 今日情话" if author else "— 今日情话",
           font=_font(20, "sans"), fill=rose, anchor="mm")

    # ── footer ──
    foot = f"恋爱日志 v{state['version']}  ·  生成于 {_fmt_date(today)}"
    d.text((W / 2, 1372), foot, font=_font(19, "sans"), fill=muted, anchor="mm")
    _draw_heart(d, W / 2 - d.textlength(foot, font=_font(19, "sans")) / 2 - 26, 1372, 11, rose)
    _draw_heart(d, W / 2 + d.textlength(foot, font=_font(19, "sans")) / 2 + 26, 1372, 11, rose)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


# ───────────── v1.1: shared header / quote / footer + wrapped & moments templates ─────────────

def _new_canvas(pal, h=None):
    hh = int(h or H)
    img = _gradient(W, hh, [(0.0, pal["bg"][0]), (0.42, pal["bg"][1]), (1.0, pal["bg"][2])]).convert("RGBA")
    layer = Image.new("RGBA", (W, hh), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.ellipse([-140, -160, 360, 320], fill=pal["blob1"])
    ld.ellipse([760, hh - 260, 1260, hh + 200], fill=pal["blob2"])
    layer = layer.filter(ImageFilter.GaussianBlur(60))
    img.alpha_composite(layer)
    rose = _hex(pal["rose"])
    deco = Image.new("RGBA", (W, hh), (0, 0, 0, 0))
    dd = ImageDraw.Draw(deco)
    _draw_heart(dd, 980, 120, 150, (*rose, 22))
    _draw_heart(dd, 80, hh - 100, 190, (*rose, 20))
    _draw_heart(dd, 985, hh // 2, 60, (*rose, 26))
    img.alpha_composite(deco)
    d = ImageDraw.Draw(img)
    return img, d


def _draw_header(d, pal, state, days, sub_text):
    s = state["settings"]
    rose, ink, deep, muted = _hex(pal["rose"]), _hex(pal["ink"]), _hex(pal["deep"]), _hex(pal["muted"])
    f_names = _font(50, "serif")
    names = f"{s.get('recipient', '')}  &  {s.get('sender', '')}"
    tw = d.textlength(names, font=f_names)
    _draw_heart(d, W / 2 - tw / 2 - 34, 84, 22, rose)
    _draw_heart(d, W / 2 + tw / 2 + 34, 84, 22, rose)
    d.text((W / 2, 84), names, font=f_names, fill=ink, anchor="mm")
    f_scr, f_cn = _font(26, "script"), _font(22, "serif")
    head_l, head_r = "Our Story", "  ·  恋爱日志"
    hw = d.textlength(head_l, font=f_scr) + d.textlength(head_r, font=f_cn)
    hx = W / 2 - hw / 2
    d.text((hx, 132), head_l, font=f_scr, fill=rose, anchor="lm")
    d.text((hx + d.textlength(head_l, font=f_scr), 132), head_r, font=f_cn, fill=rose, anchor="lm")
    f_days = _font(64, "serif")
    days_text = f"在一起第 {days} 天"
    tw = d.textlength(days_text, font=f_days)
    d.text((W / 2 + 8, 208), days_text, font=f_days, fill=deep, anchor="mm")
    _draw_heart(d, W / 2 - tw / 2 - 26, 206, 24, rose)
    d.text((W / 2, 268), sub_text, font=_font(22, "sans"), fill=muted, anchor="mm")


def _draw_quote(d, pal, state, y=1218, max_width=880):
    rose, label = _hex(pal["rose"]), _hex(pal["label"])
    notes = state.get("notes") or []
    if notes and (notes[0].get("text") or "").strip():
        quote, author = notes[0]["text"].strip(), notes[0].get("author") or ""
    else:
        quote, author = FALLBACK_QUOTES[(state.get("_days") or 0) % len(FALLBACK_QUOTES)]
    f_q = _font(34, "kai")
    qlines = _wrap_text(d, f"“{quote}”", f_q, max_width, max_lines=2)
    qy = y if len(qlines) == 1 else y - 12
    for i, ql in enumerate(qlines):
        d.text((W / 2, qy + i * 42), ql, font=f_q, fill=label, anchor="mm")
    d.text((W / 2, qy + len(qlines) * 42 + 6), f"— {author} · 今日情话" if author else "— 今日情话",
           font=_font(20, "sans"), fill=rose, anchor="mm")


def _draw_footer(d, pal, state, y=1372):
    rose, muted = _hex(pal["rose"]), _hex(pal["muted"])
    foot = f"恋爱日志 v{state['version']}  ·  生成于 {_fmt_date(state['today'])}"
    f_foot = _font(19, "sans")
    d.text((W / 2, y), foot, font=f_foot, fill=muted, anchor="mm")
    _draw_heart(d, W / 2 - d.textlength(foot, font=f_foot) / 2 - 26, y, 11, rose)
    _draw_heart(d, W / 2 + d.textlength(foot, font=f_foot) / 2 + 26, y, 11, rose)


def _rounded_mask(w, h, rad):
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w, h], radius=rad, fill=255)
    return m


def _make_wrapped(store, out_path: Path, year=None) -> Path:
    state = store.get_state()
    wrapped = store.wrapped(year)
    s = state["settings"]
    pal = PALETTES.get(s.get("theme") or "rose", PALETTES["rose"])
    days = (date.fromisoformat(state["today"]) - date.fromisoformat(s.get("startDate", state["today"]))).days + 1
    state["_days"] = days
    img, d = _new_canvas(pal)
    rose, ink, deep, muted, card, line, soft = (_hex(pal["rose"]), _hex(pal["ink"]), _hex(pal["deep"]),
                                                _hex(pal["muted"]), _hex(pal["card"]), _hex(pal["line"]), _hex(pal["soft"]))
    _draw_header(d, pal, state, days, f"从 {_fmt_date(s.get('startDate', ''))} 到 {_fmt_date(state['today'])}  ·  {wrapped['year']} 年的我们")

    def panel(x0, y0, w, h, rad=30, fill=None):
        d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=rad, fill=fill or card, outline=line, width=2)

    # hero
    panel(56, 316, 968, 190)
    d.text((104, 366), str(wrapped["daysTogether"]), font=_font(86, "serif"), fill=deep, anchor="lm")
    d.text((104, 438), f"{wrapped['year']} 年一起走过（天）", font=_font(21, "sans"), fill=muted, anchor="lm")
    d.line([(420, 352), (420, 470)], fill=line, width=2)
    d.text((456, 366), f"这一年，我们点亮了 {wrapped['cityCount']} 座城市", font=_font(26, "serif"), fill=ink, anchor="lm")
    d.text((456, 412), f"走过 {wrapped['countryCount']} 个国家 · {wrapped['provinceCount']} 个省 / 州 · {wrapped['km']:,} 公里",
           font=_font(20, "sans"), fill=soft, anchor="lm")
    d.text((456, 452), f"记录了 {wrapped['momentCount']} 条回忆 · {wrapped['noteCount']} 句情话 · {wrapped['dailyDays']} 天每日一问",
           font=_font(20, "sans"), fill=soft, anchor="lm")

    # six stats
    stats = [
        (str(wrapped["cityCount"]), "座城市"), (str(wrapped["photoCount"]), "张照片"),
        (str(wrapped["momentCount"]), "条回忆碎片"), (str(wrapped["wishDoneCount"]), "个心愿达成"),
        (str(wrapped["dailyDays"]), "天每日一问"), (str(wrapped["noteCount"]), "句情话"),
    ]
    gy0, gap = 526, 18
    cw = (968 - gap * 2) / 3
    for i, (num, lab) in enumerate(stats):
        r, c = divmod(i, 3)
        x0 = 56 + c * (cw + gap)
        y0 = gy0 + r * 112
        panel(x0, y0, cw, 98, rad=24)
        d.text((x0 + cw / 2, y0 + 38), num, font=_font(44, "serif"), fill=deep, anchor="mm")
        d.text((x0 + cw / 2, y0 + 76), lab, font=_font(18, "sans"), fill=muted, anchor="mm")

    # places
    py0 = 766
    panel(56, py0, 968, 196)
    d.text((92, py0 + 38), "今年去过的地方", font=_font(24, "serif"), fill=ink, anchor="lm")
    cities = wrapped["cities"]
    if cities:
        cols = [cities[:len(cities) // 2 + len(cities) % 2], cities[len(cities) // 2 + len(cities) % 2:]]
        for ci, group in enumerate(cols):
            for j, c in enumerate(group[:6]):
                x = 92 + ci * 450
                y = py0 + 82 + j * 32
                _draw_heart(d, x + 8, y, 9, rose)
                d.text((x + 28, y), c["name"], font=_font(21, "sansb"), fill=ink, anchor="lm")
                d.text((x + 170, y), _fmt_date(c["date"]), font=_font(17, "sans"), fill=muted, anchor="lm")
    else:
        d.text((92, py0 + 100), "这一年还没有点亮新的城市，下一站想去哪里？", font=_font(21, "sans"), fill=muted, anchor="lm")

    # best city + tags
    by0 = 978
    panel(56, by0, 468, 126)
    d.text((88, by0 + 32), "今年最心动", font=_font(19, "sans"), fill=muted, anchor="lm")
    if wrapped.get("bestCity"):
        bc = wrapped["bestCity"]
        d.text((88, by0 + 72), bc["name"], font=_font(32, "serif"), fill=ink, anchor="lm")
        name_w = d.textlength(bc["name"], font=_font(32, "serif"))
        rating = max(0, min(5, int(bc.get("rating") or 0)))
        for hi in range(rating):
            _draw_heart(d, 88 + name_w + 30 + hi * 24, by0 + 74, 9, rose)
    else:
        d.text((88, by0 + 76), "还没有记录", font=_font(24, "serif"), fill=muted, anchor="lm")
    panel(544, by0, 480, 126)
    d.text((576, by0 + 32), "年度关键词", font=_font(19, "sans"), fill=muted, anchor="lm")
    tags = wrapped.get("topTags") or []
    d.text((576, by0 + 76), " · ".join(tags[:4]) if tags else "爱 · 旅行 · 日常", font=_font(24, "serif"), fill=ink, anchor="lm")

    _draw_quote(d, pal, state, y=1190)
    _draw_footer(d, pal, state)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


def _make_moments(store, out_path: Path) -> Path:
    state = store.get_state()
    s = state["settings"]
    pal = PALETTES.get(s.get("theme") or "rose", PALETTES["rose"])
    days = (date.fromisoformat(state["today"]) - date.fromisoformat(s.get("startDate", state["today"]))).days + 1
    state["_days"] = days
    img, d = _new_canvas(pal)
    rose, ink, deep, muted, card, line, soft = (_hex(pal["rose"]), _hex(pal["ink"]), _hex(pal["deep"]),
                                                _hex(pal["muted"]), _hex(pal["card"]), _hex(pal["line"]), _hex(pal["soft"]))
    _draw_header(d, pal, state, days, f"从 {_fmt_date(s.get('startDate', ''))} 到 {_fmt_date(state['today'])}  ·  我们的回忆")

    # collect up to 4 photos (city covers first, then moment photos)
    picks = []
    for c in sorted(state["cities"], key=lambda x: x.get("date") or "", reverse=True):
        photos = c.get("photos") or []
        if photos:
            picks.append({"thumb": photos[0].get("thumb"), "caption": f"{c['name']} · {_fmt_date(c.get('date') or '')}"})
    for m in state.get("moments") or []:
        if m.get("photo_thumb"):
            picks.append({"thumb": m["photo_thumb"], "caption": f"{m.get('title') or '回忆'} · {_fmt_date(m.get('date') or '')}"})
    picks = picks[:4]

    # fallback text cards from moments/cities
    fallback = []
    for m in (state.get("moments") or [])[:4]:
        fallback.append({"title": m.get("title") or "回忆碎片", "text": (m.get("text") or "")[:60], "date": m.get("date") or ""})
    if not fallback:
        for c in state["cities"][:4]:
            fallback.append({"title": c["name"], "text": (c.get("story") or "")[:60], "date": c.get("date") or ""})

    d.text((W / 2, 356), "我们的回忆", font=_font(40, "serif"), fill=ink, anchor="mm")
    d.text((W / 2, 398), "MEMORIES", font=_font(16, "sans"), fill=muted, anchor="mm")

    cell_w, cell_h = 446, 356
    for i in range(4):
        col, row = i % 2, i // 2
        x0 = 56 + col * (cell_w + 20)
        y0 = 432 + row * (cell_h + 20)
        d.rounded_rectangle([x0, y0, x0 + cell_w, y0 + cell_h], radius=26, fill=card, outline=line, width=2)
        inner_w, inner_h = cell_w - 36, 262
        ix, iy = x0 + 18, y0 + 18
        if i < len(picks):
            path = store.data_dir / "thumbs" / str(picks[i]["thumb"])
            try:
                ph = Image.open(path).convert("RGB")
                ph = ImageOps.fit(ph, (inner_w, inner_h), Image.LANCZOS)
                img.paste(ph, (ix, iy), _rounded_mask(inner_w, inner_h, 18))
                d = ImageDraw.Draw(img)
                cap = picks[i]["caption"]
            except Exception:
                d.rounded_rectangle([ix, iy, ix + inner_w, iy + inner_h], radius=18, fill=_hex(pal["rose"]))
                cap = "我们的回忆"
        else:
            d.rounded_rectangle([ix, iy, ix + inner_w, iy + inner_h], radius=18, fill=_hex(pal["ocean"]))
            fb = fallback[i - len(picks)] if i - len(picks) < len(fallback) else {"title": "未完待续", "text": "下一段回忆，等你来写。", "date": ""}
            d.text((ix + 22, iy + 34), fb["title"], font=_font(26, "serif"), fill=ink, anchor="lm")
            lines = _wrap_text(d, fb["text"], _font(20, "kai"), inner_w - 44, max_lines=4)
            for li, ln in enumerate(lines):
                d.text((ix + 22, iy + 82 + li * 32), ln, font=_font(20, "kai"), fill=soft, anchor="lm")
            d.text((ix + inner_w - 18, iy + inner_h - 18), _fmt_date(fb.get("date") or ""), font=_font(16, "sans"), fill=muted, anchor="rm")
            cap = ""
        if cap:
            d.text((x0 + cell_w / 2, y0 + cell_h - 38), cap, font=_font(20, "sans"), fill=soft, anchor="mm")
            _draw_heart(d, x0 + 34, y0 + cell_h - 38, 10, rose)

    _draw_quote(d, pal, state, y=1232)
    _draw_footer(d, pal, state)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


def _make_report(store, out_path: Path, year=None) -> Path:
    """v1.8 shareable annual report (1080 × 1920): places, words, photos, longest streak, monthly chart."""
    state = store.get_state()
    wrapped = store.wrapped(year)
    s = state["settings"]
    pal = PALETTES.get(s.get("theme") or "rose", PALETTES["rose"])
    try:
        days = (date.fromisoformat(state["today"]) - date.fromisoformat(s.get("startDate", state["today"]))).days + 1
    except Exception:
        days = 1
    state["_days"] = days
    RH = 1920
    img, d = _new_canvas(pal, RH)
    rose, ink, deep, muted, card, line, soft = (_hex(pal["rose"]), _hex(pal["ink"]), _hex(pal["deep"]),
                                                _hex(pal["muted"]), _hex(pal["card"]), _hex(pal["line"]), _hex(pal["soft"]))
    _draw_header(d, pal, state, days,
                 f"{wrapped['year']} 年度报告  ·  从 {_fmt_date(s.get('startDate', ''))} 到 {_fmt_date(state['today'])}")

    def panel(x0, y0, w, h, rad=30, fill=None):
        d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=rad, fill=fill or card, outline=line, width=2)

    # year headline
    d.text((W / 2, 358), str(wrapped["year"]), font=_font(108, "serif"), fill=deep, anchor="mm")
    d.text((W / 2, 434), "A N N U A L   R E P O R T  ·  我 们 的 年 度 报 告",
           font=_font(19, "sans"), fill=rose, anchor="mm")

    # hero
    panel(56, 472, 968, 142)
    d.text((100, 516), str(wrapped["daysTogether"]), font=_font(72, "serif"), fill=deep, anchor="lm")
    d.text((100, 574), f"{wrapped['year']} 年一起走过（天）", font=_font(19, "sans"), fill=muted, anchor="lm")
    d.line([(392, 494), (392, 592)], fill=line, width=2)
    if wrapped.get("firstCity"):
        route = (f"{wrapped['firstCity']} → {wrapped['lastCity']}"
                 if wrapped.get("lastCity") and wrapped["lastCity"] != wrapped["firstCity"] else wrapped["firstCity"])
    else:
        route = "还没有点亮新的城市"
    d.text((426, 514), route, font=_font(26, "serif"), fill=ink, anchor="lm")
    d.text((426, 560), f"点亮 {wrapped['cityCount']} 座城市 · {wrapped['countryCount']} 个国家 · "
                       f"{wrapped['provinceCount']} 个省 / 州 · {wrapped['km']:,} 公里",
           font=_font(19, "sans"), fill=soft, anchor="lm")

    # eight key numbers (4 × 2)
    stats = [
        (str(wrapped["cityCount"]), "座城市"), (str(wrapped["photoCount"]), "张照片"),
        (f"{wrapped['wordCount']:,}", "写下的字"), (str(wrapped["longestStreak"]), "天最长连续问答"),
        (str(wrapped["momentCount"]), "条回忆碎片"), (str(wrapped["wishDoneCount"]), "个心愿达成"),
        (str(wrapped["noteCount"]), "句情话"), (str(wrapped["dailyDays"]), "天每日一问"),
    ]
    gy0, gap, cols = 632, 16, 4
    cw = (968 - gap * (cols - 1)) / cols
    for i, (num, lab) in enumerate(stats):
        r, c = divmod(i, cols)
        x0 = 56 + c * (cw + gap)
        y0 = gy0 + r * 104
        panel(x0, y0, cw, 92, rad=22)
        d.text((x0 + cw / 2, y0 + 34), num, font=_font(34 if len(num) <= 5 else 27, "serif"), fill=deep, anchor="mm")
        d.text((x0 + cw / 2, y0 + 70), lab, font=_font(16, "sans"), fill=muted, anchor="mm")

    # monthly footprint chart
    my0 = 856
    panel(56, my0, 968, 234)
    d.text((92, my0 + 36), "月度足迹", font=_font(24, "serif"), fill=ink, anchor="lm")
    d.text((214, my0 + 37), "每月留下的记录（城市 / 回忆 / 情话 / 心愿 / 每日一问）",
           font=_font(16, "sans"), fill=muted, anchor="lm")
    months = wrapped.get("byMonth") or [0] * 12
    maxv = max(list(months) + [1])
    bx0, bx1 = 104, 976
    step = (bx1 - bx0) / 12.0
    base_y, max_h = my0 + 190, 104
    best_m = (wrapped.get("bestMonth") or {}).get("month")
    f_lab, f_val = _font(14, "sans"), _font(15, "sansb")
    for i, v in enumerate(months):
        cx = bx0 + step * i + step / 2
        bh = int(round((v / maxv) * max_h)) if v > 0 else 4
        bw = 34
        hot = bool(best_m and i + 1 == best_m)
        d.rounded_rectangle([cx - bw / 2, base_y - bh, cx + bw / 2, base_y], radius=8,
                            fill=rose if hot else _hex(pal["visited"]),
                            outline=rose if hot else _hex(pal["visited_line"]), width=2)
        d.text((cx, base_y + 18), f"{i + 1}月", font=f_lab, fill=muted, anchor="mm")
        if v > 0:
            d.text((cx, base_y - bh - 14), str(v), font=f_val, fill=deep if hot else soft, anchor="mm")

    # places
    py0 = 1112
    panel(56, py0, 968, 228)
    d.text((92, py0 + 36), "今年去过的地方", font=_font(24, "serif"), fill=ink, anchor="lm")
    cities = wrapped.get("cities") or []
    if cities:
        per_col = 3 if len(cities) <= 9 else 4
        for idx, c in enumerate(cities[:12]):
            ci, ri = divmod(idx, per_col)
            x = 92 + ci * 310
            y = py0 + 84 + ri * 35
            _draw_heart(d, x + 8, y, 9, rose)
            d.text((x + 28, y), str(c["name"])[:8], font=_font(20, "sansb"), fill=ink, anchor="lm")
            d.text((x + 152, y), _fmt_date(c.get("date") or ""), font=_font(16, "sans"), fill=muted, anchor="lm")
    else:
        d.text((92, py0 + 112), "这一年还没有点亮新的城市，下一站想去哪里？", font=_font(21, "sans"), fill=muted, anchor="lm")

    # best city + keywords
    by0 = 1360
    panel(56, by0, 468, 116)
    d.text((88, by0 + 30), "今年最心动", font=_font(18, "sans"), fill=muted, anchor="lm")
    if wrapped.get("bestCity"):
        bc = wrapped["bestCity"]
        d.text((88, by0 + 72), bc["name"], font=_font(30, "serif"), fill=ink, anchor="lm")
        name_w = d.textlength(bc["name"], font=_font(30, "serif"))
        for hi in range(max(0, min(5, int(bc.get("rating") or 0)))):
            _draw_heart(d, 88 + name_w + 28 + hi * 22, by0 + 74, 8.5, rose)
    else:
        d.text((88, by0 + 76), "还没有记录", font=_font(23, "serif"), fill=muted, anchor="lm")
    panel(544, by0, 480, 116)
    d.text((576, by0 + 30), "年度关键词", font=_font(18, "sans"), fill=muted, anchor="lm")
    tags = wrapped.get("topTags") or []
    d.text((576, by0 + 74), " · ".join(tags[:4]) if tags else "爱 · 旅行 · 日常", font=_font(23, "serif"), fill=ink, anchor="lm")

    # highlight strip: longest streak + words + record days
    hy0 = 1494
    panel(56, hy0, 968, 66, rad=33, fill=_hex(pal["ocean"]))
    if wrapped.get("longestStreak"):
        rng = wrapped.get("longestStreakRange") or []
        streak_txt = f"最长连续 {wrapped['longestStreak']} 天每日一问"
        if len(rng) == 2:
            streak_txt += f"（{_fmt_date(rng[0])} — {_fmt_date(rng[1])}）"
    else:
        streak_txt = "还没有连续问答记录"
    strip = f"{streak_txt}  ·  写下 {wrapped['wordCount']:,} 字  ·  有记录 {wrapped['recordDays']} 天"
    f_strip = _font(18, "sans")
    if d.textlength(strip, font=f_strip) > 860:
        f_strip = _font(15, "sans")
    _draw_heart(d, 96, hy0 + 33, 11, rose)
    d.text((122, hy0 + 33), strip, font=f_strip, fill=soft, anchor="lm")

    _draw_quote(d, pal, state, y=1642, max_width=900)
    _draw_footer(d, pal, state, y=1854)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


def make_poster(store, geo_path: Path, out_path: Path, template: str = "classic", year=None) -> Path:
    tpl = (template or "classic").strip().lower()
    if tpl == "wrapped":
        return _make_wrapped(store, out_path, year)
    if tpl == "moments":
        return _make_moments(store, out_path)
    if tpl == "report":
        return _make_report(store, out_path, year)
    return _make_classic(store, geo_path, out_path)
