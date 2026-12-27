# -*- coding: utf-8 -*-
"""Generate demo illustration photos and the application icon with Pillow."""
from __future__ import annotations

import math
import random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageOps


def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient(w, h, stops):
    """stops: list of (pos 0..1, '#hex')."""
    stops = [(p, hex2rgb(c)) for p, c in stops]
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        for i in range(len(stops) - 1):
            p0, c0 = stops[i]
            p1, c1 = stops[i + 1]
            if p0 <= t <= p1:
                k = (t - p0) / max(1e-6, p1 - p0)
                d.line([(0, y), (w, y)], fill=lerp(c0, c1, k))
                break
        else:
            d.line([(0, y), (w, y)], fill=stops[-1][1])
    return img


def soft_circle(img, cx, cy, r, color, alpha=255, blur=0):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color + (alpha,))
    if blur:
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
    img.alpha_composite(layer)


def hills(img, base_y, amp, color, seed=1, freq=0.006, alpha=255):
    w, h = img.size
    rnd = random.Random(seed)
    ph = rnd.random() * 6.28
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    pts = [(0, h)]
    for x in range(0, w + 8, 8):
        y = base_y + amp * math.sin(x * freq + ph) + amp * 0.45 * math.sin(x * freq * 2.3 + ph * 1.7)
        pts.append((x, y))
    pts.append((w, h))
    d.polygon(pts, fill=color + (alpha,))
    img.alpha_composite(layer)


def heart_poly(cx, cy, size, n=60):
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * size / 16, cy - y * size / 16))
    return pts


def save_jpg(img, path, w=1280, h=854, quality=88):
    img = img.convert("RGB")
    if img.size != (w, h):
        img = ImageOps.fit(img, (w, h), Image.LANCZOS)
    img.save(path, "JPEG", quality=quality, optimize=True)


def make_sunset(seed=3, sun=(0.66, 0.36), sun_r=64, stops=None, hill_colors=None, water=False, palms=False, skyline=False, snow=False, stars=False):
    W, H = 1280, 854
    stops = stops or [(0.0, "#FFD9A6"), (0.38, "#FFA3A8"), (0.68, "#D977A8"), (1.0, "#6E4A96")]
    img = gradient(W, H, stops).convert("RGBA")
    rnd = random.Random(seed)
    if stars:
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        for _ in range(160):
            x, y = rnd.randint(0, W), rnd.randint(0, int(H * 0.55))
            r = rnd.choice([1, 1, 1, 2])
            d.ellipse([x, y, x + r, y + r], fill=(255, 245, 235, rnd.randint(120, 230)))
        img.alpha_composite(layer)
    sx, sy = int(W * sun[0]), int(H * sun[1])
    soft_circle(img, sx, sy, sun_r * 2.1, (255, 236, 200), alpha=70, blur=40)
    soft_circle(img, sx, sy, sun_r, (255, 246, 222), alpha=250, blur=1)
    if skyline:
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        x = 0
        while x < W:
            bw = rnd.randint(34, 86)
            bh = rnd.randint(80, 320)
            d.rectangle([x, H - 140 - bh, x + bw, H], fill=(38, 26, 66, 235))
            for wy in range(H - 130 - bh, H - 30, 26):
                for wx in range(x + 10, x + bw - 8, 18):
                    if rnd.random() < 0.45:
                        d.rectangle([wx, wy, wx + 6, wy + 10], fill=(255, 214, 150, 210))
            x += bw + rnd.randint(2, 16)
        img.alpha_composite(layer)
    hc = hill_colors or [(96, 58, 118), (64, 38, 88), (38, 22, 56)]
    hills(img, H * 0.66, 34, hc[0], seed=seed + 1, alpha=230)
    hills(img, H * 0.76, 26, hc[1], seed=seed + 2, alpha=240)
    hills(img, H * 0.86, 18, hc[2], seed=seed + 3, alpha=255)
    if water:
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        for i in range(46):
            y = int(H * 0.84) + rnd.randint(0, int(H * 0.14))
            x0 = rnd.randint(0, W - 160)
            ln = rnd.randint(40, 200)
            d.line([(x0, y), (x0 + ln, y)], fill=(255, 226, 214, rnd.randint(30, 90)), width=2)
        img.alpha_composite(layer)
    if palms:
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        bx, by = int(W * 0.14), int(H * 0.93)
        d.line([(bx, by), (bx + 26, by - 300)], fill=(44, 26, 40, 255), width=14)
        for ang, ln in ((-150, 150), (-120, 170), (-90, 140), (-60, 170), (-30, 150), (170, 130), (10, 130)):
            a = math.radians(ang)
            ex, ey = bx + 26 + math.cos(a) * ln, by - 300 + math.sin(a) * ln * 0.72
            mx, my = bx + 26 + math.cos(a) * ln * 0.55, by - 300 + math.sin(a) * ln * 0.5 - 26
            d.line([(bx + 26, by - 300), (mx, my), (ex, ey)], fill=(44, 26, 40, 255), width=12, joint="curve")
        img.alpha_composite(layer)
    if snow:
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        for _ in range(240):
            x, y = rnd.randint(0, W), rnd.randint(0, H)
            r = rnd.choice([1, 2, 2, 3])
            d.ellipse([x, y, x + r, y + r], fill=(255, 255, 255, rnd.randint(120, 220)))
        img.alpha_composite(layer)
    return img


