# -*- coding: utf-8 -*-
"""UI test part 2: map interactions, photo cover/delete, city delete, password change."""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata2"
PORT = 8770
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SAMPLE = APP / "devdata" / "photos" / "demo_xiamen_sea.jpg"


def check(cond, msg):
    if not cond:
        raise AssertionError("FAIL: " + msg)
    print("  ok -", msg)


def get_state(page):
    return page.evaluate("fetch('/api/state').then(r=>r.json()).then(d=>d.state)")


def main():
    if DATA.exists():
        shutil.rmtree(DATA)
    env = dict(os.environ, OUR_UNIVERSE_DATA=str(DATA))
    proc = subprocess.Popen([sys.executable, str(APP / "main.py"), "--serve-only", "--port", str(PORT), "--data", str(DATA)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    errors = []
    try:
        for _ in range(50):
            try:
                with urllib.request.urlopen(BASE + "/api/ping", timeout=5) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.2)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=EDGE, headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
            page.on("console", lambda m: errors.append("console.error: " + m.text) if m.type == "error" else None)
            page.goto(BASE + "/", wait_until="networkidle")
            page.wait_for_selector("#lock:not(.hidden) .keypad")
            for k in ["0", "4", "2", "7"]:
                page.click(f'[data-key="{k}"]')
            page.wait_for_selector("#app:not(.hidden)")
            page.click('button.nav[data-view="map"]')
            page.wait_for_selector(".marker")
            page.wait_for_timeout(600)

            # zoom controls
            box0 = page.locator('.marker:has(.mlabel:text-is("成都"))').bounding_box()
            page.click('[data-action="map-zoom-in"]')
            page.click('[data-action="map-zoom-in"]')
            page.wait_for_timeout(300)
            box1 = page.locator('.marker:has(.mlabel:text-is("成都"))').bounding_box()
            check(abs(box1["x"] - box0["x"]) > 5 or abs(box1["y"] - box0["y"]) > 5, "zoom in moves markers")
            # drag pan
            canvas = page.locator("#map-canvas").bounding_box()
            cx, cy = canvas["x"] + canvas["width"] / 2, canvas["y"] + canvas["height"] / 2
            page.mouse.move(cx, cy)
            page.mouse.down()
            page.mouse.move(cx - 120, cy + 40, steps=6)
            page.mouse.up()
            page.wait_for_timeout(300)
            box2 = page.locator('.marker:has(.mlabel:text-is("成都"))').bounding_box()
            check(abs(box2["x"] - box1["x"]) > 20, "drag pans map")
            page.click('[data-action="map-reset"]')
            page.wait_for_timeout(300)
            box3 = page.locator('.marker:has(.mlabel:text-is("成都"))').bounding_box()
            check(abs(box3["x"] - box0["x"]) < 3 and abs(box3["y"] - box0["y"]) < 3, "reset restores view")

            # wish marker opens light-up modal -> goes to prefilled city modal
            page.locator('.marker.wish:has(.mlabel:has-text("北京"))').click()
            page.wait_for_selector("#wish-city-form")
            check("点亮「北京」" in page.locator(".modal").inner_text(), "wish marker opens light-up modal")
            page.click('#wish-city-form button[type="submit"]')
            page.wait_for_selector("#city-form")
            check("北京" in page.locator("#picker-selected").inner_text(), "light-up leads to city modal prefilled with 北京")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(200)

            # select Hangzhou, quick add photo via file chooser
            page.locator('.marker:has(.mlabel:text-is("杭州"))').click()
            page.wait_for_selector("#city-panel h2")
            check(page.locator("#city-panel .pgrid .cell img").count() == 3, "Hangzhou starts with 3 photos")
            with page.expect_file_chooser() as fc:
                page.locator("#city-panel .pgrid .add").click()
            fc.value.set_files(str(SAMPLE))
            page.wait_for_timeout(1800)
            check(page.locator("#city-panel .pgrid .cell img").count() == 3, "grid still shows 3 photos + add tile")
            st = get_state(page)
            hz = [c for c in st["cities"] if c["name"] == "杭州"][0]
            check(len(hz["photos"]) == 4, "quick add uploaded 4th photo")

            # lightbox: open, set cover on a non-cover photo, delete one
            page.locator("#city-panel .pgrid .cell img").nth(1).click()
            page.wait_for_selector(".lightbox")
            check(page.locator(".lightbox .lb-count").inner_text().strip() == "2 / 4", "lightbox 2/4")
            page.click('[data-action="lb-cover"]')
            page.wait_for_timeout(600)
            st = get_state(page)
            hz = [c for c in st["cities"] if c["name"] == "杭州"][0]
            check(hz["photos"][0]["is_cover"] == 1 and hz["photos"][0]["caption"] == "河坊街", "cover updated to 河坊街")
            # delete current photo in lightbox
            page.click('[data-action="lb-delete"]')
            page.wait_for_selector('[data-action="confirm-ok"]')
            page.click('[data-action="confirm-ok"]')
            page.wait_for_timeout(800)
            st = get_state(page)
            hz = [c for c in st["cities"] if c["name"] == "杭州"][0]
            check(len(hz["photos"]) == 3, "delete photo from lightbox -> 3 photos")
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)

            # edit modal delete city button exists
            page.click('[data-action="edit-city"]')
            page.wait_for_selector("#city-form")
            check(page.locator('#city-form [data-action="delete-city"]').count() == 1, "edit modal has delete city button")
            page.click('#city-form [data-action="delete-city"]')
            page.wait_for_selector('[data-action="confirm-ok"]')
            page.click('[data-action="confirm-ok"]')
            page.wait_for_timeout(900)
            st = get_state(page)
            check(len(st["cities"]) == 5 and not any(c["name"] == "杭州" for c in st["cities"]), "delete city from edit modal")
            check(page.locator(".marker").count() == 7, "marker removed after city delete")

            # settings: change password and disable/enable toggle
            page.click('.nav[data-view="settings"]')
            page.wait_for_selector("#pw-toggle", state="attached")
            page.locator("label.switch:has(#pw-toggle)").click()
            page.wait_for_timeout(500)
            st = get_state(page)
            check(st["settings"]["passwordEnabled"] is False, "toggle disables password")
            page.locator("label.switch:has(#pw-toggle)").click()
            page.wait_for_timeout(500)
            st = get_state(page)
            check(st["settings"]["passwordEnabled"] is True, "toggle enables password")
            page.fill('#password-form [name="pw1"]', "5200")
            page.fill('#password-form [name="pw2"]', "5200")
            page.click('#password-form button[type="submit"]')
            page.wait_for_timeout(600)
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#lock:not(.hidden) .keypad")
            for k in ["5", "2", "0", "0"]:
                page.click(f'[data-key="{k}"]')
            page.wait_for_selector("#app:not(.hidden)")
            check(True, "new password 5200 unlocks after reload")

            # theme persisted via API after switching
            page.click('.nav[data-view="settings"]')
            page.wait_for_selector(".theme-swatch")
            page.click('.theme-swatch[data-theme="taro"]')
            page.wait_for_timeout(500)
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#lock:not(.hidden) .keypad")
            for k in ["5", "2", "0", "0"]:
                page.click(f'[data-key="{k}"]')
            page.wait_for_selector("#app:not(.hidden)")
            page.wait_for_timeout(500)
            check(page.evaluate("document.documentElement.dataset.theme") == "taro", "theme persists after reload")
            browser.close()

        check(not errors, "no JS errors: " + " | ".join(errors[:3]))
        print("\nALL UI2 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        if DATA.exists():
            shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
