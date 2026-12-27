# -*- coding: utf-8 -*-
"""UI test part 5 (v1.0.6): API session gate, confirm overlay, reminder race guard,
keyboard accessibility, daily save idempotency, backup info & global poster."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata5"
PORT = 8773
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"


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
            page.on("console", lambda m: errors.append("console.error: " + m.text) if m.type == "error" and "401" not in m.text else None)
            page.goto(BASE + "/", wait_until="networkidle")
            page.wait_for_selector("#lock:not(.hidden) .keypad")

            # 1) API is locked until unlock (session cookie)
            st = page.evaluate("() => fetch('/api/state').then(r => r.status)")
            check(st == 401, "API state returns 401 before unlock")
            boot = page.evaluate("() => fetch('/api/bootstrap').then(r => r.json())")
            check(boot["ok"] and boot["passwordEnabled"] is True and "dataDir" not in boot, "bootstrap is safe for lock screen")

            unlock(page)
            page.wait_for_selector(".today-hero")
            page.wait_for_timeout(600)

            # 2) keyboard accessibility on non-button action cards
            check(page.locator(".today-next").get_attribute("role") == "button" and page.locator(".today-next").get_attribute("tabindex") == "0",
                  "clickable overview card is keyboard focusable")
            page.locator(".today-next").focus()
            page.keyboard.press("Enter")
            page.wait_for_selector(".anniv-hero")
            check("anniv" in page.url, "Enter activates the focused card (navigates to 纪念日)")
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")

            # 3) confirm dialog overlays instead of destroying the city edit modal
            page.click('button.nav[data-view="map"]')
            page.wait_for_selector(".marker")
            page.locator('.marker:has(.mlabel:text-is("杭州"))').click()
            page.wait_for_selector("#city-panel h2")
            page.click('[data-action="edit-city"]')
            page.wait_for_selector("#city-form")
            n_photos = page.locator("#edit-photo-grid .photo-edit").count()
            check(n_photos == 3, "Hangzhou edit modal shows 3 photos")
            page.fill('#city-form [name="story"]', "还没有保存的修改")
            page.locator('#edit-photo-grid .photo-edit .tools button', has_text="删除").first.click()
            page.wait_for_selector("#confirm-root .confirm-backdrop")
            check(page.locator("#city-form").count() == 1, "city modal stays underneath the confirm overlay")
            page.click('#confirm-root [data-action="confirm-cancel"]')
            page.wait_for_timeout(250)
            check(page.locator("#confirm-root .confirm-backdrop").count() == 0, "confirm overlay closes on cancel")
            check(page.locator("#city-form").count() == 1, "city modal survives cancelling delete")
            check(page.locator("#edit-photo-grid .photo-edit").count() == n_photos, "no photo was deleted")
            check(page.input_value('#city-form [name="story"]') == "还没有保存的修改", "unsaved edits survive cancelling delete")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 4) reminder popup waits for an open modal instead of clobbering it
            page.evaluate("""async () => {
              const d = new Date();
              const s = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
              await fetch('/api/anniversary/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: '测试纪念日', date: s, yearly: true }) });
            }""")
            page.evaluate("() => localStorage.clear()")
            page.reload(wait_until="networkidle")
            unlock(page)
            page.click('[data-action="add-city"]')
            page.wait_for_selector("#city-form")
            page.wait_for_timeout(2300)
            check(page.locator("#city-form").count() == 1, "reminder does not replace the dialog opened right after unlock")
            check(page.locator(".remind-list").count() == 0, "reminder is deferred while a dialog is open")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_selector(".remind-list", timeout=6000)
            check("测试纪念日" in page.locator(".modal").inner_text(), "deferred reminder appears after the dialog closes")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(300)

            # 5) daily Q&A save button cannot create duplicate moments
            page.evaluate("""async () => {
              await fetch('/api/daily/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ author: '小雨', text: '白色外套' }) });
              await fetch('/api/daily/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ author: '阿林', text: '米色毛衣' }) });
            }""")
            page.reload(wait_until="networkidle")
            unlock(page)
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector('[data-action="daily-save"]')
            page.evaluate("() => { const b = document.querySelector('[data-action=\\'daily-save\\']'); b.click(); b.click(); b.click(); }")
            page.wait_for_selector("#daily-card .chip.static.active")
            page.wait_for_timeout(600)
            st = get_state(page)
            daily_moments = [m for m in st["moments"] if m["source"] == "daily"]
            check(len(daily_moments) == 1, "rapid clicks create exactly one daily moment")

            # 6) settings shows automatic backup info and global poster works
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector('[data-action="make-poster"]')
            body = page.locator("#app").inner_text()
            check("自动备份" in body and "保留最近 7 份" in body, "settings explains automatic backups")
            page.click('[data-action="make-poster"]')
            page.wait_for_selector(".modal img", timeout=10000)
            check("我们的海报" in page.locator(".modal").inner_text() and page.locator(".poster-tabs .chip").count() == 4, "poster modal opens with 4 templates")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI5 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