def make_scene(kind, seed):
    rnd = random.Random(seed)
    if kind == "hotpot":
        img = gradient(1280, 854, [(0, "#3A1220"), (0.5, "#8E2A2E"), (1, "#E0663C")]).convert("RGBA")
        soft_circle(img, 640, 500, 250, (255, 150, 80), alpha=70, blur=60)
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        d.ellipse([360, 330, 920, 760], fill=(60, 24, 22, 255))
        d.ellipse([392, 352, 888, 728], fill=(196, 66, 42, 255))
        d.ellipse([430, 384, 850, 700], fill=(224, 92, 54, 255))
        for _ in range(26):
            x, y = rnd.randint(470, 810), rnd.randint(430, 660)
            c = rnd.choice([(250, 205, 120), (120, 168, 86), (255, 238, 210), (190, 40, 40)])
            d.ellipse([x, y, x + rnd.randint(14, 34), y + rnd.randint(10, 22)], fill=c + (235,))
        for _ in range(9):
            x = rnd.randint(430, 820)
            y = rnd.randint(250, 420)
            d.arc([x - 30, y - 60, x + 30, y + 20], 200, 340, fill=(255, 220, 200, 90), width=8)
        img.alpha_composite(layer)
        return img
    if kind == "street":
        img = gradient(1280, 854, [(0, "#2A1420"), (0.55, "#6B2A2A"), (1, "#D9844A")]).convert("RGBA")
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        for i in range(14):
            x = 80 + i * 88 + rnd.randint(-12, 12)
            y = 130 + (i % 4) * 46
            d.ellipse([x - 26, y - 32, x + 26, y + 32], fill=(255, 176, 92, 235))
            d.line([(x, y + 32), (x, y + 62)], fill=(255, 190, 110, 180), width=4)
            soft_circle(img, x, y, 62, (255, 170, 90), alpha=45, blur=26)
        d.rectangle([0, 640, 1280, 854], fill=(38, 20, 26, 240))
        for i in range(9):
            d.rectangle([120 + i * 130, 670, 120 + i * 130 + 70, 854], fill=(66, 32, 34, 255))
        img.alpha_composite(layer)
        return img
    if kind == "wall":
        img = gradient(1280, 854, [(0, "#FFD3A1"), (0.45, "#F39A86"), (1, "#7E4E82")]).convert("RGBA")
        soft_circle(img, 900, 250, 90, (255, 244, 220), alpha=240, blur=1)
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        d.polygon([(0, 620), (1280, 560), (1280, 854), (0, 854)], fill=(74, 42, 62, 255))
        for i in range(12):
            x = i * 110
            d.rectangle([x, 560 - i * 5, x + 70, 620 - i * 4], fill=(88, 50, 68, 255))
        for i in range(0, 1280, 90):
            d.rectangle([i, 660, i + 46, 760], fill=(48, 26, 42, 220))
        img.alpha_composite(layer)
        return img
    if kind == "bund":
        img = gradient(1280, 854, [(0, "#1E1B4B"), (0.5, "#5B3A8E"), (1, "#E08A9E")]).convert("RGBA")
        soft_circle(img, 260, 170, 54, (255, 244, 220), alpha=235, blur=2)
        for _ in range(70):
            soft_circle(img, rnd.randint(0, 1280), rnd.randint(0, 320), rnd.choice([1, 1, 2]), (255, 245, 230), alpha=rnd.randint(100, 200))
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        x = 0
        while x < 1280:
            bw = rnd.randint(30, 78)
            bh = rnd.randint(110, 360)
            d.rectangle([x, 854 - 120 - bh, x + bw, 854], fill=(28, 20, 58, 245))
            for wy in range(854 - 110 - bh, 854 - 150, 24):
                for wx in range(x + 8, x + bw - 6, 16):
                    if rnd.random() < 0.5:
                        d.rectangle([wx, wy, wx + 6, wy + 10], fill=(255, 214, 150, 220))
            x += bw + rnd.randint(2, 14)
        d.rectangle([0, 760, 1280, 854], fill=(20, 14, 44, 255))
        for i in range(18):
            xx = rnd.randint(0, 1280)
            d.line([(xx, 770 + rnd.randint(0, 70)), (xx + rnd.randint(20, 60), 770 + rnd.randint(0, 70))], fill=(255, 190, 170, 90), width=2)
        img.alpha_composite(layer)
        return img
    if kind == "sea":
        img = gradient(1280, 854, [(0, "#BDEBF2"), (0.42, "#6EC6DD"), (0.62, "#2F86AE"), (1, "#1E4E78")]).convert("RGBA")
        soft_circle(img, 880, 220, 62, (255, 252, 238), alpha=245, blur=2)
        soft_circle(img, 880, 220, 130, (255, 250, 230), alpha=55, blur=36)
        hills(img, 540, 16, (44, 92, 118), seed=seed, alpha=235)
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        for i in range(36):
            y = 580 + rnd.randint(0, 250)
            x0 = rnd.randint(0, 1200)
            ln = rnd.randint(50, 190)
            d.line([(x0, y), (x0 + ln, y)], fill=(255, 255, 255, rnd.randint(30, 100)), width=3)
        img.alpha_composite(layer)
        return img
    if kind == "beach":
        return make_sunset(seed=seed, sun=(0.7, 0.4), sun_r=72,
                           stops=[(0, "#FFE0B0"), (0.34, "#FFB199"), (0.62, "#FF8FA3"), (0.82, "#9B6BB5"), (1, "#4E3B7A")],
                           hill_colors=[(96, 70, 128), (70, 48, 100), (40, 26, 62)], water=True, palms=True)
    if kind == "snow":
        return make_sunset(seed=seed, sun=(0.72, 0.28), sun_r=46,
                           stops=[(0, "#DCE6FA"), (0.45, "#B7C6EE"), (0.75, "#9A9CD6"), (1, "#6E6AAE")],
                           hill_colors=[(190, 200, 235), (150, 160, 210), (110, 112, 170)], snow=True)
    if kind == "star":
        return make_sunset(seed=seed, sun=(0.24, 0.24), sun_r=42,
                           stops=[(0, "#151238"), (0.5, "#3B2A72"), (1, "#B86A9A")],
                           hill_colors=[(44, 32, 86), (30, 22, 64), (18, 14, 42)], stars=True, skyline=True)
    return make_sunset(seed=seed)


