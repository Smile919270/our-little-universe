# -*- coding: utf-8 -*-
"""UI test part 8 (v1.3): device identity (who uses this device) defaulting the
daily-question author and note author, plan reminder copy in notification settings,
lock screen without a plaintext password hint, and the reworked phone map page."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata8"
PORT = 8776
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOTS = Path(__file__).resolve().parent.parent / "preview" / "shots"


def check(cond, msg):
    if not cond:
        raise AssertionError("FAIL: " + msg)
    print("  ok -", msg)


def unlock(page):
    page.wait_for_selector("#lock:not(.hidden) .keypad")
    for k in ["0", "4", "2", "7"]:
        page.click(f'[data-key="{k}"]')
    page.wait_for_selector("#app:not(.hidden)")


def get_state(page):
    return page.evaluate("fetch('/api/state').then(r=>r.json()).then(d=>d.state)")


def active_chip(page):
    return page.locator(".daily-who .chip.active").inner_text().strip()


def main():
    if DATA.exists():
        shutil.rmtree(DATA)
    env = dict(os.environ, OUR_UNIVERSE_DATA=str(DATA))
    proc = subprocess.Popen([sys.executable, str(APP / "main.py"), "--serve-only", "--port", str(PORT), "--data", str(DATA)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    errors = []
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
            page.goto(BASE + "/", wait_until="networkidle")

            # 0) lock screen never shows the plaintext default password
            lock_text = page.locator("#lock").inner_text()
            check("0427" not in lock_text, "lock screen does not hint the plaintext password")
            check("提示" in lock_text, "lock screen still shows a gentle hint")
            unlock(page)
            page.wait_for_selector(".today-hero")
            page.wait_for_timeout(650)

            st = get_state(page)
            rec, snd = st["settings"]["recipient"], st["settings"]["sender"]
            check(st["settings"]["devicePerson"] == "", "device identity starts unset")
            check(active_chip(page) == rec, "daily question defaults to the recipient when unset")

            # 1) settings: device identity chips
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector(".device-who .chip-row")
            chips = page.locator(".device-who .chip")
            check(chips.count() == 3, "settings show three device identity chips")
            check(page.locator('.device-who .chip.active').inner_text().strip() == "不指定",
                  "unset identity is highlighted by default")
            page.locator('.device-who .chip[data-person="sender"]').click()
            page.wait_for_function("() => document.querySelector('.device-who .chip.active')?.dataset.person === 'sender'")
            page.wait_for_timeout(300)
            st = get_state(page)
            check(st["settings"]["devicePerson"] == "sender", "device identity is saved as sender")
            check(page.locator('.device-who .chip.active').inner_text().strip() == snd,
                  "active chip shows the sender's name")
            check(page.evaluate("() => localStorage.getItem('olu_daily_author')") is None,
                  "choosing a device identity clears the manual daily author override")
            page.screenshot(path=str(SHOTS / "v130_settings_device.png"))
            notif = page.locator(".set-card:has(#notify-toggle)").inner_text()
            check("计划" in notif and "开始前 30 分钟" in notif, "notification card mentions plan reminders")

            # 2) today: daily question follows the device identity
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.wait_for_selector(".daily-who")
            check(active_chip(page) == snd, "daily question now defaults to the sender")

            # 3) note modal ("写封情话") defaults its author to the device identity
            page.click('[data-action="open-search"]')
            page.wait_for_selector("#global-search")
            page.fill("#global-search", "杭州")
            page.wait_for_selector(".search-item")
            page.locator(".search-item").first.click()
            page.wait_for_selector("#city-panel h2")
            page.click('#city-panel [data-action="write-note"]')
            page.wait_for_selector('.modal-form select[name="author"]')
            check(page.locator('.modal-form select[name="author"]').input_value() == snd,
                  "note modal preselects the device identity as author")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(350)

            # 4) the device identity survives a reload (stored on the device only)
            page.reload(wait_until="networkidle")
            unlock(page)
            page.wait_for_selector("#app:not(.hidden)")
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.wait_for_selector(".daily-who")
            st = get_state(page)
            check(st["settings"]["devicePerson"] == "sender", "device identity persists across restarts")
            check(active_chip(page) == snd, "daily question keeps using the saved identity after reload")

            # 5) clearing the identity falls back to the recipient
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector(".device-who .chip-row")
            page.locator('.device-who .chip[data-person=""]').click()
            page.wait_for_function("() => document.querySelector('.device-who .chip.active')?.dataset.person === ''")
            page.wait_for_timeout(300)
            check(get_state(page)["settings"]["devicePerson"] == "", "device identity can be cleared")
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.wait_for_selector(".daily-who")
            check(active_chip(page) == rec, "daily question falls back to the recipient after clearing")

            # 6) phone viewport: the map page hero, legend, stats and attribution all fit
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True,
                                       device_scale_factor=2)
            mp = mctx.new_page()
            mp.on("pageerror", lambda e: errors.append("mobile pageerror: " + str(e)))
            mp.on("console", lambda m: errors.append("mobile console.error: " + m.text) if m.type == "error" else None)
            mp.goto(BASE + "/", wait_until="networkidle")
            unlock(mp)
            mp.wait_for_selector(".today-hero")
            mp.wait_for_timeout(650)
            mp.locator('button.nav[data-view="map"]').click()
            mp.wait_for_selector(".map-card canvas")
            mp.wait_for_timeout(900)

            over = mp.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check(over <= 2, "phone map page has no horizontal overflow")

            hero = mp.evaluate("""() => {
              const r = (s) => { const e = document.querySelector(s); if (!e) return null;
                const b = e.getBoundingClientRect(); const c = getComputedStyle(e);
                return { l: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, h: b.height,
                         ws: c.whiteSpace, ox: c.overflowX, sw: e.scrollWidth, cw: e.clientWidth,
                         sh: e.scrollHeight, ch: e.clientHeight }; };
              return { hero: r('.hero'), h1: r('.hero h1'), sub: r('.hero .sub'), actions: r('.hero .actions'),
                       search: r('.hero .search'), card: r('.map-card'), tools: r('.map-tools'),
                       legend: r('.map-legend'), stats: r('.map-stats'), attr: r('.map-attr'),
                       pol: r('.polaroids'), side: r('.side-panel') };
            }""")
            h = hero
            check(h["hero"]["h"] > 90, "phone map hero grows to fit its content")
            check(h["hero"]["sh"] <= h["hero"]["ch"] + 2, "phone map hero is not clipped vertically")
            check(h["h1"]["ws"] == "normal" and h["h1"]["r"] <= 391, "hero title wraps inside the phone width")
            check(h["sub"]["ws"] == "normal" and h["sub"]["r"] <= 391, "hero subtitle wraps inside the phone width")
            check(h["search"]["l"] >= 0 and h["search"]["r"] <= 391, "search box fills the phone width")
            check(h["actions"]["l"] >= 0 and h["actions"]["r"] <= 391, "hero action buttons fit the phone width")
            check(h["card"]["h"] >= 360, "phone map card keeps a usable height")
            check(h["tools"]["t"] >= h["card"]["t"] and h["tools"]["b"] <= h["card"]["b"],
                  "map tools stay inside the map card")
            check(h["legend"]["ox"] in ("auto", "scroll") and h["legend"]["sw"] >= h["legend"]["cw"],
                  "map legend scrolls horizontally on phones")
            check(h["legend"]["l"] >= 0 and h["legend"]["r"] <= 391, "map legend stays inside the phone width")
            check(h["legend"]["t"] + h["legend"]["h"] <= h["tools"]["t"] + 2,
                  "map legend sits above the map tools")
            check(h["stats"]["l"] >= 0 and h["stats"]["r"] <= 391, "map stats stay inside the phone width")
            check(h["attr"]["l"] >= 0 and h["attr"]["r"] <= 391, "map attribution stays inside the phone width")
            check(h["stats"]["b"] <= h["attr"]["t"] + 1, "map stats do not overlap the attribution")
            check(h["attr"]["b"] <= h["card"]["b"] + 1, "map attribution stays inside the map card")
            check(h["pol"]["ox"] in ("auto", "scroll") and h["pol"]["sw"] >= h["pol"]["cw"],
                  "photo strip scrolls horizontally on phones")
            check(h["pol"]["l"] >= 0 and h["pol"]["r"] <= 391, "photo strip stays inside the phone width")
            check(h["side"]["w"] <= 391, "side panel fits the phone width")
            mp.screenshot(path=str(SHOTS / "v130_mobile_map_check.png"))

            mp.locator('button.nav[data-view="settings"]').click()
            mp.wait_for_selector(".device-who .chip-row")
            over = mp.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check(over <= 2, "phone settings page with device identity has no horizontal overflow")
            mctx.close()

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI8 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
