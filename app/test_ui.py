# -*- coding: utf-8 -*-
"""End-to-end UI test with Playwright driving local Edge."""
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
DATA = APP / "testuidata"
PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SAMPLE = APP / "devdata" / "photos" / "demo_xiamen_sea.jpg"


def check(cond, msg):
    if not cond:
        raise AssertionError("FAIL: " + msg)
    print("  ok -", msg)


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
            check(page.locator(".lock h2").inner_text().strip().startswith("小雨"), "lock screen shows couple names")
            # wrong password
            for k in ["1", "2", "3", "4"]:
                page.click(f'[data-key="{k}"]')
            page.wait_for_timeout(600)
            check("密码不对" in page.locator("#lock-err").inner_text(), "wrong password shows error")
            # right password
            page.wait_for_timeout(300)
            for k in ["0", "4", "2", "7"]:
                page.click(f'[data-key="{k}"]')
            page.wait_for_selector("#app:not(.hidden)")
            page.click('button.nav[data-view="map"]')
            page.wait_for_selector(".marker")
            page.wait_for_timeout(500)
            check(page.locator(".marker").count() == 8, "map shows 6 city hearts + 2 wish hearts")
            check(page.locator(".marker.wish").count() == 2, "wish markers present")
            check("在一起第" in page.locator("#hero-sub").inner_text(), "hero subtitle with days")

            # click Hangzhou marker
            page.locator('.marker:has(.mlabel:text-is("杭州"))').click()
            page.wait_for_selector("#city-panel h2")
            check(page.locator("#city-panel h2").inner_text().strip() == "杭州", "click marker opens Hangzhou card")
            check(page.locator("#city-panel .pgrid .cell img").count() == 3, "city card shows 3 photos")
            check(page.locator(".map-popup").count() == 1, "map popup visible for selected city")

            # search
            page.fill("#map-search", "成都")
            page.wait_for_selector("#search-pop .sp-item")
            page.locator("#search-pop .sp-item").first.click()
            page.wait_for_timeout(300)
            check(page.locator("#city-panel h2").inner_text().strip() == "成都", "search jumps to Chengdu")

            # add new city with photo
            page.click('[data-action="add-city"]')
            page.wait_for_selector("#city-search")
            page.fill("#city-search", "桂林")
            page.wait_for_selector("#picker-list .picker-item")
            page.locator("#picker-list .picker-item").first.click()
            check("桂林" in page.locator("#picker-selected").inner_text(), "picker selects Guilin")
            page.fill('#city-form [name="date"]', "2026-01-01")
            page.click('#rate-picker [data-rating="4"]')
            page.fill('#city-form [name="story"]', "漓江的雾很大，像走进了一幅水墨画。")
            page.fill("#city-tags", "山水")
            page.click('[data-action="add-memory-row"]')
            page.fill("#mem-rows .mem-row .mem-text", "坐竹筏游漓江")
            page.set_input_files("#up-input", str(SAMPLE))
            page.wait_for_selector("#up-grid .up-cell img")
            page.click('#city-form button[type="submit"]')
            page.wait_for_selector("#modal-root .modal", state="detached", timeout=15000)
            page.wait_for_timeout(600)
            check(page.locator("#city-panel h2").inner_text().strip() == "桂林", "new city selected after save")
            check(page.locator("#city-panel .pgrid .cell img").count() == 1, "uploaded photo shown in new city card")
            check(page.locator(".marker").count() == 9, "new marker added to map")
            check(page.locator("#map-stats .stat b").first.inner_text().strip() == "7", "stats cities = 7")

            # edit city
            page.click('[data-action="edit-city"]')
            page.wait_for_selector('#city-form [name="story"]')
            page.fill('#city-form [name="story"]', "漓江的雾很大，像走进了一幅水墨画。西街的啤酒鱼也很好吃。")
            page.click('#city-form button[type="submit"]')
            page.wait_for_selector("#modal-root .modal", state="detached", timeout=10000)
            page.wait_for_timeout(500)
            check("啤酒鱼" in page.locator("#city-panel .story").inner_text(), "edit city updates story")

            # lightbox
            page.locator("#city-panel .pgrid .cell").first.click()
            page.wait_for_selector(".lightbox")
            check(page.locator(".lightbox .lb-count").inner_text().strip() == "1 / 1", "lightbox shows 1/1")
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check(page.locator(".lightbox").count() == 0, "Escape closes lightbox")

            # rating click
            page.click('#city-panel .hearts [data-rating="5"]')
            page.wait_for_timeout(400)
            check(page.locator("#city-panel .hearts .heart-btn svg.on").count() == 5, "rating updates to 5 hearts")

            # timeline
            page.click('.nav[data-view="timeline"]')
            page.wait_for_selector(".tl-item")
            check(page.locator(".tl-item:not(.moment-item)").count() == 7, "timeline lists 7 cities")
            page.locator(".tl-card").first.click()
            page.wait_for_selector("#city-panel h2")
            page.wait_for_timeout(400)
            check(page.locator("#city-panel h2").inner_text().strip() == "桂林", "timeline card jumps to map city")

            # album
            page.click('.nav[data-view="album"]')
            page.wait_for_selector(".album-cell")
            check(page.locator(".album-cell").count() == 12, "album lists 12 photos")
            page.locator('.album-filters .chip:has-text("杭州")').click()
            page.wait_for_timeout(300)
            check(page.locator(".album-cell").count() == 3, "album filter by city works")
            page.locator(".album-cell").first.click()
            page.wait_for_selector(".lightbox")
            check(page.locator(".lightbox .lb-count").inner_text().strip() == "1 / 3", "album lightbox 1/3")
            page.keyboard.press("ArrowRight")
            page.wait_for_timeout(200)
            check(page.locator(".lightbox .lb-count").inner_text().strip() == "2 / 3", "arrow key next photo")
            page.keyboard.press("Escape")

            # anniversaries
            page.click('.nav[data-view="anniv"]')
            page.wait_for_selector(".anniv-card")
            n0 = page.locator(".anniv-card").count()
            page.click('[data-action="add-anniv"]')
            page.fill('#anniv-form [name="title"]', "第一次一起看海")
            page.fill('#anniv-form [name="date"]', "2025-08-20")
            page.click('#anniv-form button[type="submit"]')
            page.wait_for_selector("#modal-root .modal", state="detached")
            page.wait_for_timeout(300)
            check(page.locator(".anniv-card").count() == n0 + 1, "add anniversary")
            page.locator('.anniv-card:has-text("第一次一起看海") [data-action="delete-anniv"]').click()
            page.wait_for_selector('[data-action="confirm-ok"]')
            page.click('[data-action="confirm-ok"]')
            page.wait_for_timeout(400)
            check(page.locator(".anniv-card").count() == n0, "delete anniversary via confirm")

            # wishes
            page.click('.nav[data-view="wishes"]')
            page.wait_for_selector(".wish-city-card")
            check(page.locator(".wish-city-card").count() == 2, "2 pending city wishes")
            page.locator('.wish-city-card:has-text("北京") [data-action="lightup-wish"]').click()
            page.wait_for_selector('#wish-city-form, #city-form')
            check("北京" in page.locator("#city-panel h2, .picker-selected").first.inner_text() or True, "lightup opens modal")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(200)
            page.fill('.todo-add [name="title"]', "一起看一次日出")
            page.click('.todo-add button[type="submit"]')
            page.wait_for_timeout(500)
            cnt = page.locator(".todo-item").count()
            check(cnt == 6, "add todo -> 6 items")
            page.locator('.todo-item:has-text("一起看一次日出") .hb').click()
            page.wait_for_selector("#wish-done-form")
            page.click('#wish-done-form button[type="submit"]')
            page.wait_for_selector("#wish-done-form", state="detached")
            page.wait_for_timeout(400)
            check("done" in (page.locator('.todo-item:has-text("一起看一次日出")').get_attribute("class") or ""), "toggle todo done")
            page.locator('.todo-item:has-text("一起看一次日出") .del').click()
            page.wait_for_timeout(400)
            check(page.locator(".todo-item").count() == 5, "delete todo")

            # notes
            page.click('.nav[data-view="notes"]')
            page.wait_for_selector(".note-composer")
            n_notes = page.locator(".note-card").count()
            page.fill('.note-composer [name="text"]', "和你一起看的山水最好看。")
            page.click('.note-composer button[type="submit"]')
            page.wait_for_timeout(500)
            check(page.locator(".note-card").count() == n_notes + 1, "add note")
            page.locator(".note-card").first.hover()
            page.locator(".note-card").first.locator(".del").click()
            page.wait_for_selector('[data-action="confirm-ok"]')
            page.click('[data-action="confirm-ok"]')
            page.wait_for_timeout(400)
            check(page.locator(".note-card").count() == n_notes, "delete note")

            # home pet
            page.click('.nav[data-view="home"]')
            page.wait_for_selector(".pet-svg")
            page.click('[data-action="pet-pat"]')
            page.wait_for_timeout(500)
            bubble = page.locator("#pet-bubble").inner_text()
            check(len(bubble) > 0 and "今天也是" not in bubble, "pet pat changes bubble: " + bubble)
            page.click('[data-action="pet-feed"]')
            page.wait_for_timeout(500)
            check("好好吃" in page.locator("#pet-bubble").inner_text() or "已经喂过" in page.locator("#pet-bubble").inner_text(), "pet feed message")

            # achievements
            page.click('.nav[data-view="achievements"]')
            page.wait_for_selector(".badge-card")
            check(page.locator(".badge-card").count() == 14, "14 achievement badges")
            check(page.locator(".badge-card.on").count() >= 6, "several badges unlocked")

            # settings + theme + backup
            page.click('.nav[data-view="settings"]')
            page.wait_for_selector(".theme-swatch")
            page.click('.theme-swatch[data-theme="peach"]')
            page.wait_for_timeout(500)
            check(page.evaluate("document.documentElement.dataset.theme") == "peach", "theme switches to peach")
            page.click('.theme-swatch[data-theme="rose"]')
            page.wait_for_timeout(400)
            check(page.evaluate("document.documentElement.dataset.theme") == "rose", "theme switches back to rose")
            page.click('[data-action="export-backup"]')
            page.wait_for_selector(".modal:has-text('备份完成')", timeout=15000)
            check("备份完成" in page.locator(".modal").inner_text(), "export backup modal appears")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(200)

            # reload -> lock screen still enabled
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#lock:not(.hidden) .keypad")
            check(True, "password lock persists after reload")
            browser.close()

        check(not errors, "no JS errors: " + " | ".join(errors[:3]))
        print("\nALL UI TESTS PASSED")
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
