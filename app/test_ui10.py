# -*- coding: utf-8 -*-
"""UI test part 10 (v1.5): end-to-end encryption switch in settings, WebDAV direct
sync fields + connection test, memory book modal (HTML / PDF export) and the yearly
book entry on the wrapped page."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata10"
PORT = 8778
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOTS = Path(__file__).resolve().parent.parent / "preview" / "shots"

sys.path.insert(0, str(APP))
from fake_webdav import FakeWebDAV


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
    DATA.mkdir(parents=True, exist_ok=True)
    shared = DATA / "_ui_shared"
    shared.mkdir(parents=True, exist_ok=True)
    dav = FakeWebDAV(DATA / "_ui_davroot").start()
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
            page.wait_for_timeout(500)

            # 1) settings: sync mode chips + e2ee box
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector('[data-action="set-sync-mode"]')
            check(page.locator('[data-action="set-sync-mode"]').count() == 2, "sync card offers folder and WebDAV modes")
            card = page.locator(".set-card:has(#sync-toggle)").inner_text()
            check("端到端加密" in card and "未开启" in card, "sync card shows the e2ee section")
            check(page.locator('[data-action="e2ee-enable"]').count() == 1, "e2ee enable button is present")
            page.fill("#sync-dir", str(shared))
            page.locator("#sync-dir").press("Tab")
            page.wait_for_function("(d) => fetch('/api/state').then(r=>r.json()).then(s=>s.state.sync.dir === d)", arg=str(shared))
            check(True, "sync folder can be set from settings")

            # 2) e2ee: short passphrase rejected client-side, then enable
            page.fill("#e2ee-pass", "123")
            page.click('[data-action="e2ee-enable"]')
            page.wait_for_function("() => document.querySelector('#toast-root').innerText.includes('至少 6 位')")
            st = get_state(page)
            check(st["sync"]["e2ee"]["encrypted"] is False, "short passphrase does not enable encryption")
            page.fill("#e2ee-pass", "ui-secret-15")
            page.click('[data-action="e2ee-enable"]')
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.sync.e2ee.encrypted && d.state.sync.e2ee.unlocked)")
            page.wait_for_selector('[data-action="e2ee-disable"]', timeout=15000)
            page.wait_for_timeout(300)
            check((shared / "sync_e2ee.json").is_file(), "e2ee config is written to the shared folder")
            devs = [f.name for f in (shared / "devices").iterdir() if f.is_file()]
            check(devs and all(n.endswith(".enc") for n in devs), "snapshots in the shared folder are encrypted")
            check(page.locator('[data-action="e2ee-disable"]').count() == 1, "settings switch to the encrypted state")
            check("已解锁" in page.locator("#e2ee-box").inner_text(), "e2ee box shows the unlocked badge")
            page.locator("#e2ee-box").scroll_into_view_if_needed()
            page.wait_for_timeout(2500)
            page.screenshot(path=str(SHOTS / "v150_settings_e2ee.png"))

            # 3) disable encryption through the confirm dialog
            page.click('[data-action="e2ee-disable"]')
            page.wait_for_selector('.confirm-backdrop [data-action="confirm-ok"]')
            page.click('.confirm-backdrop [data-action="confirm-ok"]')
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>!d.state.sync.e2ee.encrypted)")
            page.wait_for_selector('[data-action="e2ee-enable"]', timeout=15000)
            page.wait_for_timeout(300)
            check(not (shared / "sync_e2ee.json").exists(), "disabling e2ee removes the config")
            check(page.locator('[data-action="e2ee-enable"]').count() == 1, "settings return to the unencrypted state")

            # 4) WebDAV mode: fields, save + connection test against the local fake server
            page.click('[data-action="set-sync-mode"][data-mode="webdav"]')
            page.wait_for_selector("#webdav-url")
            check(page.locator("#sync-dir").count() == 0, "folder field hides in WebDAV mode")
            page.fill("#webdav-url", dav.url)
            page.fill("#webdav-user", "davuser")
            page.fill("#webdav-pass", "davpass")
            page.fill("#webdav-dir", "我们的恋爱日志")
            page.click('[data-action="webdav-test"]')
            page.wait_for_function("(u) => fetch('/api/state').then(r=>r.json()).then(d=>d.state.sync.webdav.url === u && d.state.sync.webdav.passSet)", arg=dav.url)
            page.wait_for_function("() => document.querySelector('#toast-root').innerText.includes('连接成功')", timeout=15000)
            page.wait_for_selector('[data-action="set-sync-mode"][data-mode="webdav"].active', timeout=15000)
            check((dav.root / "我们的恋爱日志" / "devices").is_dir(), "WebDAV test creates the remote folders")
            st = get_state(page)
            check(st["settings"]["syncMode"] == "webdav" and st["settings"]["webdavPassSet"] is True, "WebDAV settings saved")
            check("davpass" not in str(st), "webdav password is never sent back to the page")
            page.locator("#webdav-url").scroll_into_view_if_needed()
            page.wait_for_timeout(2500)
            page.screenshot(path=str(SHOTS / "v150_settings_webdav.png"))
            page.click('[data-action="set-sync-mode"][data-mode="folder"]')
            page.wait_for_selector("#sync-dir")
            check(True, "switching back to folder mode restores the folder field")

            # 5) memory book modal: year chips + HTML export + PDF export
            check(page.locator('[data-action="open-book"]').count() == 1, "data card has a memory book button")
            page.click('[data-action="open-book"]')
            page.wait_for_selector("#book-years .chip")
            check(page.locator("#book-years .chip").count() >= 2, "book modal lists year filters")
            page.click('#book-years .chip[data-year="2025"]')
            check("active" in (page.locator('#book-years .chip[data-year="2025"]').get_attribute("class") or ""), "year chip can be selected")
            page.click('[data-action="book-export"]')
            page.wait_for_selector("#book-result .book-done", timeout=30000)
            res_text = page.locator("#book-result").inner_text()
            check("HTML 回忆书已生成" in res_text and ".html" in res_text, "HTML memory book export reports success")
            htmls = list((DATA / "books").glob("恋爱日志回忆书_2025年_*.html"))
            check(len(htmls) == 1 and htmls[0].stat().st_size > 50000, "HTML memory book file is written to books/")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v150_book_modal.png"))
            page.click('[data-action="book-pdf"]')
            page.wait_for_function("() => { const el = document.querySelector('#book-result'); return el && el.innerText.includes('PDF 回忆书已生成'); }", timeout=120000)
            pdfs = list((DATA / "books").glob("恋爱日志回忆书_2025年_*.pdf"))
            check(len(pdfs) == 1 and pdfs[0].read_bytes()[:5] == b"%PDF-", "PDF memory book file is written to books/")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(300)

            # 6) wrapped page: yearly memory book entry
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.click('[data-action="open-wrapped"]')
            page.wait_for_selector(".wrapped-hero")
            check(page.locator('[data-action="wrapped-book"]').count() == 1, "wrapped page has a yearly memory book button")
            page.click('[data-action="wrapped-book"]')
            page.wait_for_selector("#book-years .chip.active")
            active_year = page.locator("#book-years .chip.active").inner_text()
            check(str(page.evaluate("new Date().getFullYear()")) in active_year, "wrapped page opens the book modal for that year")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(200)

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI10 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        dav.cleanup()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
