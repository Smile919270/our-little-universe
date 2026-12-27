# -*- coding: utf-8 -*-
"""UI test part 7 (v1.2): two-device sync settings, phone (LAN) access card and the
responsive phone layout (bottom navigation, single column, no horizontal overflow)."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata7"
PORT = 8775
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


def main():
    if DATA.exists():
        shutil.rmtree(DATA)
    shared = Path(tempfile.mkdtemp(prefix="olu_share_"))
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
            unlock(page)
            page.wait_for_selector(".today-hero")
            page.wait_for_timeout(650)

            # 1) settings: sync card defaults
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector("#sync-toggle", state="attached")
            check(not page.locator("#sync-toggle").is_checked(), "auto sync is off by default")
            check(page.locator("#sync-dir").input_value() == "", "sync folder is empty by default")
            check(page.locator("#sync-device-name").input_value().strip() != "", "device has a default name")
            check("还没有同步过" in page.locator(".sync-status").inner_text(), "sync status starts empty")

            # 2) set sync folder -> save -> sync now
            page.fill("#sync-dir", str(shared))
            page.dispatch_event("#sync-dir", "change")
            page.wait_for_timeout(500)
            check(get_state(page)["settings"]["syncDir"] == str(shared), "sync folder is saved")
            page.locator("label.switch:has(#sync-toggle)").click()
            page.wait_for_timeout(500)
            check(get_state(page)["settings"]["syncEnabled"] is True, "auto sync can be enabled")
            page.click('[data-action="sync-now"]')
            page.wait_for_function("() => !!document.querySelector('.sync-status')?.innerText.includes('上次同步')")
            st = get_state(page)
            check(bool(st["sync"]["lastSyncAt"]) and (shared / "devices").is_dir(), "manual sync writes a device snapshot")
            check(len(list((shared / "devices").glob("*.json"))) >= 2, "snapshot + meta files are created in the shared folder")
            check(any("还没有发现另一台设备" in t for t in [page.locator(".sync-status").inner_text()]),
                  "sync status explains when no peer device was found yet")

            # 3) LAN (phone) access card
            check(not page.locator("#lan-toggle").is_checked(), "phone access is off by default")
            page.locator("label.switch:has(#lan-toggle)").click()
            page.wait_for_selector(".lan-url", timeout=8000)
            lan = get_state(page)["lan"]
            check(lan["enabled"] and lan["port"] > 0, "LAN listener starts when enabled")
            url = page.locator(".lan-url").first.inner_text().strip()
            check(url.startswith("http://") and f":{lan['port']}/" in url, "phone URL is shown in settings")
            page.screenshot(path=str(SHOTS / "v120_settings_sync.png"))
            page.locator(".lan-url").first.click()
            page.wait_for_timeout(400)
            page.locator("label.switch:has(#lan-toggle)").click()
            page.wait_for_timeout(500)
            check(not get_state(page)["lan"]["enabled"], "LAN listener stops when disabled")
            check(page.locator(".lan-url").count() == 0, "phone URL disappears after disabling")

            # turn auto sync off again so the rest of the test is deterministic
            page.locator("label.switch:has(#sync-toggle)").click()
            page.wait_for_timeout(400)

            # 4) phone viewport: bottom navigation, single column, no horizontal scroll
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True,
                                       device_scale_factor=2)
            mp = mctx.new_page()
            mp.on("pageerror", lambda e: errors.append("mobile pageerror: " + str(e)))
            mp.on("console", lambda m: errors.append("mobile console.error: " + m.text) if m.type == "error" else None)
            mp.goto(BASE + "/", wait_until="networkidle")
            mp.wait_for_selector("#lock:not(.hidden) .keypad")
            kb = mp.locator("#lock .keypad").bounding_box()
            check(kb and kb["x"] >= 0 and kb["x"] + kb["width"] <= 392, "lock keypad fits the phone width")
            unlock(mp)
            mp.wait_for_selector(".today-hero")
            mp.wait_for_timeout(650)
            rail_box = mp.locator(".rail").bounding_box()
            check(rail_box and rail_box["y"] > 700, "phone layout moves the navigation to the bottom")
            check(mp.locator(".winbar").is_hidden(), "desktop window buttons are hidden on phones")
            over = mp.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check(over <= 2, "today view has no horizontal overflow on a 390px screen")
            check(mp.locator(".today-hero .today-days").is_visible(), "today hero is visible on phone")
            mp.screenshot(path=str(SHOTS / "v120_mobile_today.png"), full_page=False)

            mp.locator('button.nav[data-view="plan"]').click()
            mp.wait_for_selector(".cal-grid")
            over = mp.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check(over <= 2, "plan calendar fits the phone width")
            mp.screenshot(path=str(SHOTS / "v120_mobile_plan.png"))

            mp.locator('button.nav[data-view="map"]').click()
            mp.wait_for_selector(".map-card canvas")
            mp.wait_for_timeout(700)
            over = mp.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check(over <= 2, "map view fits the phone width")
            mp.screenshot(path=str(SHOTS / "v120_mobile_map.png"))

            mp.locator('button.nav[data-view="settings"]').click()
            mp.wait_for_selector("#sync-toggle", state="attached")
            over = mp.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check(over <= 2, "settings view fits the phone width")
            mp.screenshot(path=str(SHOTS / "v120_mobile_settings.png"))
            mctx.close()

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI7 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)
        shutil.rmtree(shared, ignore_errors=True)


if __name__ == "__main__":
    main()
