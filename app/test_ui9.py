# -*- coding: utf-8 -*-
"""UI test part 9 (v1.4): recycle bin (delete -> restore from settings), search
suggestions (recent searches + built-in city completions + keyboard navigation),
desktop floating widget switch and the photo metadata cleanup button."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata9"
PORT = 8777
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

            st = get_state(page)
            check(st["settings"]["widgetEnabled"] is False, "floating widget is off by default")
            check(st["trashCount"] == 0, "recycle bin starts empty")

            # 1) settings: widget switch + recycle bin / privacy card
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector("#widget-toggle", state="attached")
            check(not page.locator("#widget-toggle").is_checked(), "widget toggle starts unchecked")
            page.locator("label.switch:has(#widget-toggle)").click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetEnabled === true)")
            page.wait_for_timeout(200)
            check(get_state(page)["settings"]["widgetEnabled"] is True, "widget switch can be enabled")
            page.locator("label.switch:has(#widget-toggle)").click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetEnabled === false)")
            page.wait_for_timeout(200)
            check(get_state(page)["settings"]["widgetEnabled"] is False, "widget switch can be disabled again")
            priv = page.locator(".set-card:has([data-action='open-trash'])").inner_text()
            check("回收站" in priv and "定位信息" in priv, "settings show the recycle bin / photo privacy card")
            notif = page.locator(".set-card:has(#notify-toggle)").inner_text()
            check("那年今日" in notif and "对方更新" in notif, "notification card mentions on-this-day and partner updates")
            page.screenshot(path=str(SHOTS / "v140_settings_privacy.png"))

            # empty recycle bin modal
            page.click('[data-action="open-trash"]')
            page.wait_for_selector("#trash-list .mem-empty:has-text('空的')", timeout=8000)
            check("空的" in page.locator("#trash-list").inner_text(), "empty recycle bin explains itself")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(300)

            # 2) search suggestions: typing a city completes from existing + built-in lists
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.click('[data-action="open-search"]')
            page.wait_for_selector("#global-search")
            page.fill("#global-search", "杭")
            page.wait_for_selector("#search-suggest .ss-item")
            sug_text = page.locator("#search-suggest").inner_text()
            check("杭州" in sug_text, "typing 杭 suggests the visited city 杭州")
            page.wait_for_timeout(350)
            page.screenshot(path=str(SHOTS / "v140_search_suggest.png"))
            # clicking the city suggestion jumps straight to the city card
            page.locator("#search-suggest .ss-item:has-text('杭州')").first.click()
            page.wait_for_selector("#city-panel h2")
            check(page.locator("#city-panel h2").inner_text().strip() == "杭州", "city suggestion opens the city card")
            st = get_state(page)
            hz_before = next(c for c in st["cities"] if c["name"] == "杭州")
            check(len(hz_before["photos"]) == 3, "杭州 has 3 photos before deletion")

            # 3) delete the city -> goes to the recycle bin
            page.click('#city-panel [data-action="edit-city"]')
            page.wait_for_selector('.modal [data-action="delete-city"]')
            page.click('.modal [data-action="delete-city"]')
            page.wait_for_selector('.confirm-backdrop [data-action="confirm-ok"]')
            check("回收站" in page.locator(".confirm-backdrop").inner_text(), "delete confirmation mentions the recycle bin")
            page.click('.confirm-backdrop [data-action="confirm-ok"]')
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>!d.state.cities.some(c=>c.name==='杭州'))")
            page.wait_for_timeout(400)
            st = get_state(page)
            check(st["trashCount"] == 1, "deleted city is moved to the recycle bin")
            check(not any(c["name"] == "杭州" for c in st["cities"]), "city disappears from the map state")

            # 4) restore from settings -> recycle bin
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector('[data-action="open-trash"]')
            check("（1）" in page.locator('[data-action="open-trash"]').inner_text(), "settings shows the recycle bin count")
            page.click('[data-action="open-trash"]')
            page.wait_for_selector("#trash-list .trash-item")
            check(page.locator("#trash-list .trash-item").count() == 1, "recycle bin modal lists the deleted city")
            item_text = page.locator("#trash-list .trash-item").first.inner_text()
            check("杭州" in item_text and "3 张照片" in item_text, "recycle bin item shows the city and its photo count")
            page.screenshot(path=str(SHOTS / "v140_trash_modal.png"))
            page.locator('#trash-list [data-action="trash-restore"]').first.click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.cities.some(c=>c.name==='杭州') && d.state.trashCount === 0)")
            page.wait_for_timeout(500)
            st = get_state(page)
            hz_after = next(c for c in st["cities"] if c["name"] == "杭州")
            check(len(hz_after["photos"]) == 3, "restored city keeps all 3 photos")
            check(len(hz_after.get("memories") or []) >= 1, "restored city keeps its memory fragments")
            check(hz_after["story"] == hz_before["story"], "restored city keeps its story")
            thumb = hz_after["photos"][0]["thumb"]
            status = page.evaluate("(u) => fetch(u).then(r => r.status)", f"/media/thumbs/{thumb}")
            check(status == 200, "restored photo thumbnail is served again")
            page.wait_for_selector("#trash-list .mem-empty:has-text('空的')", timeout=8000)
            check("空的" in page.locator("#trash-list").inner_text(), "recycle bin is empty after restoring")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(300)

            # 5) photo metadata cleanup button
            page.wait_for_selector('[data-action="strip-exif"]')
            page.click('[data-action="strip-exif"]')
            page.wait_for_selector("#toast-root .toast, #toast-root div", timeout=8000)
            page.wait_for_timeout(400)
            toast_text = page.locator("#toast-root").inner_text()
            check("照片" in toast_text, "photo metadata cleanup reports a result")
            st = get_state(page)
            check(any(c["name"] == "杭州" for c in st["cities"]), "data stays intact after metadata cleanup")

            # 6) search suggestions: recent search appears when the box is empty, and
            #    built-in (not yet visited) city names are completed too
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.click('[data-action="open-search"]')
            page.wait_for_selector("#global-search")
            page.wait_for_selector("#search-suggest .ss-item")
            check("最近搜索" in page.locator("#search-suggest").inner_text(), "empty search box lists recent searches")
            check("杭州" in page.locator("#search-suggest").inner_text(), "recent search remembers 杭州")
            page.fill("#global-search", "长沙")
            page.wait_for_selector("#search-suggest .ss-item")
            check("长沙" in page.locator("#search-suggest").inner_text(), "built-in city names are suggested before they are visited")
            page.keyboard.press("ArrowDown")
            page.wait_for_selector("#search-suggest .ss-item.active")
            check(page.locator("#search-suggest .ss-item.active").count() == 1, "arrow key highlights a suggestion")
            page.keyboard.press("Enter")
            page.wait_for_function("() => !document.querySelector('#search-suggest') || document.querySelector('#search-suggest').classList.contains('hidden')")
            page.wait_for_timeout(400)
            check("长沙" in page.locator("#search-results").inner_text(), "enter on a suggestion runs the search")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI9 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
