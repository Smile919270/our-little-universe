# -*- coding: utf-8 -*-
"""UI test part 12 (v1.7): memory book 2.0 (themes / Q&A switch / clickable TOC), floating widget
customization, and mobile-style offline viewing through the service worker."""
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
DATA = APP / "testuidata12"
PORT = 8781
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
    DATA.mkdir(parents=True, exist_ok=True)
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

            def on_console(m):
                if m.type != "error":
                    return
                txt = m.text
                if "ERR_INTERNET_DISCONNECTED" in txt or "Failed to load resource" in txt:
                    return  # expected while the offline phase runs
                errors.append("console.error: " + txt)

            page.on("console", on_console)
            page.goto(BASE + "/", wait_until="networkidle")
            unlock(page)
            page.wait_for_selector(".today-hero")
            page.wait_for_timeout(400)

            # 1) memory book 2.0: themes, Q&A switch, clickable TOC / city index / Q&A chapter
            page.evaluate("""async () => {
              await fetch('/api/daily/answer', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({author:'小雨', text:'书里的第一句回答'})});
              await fetch('/api/daily/answer', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({author:'阿林', text:'书里的第二句回答'})});
            }""")
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector('[data-action="open-book"]')
            page.click('[data-action="open-book"]')
            page.wait_for_selector("#book-themes .chip")
            check(page.locator("#book-themes .chip").count() == 3, "book modal offers three colour themes")
            check(page.locator("#book-qa").is_checked(), "Q&A chapter is included by default")
            page.click('#book-themes .chip[data-theme="night"]')
            check("active" in (page.locator('#book-themes .chip[data-theme="night"]').get_attribute("class") or ""),
                  "night theme chip can be selected")
            page.click('[data-action="book-export"]')
            page.wait_for_selector("#book-result .book-done", timeout=30000)
            res_text = page.locator("#book-result").inner_text()
            check("HTML 回忆书已生成" in res_text and "星夜" in res_text and "个问答" in res_text,
                  "book export result mentions the theme and Q&A count")
            htmls = sorted((DATA / "books").glob("恋爱日志回忆书_全部_*.html"), key=lambda x: x.stat().st_mtime)
            book_html = htmls[-1].read_text(encoding="utf-8")
            check("book-theme-night" in book_html and 'href="#city-1"' in book_html and 'id="city-1"' in book_html
                  and 'class="toc-cities"' in book_html, "book 2.0 has a clickable TOC and city index")
            check('class="qa-item"' in book_html and "书里的第一句回答" in book_html and "书里的第二句回答" in book_html
                  and 'id="qa-' in book_html, "book 2.0 includes the Q&A chapter with both answers")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v170_book_modal.png"))
            # uncheck the Q&A switch and export again -> no Q&A chapter
            page.locator("label.switch:has(#book-qa)").click()
            check(not page.locator("#book-qa").is_checked(), "Q&A switch can be turned off")
            page.click('[data-action="book-export"]')
            page.wait_for_function("() => { const el = document.querySelector('#book-result'); return el && el.innerText.includes('HTML 回忆书已生成'); }", timeout=30000)
            htmls = sorted((DATA / "books").glob("恋爱日志回忆书_全部_*.html"), key=lambda x: x.stat().st_mtime)
            book_html2 = htmls[-1].read_text(encoding="utf-8")
            check('class="qa-item"' not in book_html2 and "book-theme-night" in book_html2,
                  "book without Q&A still keeps the chosen theme")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 2) floating widget customization in settings
            page.wait_for_selector("#widget-card")
            page.locator("#widget-card").scroll_into_view_if_needed()
            page.wait_for_timeout(200)
            check(page.locator("#widget-themes .chip").count() == 5, "widget card offers five colour options")
            page.click('#widget-themes .chip[data-theme="dusk"]')
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetTheme === 'dusk')")
            check(True, "widget theme can be switched to dusk")
            page.locator("#widget-opacity").evaluate("(el) => { el.value = '75'; el.dispatchEvent(new Event('change', {bubbles: true})); }")
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetOpacity === 75)")
            check("75%" in page.locator("#widget-opacity-val").inner_text(), "widget opacity slider saves and updates the label")
            page.locator("label.mini-check:has(#widget-show-daily)").click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetShowDaily === true)")
            check(True, "widget daily question row can be enabled")
            page.locator("label.mini-check:has(#widget-show-couple)").click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetShowCouple === false)")
            check(True, "widget couple row can be hidden")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v170_widget_settings.png"))

            # 3) offline viewing: service worker caches the shell + last state
            page.wait_for_function("""async () => {
              if (!('serviceWorker' in navigator)) return false;
              const reg = await navigator.serviceWorker.ready;
              return !!(reg && reg.active && reg.active.state === 'activated');
            }""", timeout=20000)
            page.wait_for_timeout(800)
            if not page.evaluate("() => !!navigator.serviceWorker.controller"):
                page.reload(wait_until="networkidle")
                page.wait_for_selector(".today-hero", timeout=15000)
                page.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=15000)
            check(page.evaluate("() => !!navigator.serviceWorker.controller"), "service worker controls the page")
            # make sure the state snapshot is cached while online
            page.evaluate("fetch('/api/state').then(r => r.json())")
            page.wait_for_timeout(600)
            cached = page.evaluate("""async () => {
              const names = await caches.keys();
              const key = names.find((k) => k.startsWith('olu-state-'));
              if (!key) return [];
              const c = await caches.open(key);
              const keys = await c.keys();
              return keys.map(k => new URL(k.url).pathname);
            }""")
            check("/api/state" in cached, "service worker caches the latest unlocked state")
            ctx.set_offline(True)
            page.wait_for_function("() => { const b = document.querySelector('#offline-bar'); return b && !b.classList.contains('hidden'); }", timeout=8000)
            check(True, "offline bar appears when the network drops")
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector("#app:not(.hidden) #view .page-head", timeout=20000)
            page.wait_for_function("() => { const b = document.querySelector('#offline-bar'); return b && !b.classList.contains('hidden'); }", timeout=8000)
            check(True, "page still opens offline and shows the cached data")
            st_off = get_state(page)
            check(len(st_off.get("cities") or []) == 6 and st_off["settings"]["widgetTheme"] == "dusk",
                  "cached state keeps the last synced content")
            page.wait_for_timeout(500)
            page.screenshot(path=str(SHOTS / "v170_offline.png"))
            ctx.set_offline(False)
            page.wait_for_function("() => { const b = document.querySelector('#offline-bar'); return b && b.classList.contains('hidden'); }", timeout=8000)
            check(True, "offline bar hides again when the network returns")

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI12 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
