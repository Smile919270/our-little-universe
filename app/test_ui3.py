# -*- coding: utf-8 -*-
"""UI test part 3 (v1.7.0): 3D globe map — 360° rotation, zoom anchoring, 全球/省级/地级/区县,
county hover & pick (桂林 → 阳朔) and foreign admin-1/admin-2 drill-down (東京 → 渋谷)."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata3"
PORT = 8771
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOTS = Path(__file__).resolve().parent.parent / "preview" / "shots"


def check(cond, msg):
    if not cond:
        raise AssertionError("FAIL: " + msg)
    print("  ok -", msg)


FIND_CANVAS_POINT_JS = """() => {
  const c = document.querySelector('#map-canvas');
  const r = c.getBoundingClientRect();
  for (let fy = 0.78; fy > 0.2; fy -= 0.08) {
    for (let fx = 0.2; fx < 0.8; fx += 0.07) {
      const x = r.left + r.width * fx, y = r.top + r.height * fy;
      const el = document.elementFromPoint(x, y);
      if (el && el.classList.contains('globe-canvas')) return { x, y };
    }
  }
  return null;
}"""

GEO_VIEW_JS = """(ll) => {
  const m = window.__universeMap;
  const r = document.querySelector('#map-canvas').getBoundingClientRect();
  const p = m.project(ll[0], ll[1]);
  return p ? { x: r.left + p.x, y: r.top + p.y, front: p.front } : null;
}"""


def geo_point(page, lng, lat):
    pt = page.evaluate(GEO_VIEW_JS, [lng, lat])
    if not pt or not pt["front"]:
        raise AssertionError(f"point {lng},{lat} is not on the visible hemisphere")
    return pt


def pref_center(page, adcode):
    return page.evaluate("""(a) => {
      const f = window.__universeMap.prefs.find(x => x.a === a);
      return f ? f.ctr : null;
    }""", adcode)


def main():
    if DATA.exists():
        shutil.rmtree(DATA)
    env = dict(os.environ, OUR_UNIVERSE_DATA=str(DATA))
    proc = subprocess.Popen([sys.executable, str(APP / "main.py"), "--serve-only", "--port", str(PORT), "--data", str(DATA)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    errors = []
    fetched = []
    try:
        for _ in range(60):
            try:
                with urllib.request.urlopen(BASE + "/api/ping", timeout=5) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.2)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=EDGE, headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
            page.on("console", lambda m: errors.append("console.error: " + m.text) if m.type == "error" else None)
            page.on("response", lambda r: fetched.append((r.url, r.status)) if "/assets/" in r.url else None)
            page.goto(BASE + "/", wait_until="networkidle")
            page.wait_for_selector("#lock:not(.hidden) .keypad")
            for k in ["0", "4", "2", "7"]:
                page.click(f'[data-key="{k}"]')
            page.wait_for_selector("#app:not(.hidden)")
            check(page.locator(".today-hero").count() == 1, "app opens on the new 今天 overview")
            page.click('button.nav[data-view="map"]')
            page.wait_for_selector(".marker")
            page.wait_for_function("() => window.__universeMap && window.__universeMap.prefs && window.__universeMap.prefs.length === 476", timeout=10000)
            page.wait_for_timeout(700)

            # 1) globe overview
            check(page.locator("#map-canvas .globe-canvas").count() == 1, "canvas 2D globe renderer mounted")
            check(page.locator(".map-svg").count() == 0, "old SVG map is gone")
            size = page.evaluate("""() => {
              const c = document.querySelector('#map-canvas'), g = c.querySelector('.globe-canvas');
              const a = c.getBoundingClientRect(), b = g.getBoundingClientRect();
              return { cw: a.width, ch: a.height, gw: b.width, gh: b.height, pw: g.width, ph: g.height };
            }""")
            check(abs(size["cw"] - size["gw"]) < 2 and abs(size["ch"] - size["gh"]) < 2, "canvas fills the map card edge to edge")
            check(size["pw"] >= int(size["cw"]) and size["ph"] >= int(size["ch"]), "canvas backing store matches DPR")
            st = page.evaluate("""() => {
              const m = window.__universeMap, c = document.querySelector('#map-canvas');
              return { lv: c.dataset.level, z: m.z, lon: m.lon, lat: m.lat, markers: document.querySelectorAll('.marker').length };
            }""")
            check(st["lv"] == "globe" and abs(st["z"] - 1) < 0.01, "starts at global view (z = 1)")
            check(abs(st["lon"] - 105) < 0.01 and abs(st["lat"] - 20) < 0.01, "starts centered on China (105°E, 20°N)")
            check(st["markers"] == 8, "8 markers (6 cities + 2 wishes) rendered on the globe")
            check(page.locator("#map-levels button").count() == 4, "4 zoom presets: 全球 / 省级 / 地级 / 区县")
            check(page.locator("#map-levels button.on").inner_text().strip() == "全球", "level pill shows 全球")
            check(page.locator("#map-hint").count() == 0, "no floating hint pill on the map")
            attr = page.locator(".map-attr").inner_text()
            check("Natural Earth" in attr and "DataV" in attr and "GS(2024)0650" in attr, "map attribution mentions Natural Earth & DataV")
            page.screenshot(path=str(SHOTS / "v103_01_globe.png"))

            # 2) drag rotates the sphere freely (lon decreases when dragging east, lat changes with dy)
            pt = page.evaluate(FIND_CANVAS_POINT_JS)
            check(pt is not None, "found a free canvas point for dragging")
            lon0, lat0 = st["lon"], st["lat"]
            page.mouse.move(pt["x"], pt["y"])
            page.mouse.down()
            page.mouse.move(pt["x"] + 180, pt["y"], steps=10)
            page.mouse.up()
            page.wait_for_timeout(900)
            r1 = page.evaluate("() => ({ lon: window.__universeMap.lon, lat: window.__universeMap.lat })")
            check(r1["lon"] < lon0 - 15, f"dragging east rotates the globe westwards ({lon0:.1f} -> {r1['lon']:.1f})")
            check(abs(r1["lat"] - lat0) < 0.5, "horizontal drag keeps latitude unchanged")
            pt = page.evaluate(FIND_CANVAS_POINT_JS)
            page.mouse.move(pt["x"], pt["y"])
            page.mouse.down()
            page.mouse.move(pt["x"], pt["y"] + 90, steps=8)
            page.mouse.up()
            page.wait_for_timeout(900)
            r2 = page.evaluate("() => ({ lon: window.__universeMap.lon, lat: window.__universeMap.lat })")
            check(r2["lat"] > r1["lat"] + 3, f"vertical drag tilts the globe ({r1['lat']:.1f} -> {r2['lat']:.1f})")
            page.screenshot(path=str(SHOTS / "v103_02_rotated.png"))

            # 3) far hemisphere is hidden (true 360° sphere, back side culled)
            page.evaluate("() => { window.__universeMap.focusLngLat(-80, 30, 1); }")
            page.wait_for_timeout(400)
            back = page.evaluate("""() => {
              const m = window.__universeMap;
              const cn = m.project(105, 20), us = m.project(-80, 30);
              const el = [...document.querySelectorAll('.marker')].find(e => e.querySelector('.mlabel').textContent === '成都');
              return { cnFront: cn.front, usFront: us.front, markerShown: el ? el.style.display !== 'none' : null };
            }""")
            check(back["cnFront"] is False, "China is on the back hemisphere when looking at the Americas")
            check(back["usFront"] is True, "the Americas are on the front hemisphere")
            check(back["markerShown"] is False, "markers on the far side are hidden")
            page.screenshot(path=str(SHOTS / "v103_03_americas.png"))

            # 4) zoom presets & wheel zoom anchoring
            page.click('#map-levels [data-level="globe"]')
            page.wait_for_timeout(400)
            st2 = page.evaluate("() => ({ lon: window.__universeMap.lon, lat: window.__universeMap.lat, z: window.__universeMap.z })")
            check(abs(st2["lon"] - 105) < 0.01 and abs(st2["lat"] - 20) < 0.01 and abs(st2["z"] - 1) < 0.01, "全球 preset resets to default view")

            box = page.locator("#map-canvas").bounding_box()
            lx, ly = box["width"] * 0.58, box["height"] * 0.42
            page.mouse.move(box["x"] + lx, box["y"] + ly)
            geo0 = page.evaluate("(p) => window.__universeMap._unproject(p[0], p[1])", [lx, ly])
            for _ in range(3):
                page.mouse.wheel(0, -120)
                page.wait_for_timeout(120)
            page.wait_for_timeout(300)
            geo1 = page.evaluate("(p) => window.__universeMap._unproject(p[0], p[1])", [lx, ly])
            z1 = page.evaluate("() => window.__universeMap.z")
            check(z1 > 1.4, f"wheel zooms in (z = {z1:.2f})")
            check(geo0 and geo1 and abs(geo0[0] - geo1[0]) < 0.6 and abs(geo0[1] - geo1[1]) < 0.6,
                  "wheel zoom stays anchored under the cursor")
            page.screenshot(path=str(SHOTS / "v103_04_wheel_zoom.png"))

            # 5) preset ladder: 省级 → 地级 → 区县 → 全球
            page.click('#map-levels [data-level="province"]')
            page.wait_for_timeout(500)
            v = page.evaluate("() => ({ lv: document.querySelector('#map-canvas').dataset.level, z: window.__universeMap.z })")
            check(v["lv"] == "province" and abs(v["z"] - 2.8) < 0.01, "省级 preset zooms to province scale")
            check(page.locator("#map-levels button.on").inner_text().strip() == "省级", "level pill switches to 省级")
            page.screenshot(path=str(SHOTS / "v103_05_province.png"))

            page.click('#map-levels [data-level="prefecture"]')
            page.wait_for_timeout(700)
            v = page.evaluate("() => ({ lv: document.querySelector('#map-canvas').dataset.level, z: window.__universeMap.z })")
            check(v["lv"] == "prefecture" and abs(v["z"] - 9.5) < 0.01, "地级 preset zooms to prefecture scale")
            check(page.locator("#map-levels button.on").inner_text().strip() == "地级", "level pill switches to 地级")
            page.screenshot(path=str(SHOTS / "v103_06_prefecture.png"))

            page.click('#map-levels [data-level="county"]')
            page.wait_for_timeout(500)
            v = page.evaluate("() => ({ lv: document.querySelector('#map-canvas').dataset.level, z: window.__universeMap.z })")
            check(v["lv"] == "county" and abs(v["z"] - 42) < 0.01, "区县 preset zooms to county scale")
            check(page.locator("#map-levels button.on").inner_text().strip() == "区县", "level pill switches to 区县")
            page.click('#map-levels [data-level="globe"]')
            page.wait_for_timeout(400)
            check(page.locator("#map-levels button.on").inner_text().strip() == "全球", "全球 preset switches back to 全球")

            # 6) search focuses Hangzhou: prefecture highlighted, hover & click
            page.fill("#map-search", "杭州")
            page.wait_for_selector("#search-pop .sp-item")
            page.locator("#search-pop .sp-item").first.click()
            page.wait_for_timeout(1000)
            check(page.locator("#city-panel h2").inner_text().strip() == "杭州", "search focuses Hangzhou card")
            st3 = page.evaluate("""() => {
              const m = window.__universeMap;
              return { lv: document.querySelector('#map-canvas').dataset.level, z: m.z,
                       sel: m.selPref.has(330100), lon: m.lon, lat: m.lat };
            }""")
            check(st3["lv"] == "prefecture" and st3["z"] >= 13, "focusing a city lands on prefecture scale")
            check(st3["sel"], "selected city's prefecture (杭州 330100) is highlighted")
            page.screenshot(path=str(SHOTS / "v103_07_focus_hangzhou.png"))

            # hover 绍兴 (pick a point well inside the prefecture, away from the Hangzhou marker)
            sx_pt = [120.85, 29.9]
            pt = geo_point(page, sx_pt[0], sx_pt[1])
            page.mouse.move(pt["x"], pt["y"])
            page.wait_for_timeout(450)
            check(page.locator(".pref-tip.show").count() == 1, "hover shows prefecture tooltip")
            tip = page.locator(".pref-tip.show").inner_text()
            check("绍兴市" in tip and "还没点亮" in tip, "tooltip names 绍兴市 and its status")
            check("点击记录这段回忆" in tip, "tooltip invites to record a memory")
            page.screenshot(path=str(SHOTS / "v103_08_hover_shaoxing.png"))

            page.mouse.click(pt["x"], pt["y"])
            page.wait_for_selector("#city-form")
            check("绍兴" in page.locator("#picker-selected").inner_text(), "clicking 绍兴 opens city modal prefilled with 绍兴")
            check("浙江省" in page.locator("#picker-selected").inner_text(), "prefill keeps province 浙江省")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(300)

            # 7) click visited prefecture (杭州) -> opens its memory card
            hz = pref_center(page, 330100)
            page.mouse.move(10, 10)
            page.wait_for_timeout(150)
            pt = geo_point(page, hz[0], hz[1])
            page.mouse.click(pt["x"], pt["y"])
            page.wait_for_selector("#city-panel h2")
            check(page.locator("#city-panel h2").inner_text().strip() == "杭州", "clicking visited prefecture opens Hangzhou card")
            page.wait_for_timeout(300)

            # 8) county level around Guilin → hover & click 阳朔
            page.evaluate("() => { window.__universeMap.focusLngLat(110.29, 25.27, 42); }")
            page.wait_for_function("""() => {
              const m = window.__universeMap;
              const f = m._countyByPref.get(450300);
              return !!f && f.length === 17;
            }""", timeout=10000)
            page.wait_for_timeout(600)
            cty = page.evaluate("""() => {
              const m = window.__universeMap;
              const feats = m._countyByPref.get(450300) || [];
              return { lv: document.querySelector('#map-canvas').dataset.level, z: m.z,
                       count: feats.length, names: feats.map(f => f.n),
                       on: document.querySelector('#map-levels button.on')?.innerText };
            }""")
            check(cty["lv"] == "county" and cty["on"] == "区县", "zooming deep into 桂林 switches to county level")
            check(cty["count"] == 17, "桂林市 has 17 county-level divisions loaded")
            check("阳朔县" in cty["names"] and "龙胜各族自治县" in cty["names"], "county data includes 阳朔县 & 龙胜各族自治县")
            page.screenshot(path=str(SHOTS / "v103_09_guilin_county.png"))

            ys = page.evaluate("""() => {
              const m = window.__universeMap;
              const f = (m._countyByPref.get(450300) || []).find(x => x.n === '阳朔县');
              return f ? f.ctr : null;
            }""")
            pt = geo_point(page, ys[0], ys[1])
            page.mouse.move(pt["x"], pt["y"])
            page.wait_for_timeout(450)
            tip = page.locator(".pref-tip.show").inner_text()
            check("阳朔县" in tip, "hovering the county shows 阳朔县")
            check("广西壮族自治区 · 桂林市" in tip and "还没点亮" in tip, "county tooltip shows province · prefecture and status")
            page.screenshot(path=str(SHOTS / "v103_10_hover_yangshuo.png"))

            page.mouse.click(pt["x"], pt["y"])
            page.wait_for_selector("#city-form")
            sel = page.locator("#picker-selected").inner_text()
            check("阳朔" in sel, "clicking 阳朔县 opens city modal prefilled with 阳朔")
            check("广西壮族自治区" in sel, "county prefill keeps province 广西壮族自治区")
            page.screenshot(path=str(SHOTS / "v103_11_pick_yangshuo.png"))
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(300)

            # 9) dragging on a county pans the globe instead of clicking
            page.mouse.move(pt["x"], pt["y"])
            page.mouse.down()
            page.mouse.move(pt["x"] - 90, pt["y"] + 30, steps=6)
            page.mouse.up()
            page.wait_for_timeout(500)
            check(page.locator("#city-form").count() == 0, "dragging on a county pans instead of clicking")

            # 9-1) regression: clicking a county to add a memory must keep the modal open
            #      (the same gesture's synthetic click used to hit the backdrop and close it instantly)
            page.evaluate("() => { window.__universeMap.focusLngLat(110.29, 25.27, 42); }")
            page.wait_for_timeout(700)
            pt = geo_point(page, ys[0], ys[1])
            page.mouse.move(pt["x"], pt["y"])
            page.wait_for_timeout(300)
            page.mouse.click(pt["x"], pt["y"])
            page.wait_for_selector("#city-form")
            # stray click on the backdrop right after opening (same-gesture click) must be ignored
            page.evaluate("() => document.querySelector('.modal-backdrop').click()")
            page.wait_for_timeout(550)
            check(page.locator("#city-form").count() == 1, "add-content modal stays open after clicking a county (no flash-close)")
            check("阳朔" in page.locator("#picker-selected").inner_text(), "modal keeps the county prefill after the guard window")
            # 9-1b) the desktop host's synthetic focus-priming click at CSS (44,40) must be absorbed
            check(page.evaluate("() => document.elementFromPoint(44, 40)?.id") == "prime-sink", "focus-prime sink covers CSS (44,40)")
            page.fill('#city-form [name="story"]', "abc")
            page.focus('#city-form [name="story"]')
            page.mouse.click(44, 40)
            page.wait_for_timeout(600)
            check(page.locator("#city-form").count() == 1, "prime click at (44,40) does not close the modal")
            check(page.evaluate("() => document.activeElement && document.activeElement.name") == "story",
                  "prime click at (44,40) does not steal focus from the form field")
            # after the guard window a real backdrop click still closes the modal
            page.wait_for_timeout(350)
            page.evaluate("() => document.querySelector('.modal-backdrop').click()")
            page.wait_for_timeout(250)
            check(page.locator("#city-form").count() == 0, "backdrop click still closes the modal afterwards")

            # 9-2) actually add the county memory from the map and confirm it is saved & shown
            page.mouse.move(pt["x"], pt["y"])
            page.wait_for_timeout(300)
            page.mouse.click(pt["x"], pt["y"])
            page.wait_for_selector("#city-form")
            page.wait_for_timeout(450)
            page.fill('#city-form [name="story"]', "漓江边骑车去阳朔，西街的啤酒鱼很好吃。")
            page.click('#city-form button[type="submit"]')
            page.wait_for_selector("#city-panel h2", timeout=10000)
            page.wait_for_timeout(600)
            check(page.locator("#city-panel h2").inner_text().strip() == "阳朔", "saving from the county modal opens the new 阳朔 card")
            check(page.locator("#map-stats .stat b").first.inner_text().strip() == "7", "city count grows to 7 after adding 阳朔")
            check(page.locator(".marker").count() == 9, "new 阳朔 marker appears on the globe")
            check(page.locator("#city-form").count() == 0, "modal closes cleanly after saving")
            page.screenshot(path=str(SHOTS / "v103_12_saved_yangshuo.png"))

            # 9-3) foreign regions drill down to states/prefectures and counties/districts (GADM)
            page.evaluate("() => { window.__universeMap.focusLngLat(139.70, 35.68, 12); }")
            page.wait_for_function("""() => {
              const m = window.__universeMap;
              return !!m.worldAdm1 && m._worldAdm1ByIso.get('JPN') && m._worldAdm1ByIso.get('JPN').length === 47;
            }""", timeout=15000)
            jp1 = page.evaluate("""() => {
              const m = window.__universeMap;
              const list = m._worldAdm1ByIso.get('JPN') || [];
              const tk = list.find(f => f.n === '東京都');
              return { count: list.length, tk: tk ? [tk.n, tk.s, tk.c, tk.ctr] : null };
            }""")
            check(jp1["count"] == 47, "Japan admin-1 layer loads 47 prefectures")
            check(jp1["tk"] and jp1["tk"][1] == "東京" and jp1["tk"][2] == "日本", "admin-1 uses native/CJK names (東京都 → 東京 · 日本)")
            page.wait_for_timeout(600)
            pt1 = geo_point(page, 139.70, 35.68)
            page.mouse.move(pt1["x"], pt1["y"])
            page.wait_for_timeout(500)
            tip1 = page.locator(".pref-tip.show").inner_text()
            check("東京都" in tip1 and "日本" in tip1, "hovering Tokyo shows the admin-1 tooltip")
            page.screenshot(path=str(SHOTS / "v103_13_tokyo_admin1.png"))

            page.evaluate("() => { window.__universeMap.focusLngLat(139.703, 35.658, 42); }")
            page.wait_for_function("""() => {
              const m = window.__universeMap;
              const list = m._worldAdm2ByIso.get('JPN');
              return !!list && list.length > 1000;
            }""", timeout=20000)
            page.wait_for_timeout(700)
            check(page.evaluate("() => document.querySelector('#map-canvas').dataset.level") == "county",
                  "zooming into Tokyo switches to county/district level")
            jp2 = page.evaluate("""() => {
              const m = window.__universeMap;
              const list = m._worldAdm2ByIso.get('JPN') || [];
              const f = list.find(x => x.n === '渋谷区');
              return { count: list.length, f: f ? [f.n, f.s, f.p, f.ctr, f.country] : null };
            }""")
            check(jp2["count"] > 1500 and jp2["f"], "Japan admin-2 layer loads municipalities & wards (渋谷区 present)")
            check(jp2["f"][2] == "東京都" and jp2["f"][4] == "日本", "admin-2 keeps its parent prefecture and country")
            pt2 = geo_point(page, jp2["f"][3][0], jp2["f"][3][1])
            page.mouse.move(pt2["x"], pt2["y"])
            page.wait_for_timeout(500)
            tip2 = page.locator(".pref-tip.show").inner_text()
            check("渋谷区" in tip2 and "日本 · 東京都" in tip2, "hovering Shibuya shows country · prefecture · ward tooltip")
            page.screenshot(path=str(SHOTS / "v103_14_shibuya_hover.png"))

            page.mouse.click(pt2["x"], pt2["y"])
            page.wait_for_selector("#city-form")
            sel2 = page.locator("#picker-selected").inner_text()
            check("渋谷" in sel2 and "日本 · 東京都" in sel2, "clicking a foreign district opens the modal prefilled")
            page.fill('#city-form [name="story"]', "渋谷十字路口的人潮和那杯热可可。")
            page.click('#city-form button[type="submit"]')
            page.wait_for_selector("#city-panel h2", timeout=10000)
            page.wait_for_timeout(700)
            check(page.locator("#city-panel h2").inner_text().strip() == "渋谷", "saving a foreign district opens its new city card")
            check(page.locator("#map-stats .stat b").first.inner_text().strip() == "8", "city count grows to 8 after adding 渋谷")
            check(page.locator(".marker").count() == 10, "new 渋谷 marker appears on the globe")
            page.wait_for_function("""() => {
              const m = window.__universeMap;
              return m.visitedW1 && m.visitedW1.size >= 1;
            }""", timeout=10000)
            w1state = page.evaluate("() => window.__universeMap.visitedW1.size")
            check(w1state == 1, "visited foreign admin-1 (東京都) highlighted on the globe")
            # zoom back to county level: the saved district should be highlighted too
            page.evaluate("() => { window.__universeMap.focusLngLat(139.703, 35.658, 42); }")
            page.wait_for_function("""() => {
              const m = window.__universeMap;
              return m.visitedW2 && m.visitedW2.size >= 1;
            }""", timeout=15000)
            w2state = page.evaluate("() => window.__universeMap.visitedW2.size")
            check(w2state == 1, "visited foreign admin-2 (渋谷区) highlighted on the globe")
            page.wait_for_timeout(500)
            page.screenshot(path=str(SHOTS / "v103_15_saved_shibuya.png"))

            # 10) assets fetched successfully
            world_ok = any(u.endswith("/assets/world.json") and s == 200 for u, s in fetched)
            county_ok = any(u.endswith("/assets/counties/450300.json") and s == 200 for u, s in fetched)
            adm1_ok = any(u.endswith("/assets/world_admin1.json") and s == 200 for u, s in fetched)
            adm2_ok = any(u.endswith("/assets/world_admin2/JPN.json") and s == 200 for u, s in fetched)
            check(world_ok, "/assets/world.json loaded with HTTP 200")
            check(county_ok, "/assets/counties/450300.json loaded on demand with HTTP 200")
            check(adm1_ok, "/assets/world_admin1.json loaded on demand with HTTP 200")
            check(adm2_ok, "/assets/world_admin2/JPN.json loaded on demand with HTTP 200")

            # 11) attribution in settings page
            page.click('button.nav[data-view="settings"]')
            page.wait_for_timeout(400)
            body = page.locator("#app").inner_text()
            check("Natural Earth" in body and "DataV.GeoAtlas" in body, "settings page explains map data sources")
            page.click('button.nav[data-view="map"]')
            page.wait_for_timeout(500)
            check(page.locator("#map-canvas .globe-canvas").count() == 1, "map view re-mounts the globe canvas")

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI3 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