DEMO_FILES = {
    "demo_hangzhou_sunset.jpg": ("sunset", 3),
    "demo_hangzhou_alley.jpg": ("street", 5),
    "demo_hangzhou_temple.jpg": ("snow", 8),
    "demo_chengdu_hotpot.jpg": ("hotpot", 11),
    "demo_chengdu_street.jpg": ("street", 14),
    "demo_xian_wall.jpg": ("wall", 21),
    "demo_xian_snow.jpg": ("snow", 24),
    "demo_shanghai_bund.jpg": ("bund", 31),
    "demo_xiamen_sea.jpg": ("sea", 41),
    "demo_sanya_beach.jpg": ("beach", 51),
    "demo_sanya_sea.jpg": ("sea", 55),
}


def ensure_demo_photos(photos_dir: Path, thumbs_dir: Path):
    """Create demo JPEGs in photos_dir; returns dict name -> relative file names."""
    photos_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    for name, (kind, seed) in DEMO_FILES.items():
        p = photos_dir / name
        if not p.exists():
            img = make_scene(kind, seed)
            save_jpg(img, p)
        t = thumbs_dir / name
        if not t.exists():
            with Image.open(p) as im:
                im = im.convert("RGB")
                im.thumbnail((720, 720), Image.LANCZOS)
                im.save(t, "JPEG", quality=84, optimize=True)


def make_icon(path_ico: Path, path_png: Path | None = None):
    size = 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([16, 16, size - 16, size - 16], fill=(240, 80, 122, 255))
    d.ellipse([46, 46, size - 46, size - 46], fill=(255, 143, 163, 255))
    d.ellipse([86, 86, size - 86, size - 86], fill=(255, 248, 243, 255))
    pts = heart_poly(size / 2, size / 2 - 8, 250)
    d.polygon(pts, fill=(240, 80, 122, 255))
    img.save(path_ico, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
    if path_png:
        img.resize((256, 256), Image.LANCZOS).save(path_png, "PNG")


if __name__ == "__main__":
    base = Path(__file__).resolve().parent / "web" / "assets"
    ensure_demo_photos(Path(__file__).resolve().parent / "devdata" / "photos", Path(__file__).resolve().parent / "devdata" / "thumbs")
    make_icon(base / "app.ico", base / "icon.png")
    print("demo photos + icon generated")
