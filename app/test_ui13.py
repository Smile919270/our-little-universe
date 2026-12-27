# -*- coding: utf-8 -*-
"""UI test part 13 (v1.8): annual report page + long image, memory book layouts with custom
cover title / dedication, floating widget shapes, and the offline write outbox (daily answer,
note, photo) that replays automatically when the network returns."""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata13"
PORT = 8782
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOTS = Path(__file__).resolve().parent.parent / "preview" / "shots"
SAMPLE = APP / "devdata" / "photos" / "demo_hangzhou_sunset.jpg"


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
                if "ERR_INTERNET_DISCONNECTED" in txt or "Failed to load resource" in txt or "ERR_FAILED" in txt:
                    return  # expected while the offline phase runs
                errors.append("console.error: " + txt)

            page.on("console", on_console)
            page.goto(BASE + "/", wait_until="networkidle")
            unlock(page)
            page.wait_for_selector(".today-hero")
            page.wait_for_timeout(400)

            # 1) annual report page: new metrics + monthly chart + 1080x1920 long image
            page.click('.today-links [data-action="open-wrapped"]')
            page.wait_for_selector(".wrapped-hero")
            page.wait_for_selector(".wrapped-highlights .wh-item")
            check(page.locator(".wrapped-grid .wrapped-stat").count() == 8, "annual report keeps eight stat cards")
            check(page.locator(".wrapped-highlights .wh-item").count() == 3, "annual report highlights three new metrics")
            hl_text = page.locator(".wrapped-highlights").inner_text()
            check("今年写下的字" in hl_text and "最长连续每日一问" in hl_text and "有记录的天数" in hl_text,
                  "highlights show words written, longest streak and record days")
            check(page.locator(".wrapped-months .wm-col").count() == 12, "monthly footprint has twelve columns")
            page.click('.wrapped-years [data-year="2025"]')
            page.wait_for_function("() => document.querySelector('.page-head h1') && document.querySelector('.page-head h1').innerText.includes('2025')")
            page.wait_for_selector(".wrapped-months .wm-col.best")
            check(page.locator(".wrapped-months .wm-col.best").count() == 1, "the busiest month is highlighted")
            check(page.locator(".wrapped-grid .wrapped-stat b").first.inner_text().strip() == "5",
                  "2025 report still counts five cities")
            page.wait_for_timeout(350)
            page.screenshot(path=str(SHOTS / "v180_wrapped.png"))
            page.click('[data-action="wrapped-report"]')
            page.wait_for_selector("#poster-img")
            page.wait_for_function("() => { const im = document.querySelector('#poster-img'); return im && im.complete && im.naturalWidth > 0; }", timeout=20000)
            check(page.locator(".poster-tabs .chip.active").inner_text().strip() == "年度报告",
                  "report button opens the poster modal on the annual report tab")
            dl = page.locator("#poster-download").get_attribute("href") or ""
            check("/media/posters/poster.png" in dl, "annual report image offers a download link")
            report_file = DATA / "posters" / "poster.png"
            with Image.open(report_file) as im:
                check(im.size == (1080, 1920), "annual report image is a 1080 x 1920 PNG")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v180_report_modal.png"))
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 2) memory book layouts + custom cover title / dedication
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector('[data-action="open-book"]')
            page.click('[data-action="open-book"]')
            page.wait_for_selector("#book-layouts .chip")
            check(page.locator("#book-layouts .chip").count() == 3, "book modal offers three layouts")
            page.click('#book-years .chip[data-year="2025"]')
            page.click('#book-layouts .chip[data-layout="magazine"]')
            check("active" in (page.locator('#book-layouts .chip[data-layout="magazine"]').get_attribute("class") or ""),
                  "magazine layout can be selected")
            page.fill("#book-title", "我们的第一千零一个夜晚")
            page.fill("#book-dedication", "愿每一次出发，都有你在身边。")
            page.click('[data-action="book-export"]')
            page.wait_for_selector("#book-result .book-done", timeout=30000)
            res_text = page.locator("#book-result").inner_text()
            check("HTML 回忆书已生成" in res_text and "横向杂志" in res_text and "封面：我们的第一千零一个夜晚" in res_text,
                  "book export result mentions the layout and the custom cover title")
            htmls = sorted((DATA / "books").glob("恋爱日志回忆书_2025年_*.html"), key=lambda x: x.stat().st_mtime)
            mhtml = htmls[-1].read_text(encoding="utf-8")
            check("layout-magazine" in mhtml and "A4 landscape" in mhtml and 'class="mag-body"' in mhtml
                  and "我们的第一千零一个夜晚" in mhtml and "愿每一次出发，都有你在身边。" in mhtml,
                  "magazine book file contains the landscape layout, custom title and dedication")
            page.click('#book-layouts .chip[data-layout="columns"]')
            page.click('[data-action="book-export"]')
            page.wait_for_function("() => { const el = document.querySelector('#book-result'); return el && el.innerText.includes('双栏图文'); }", timeout=30000)
            htmls = sorted((DATA / "books").glob("恋爱日志回忆书_2025年_*.html"), key=lambda x: x.stat().st_mtime)
            chtml = htmls[-1].read_text(encoding="utf-8")
            check("layout-columns" in chtml and 'class="col-body"' in chtml and "layout-magazine" not in chtml
                  and "我们的第一千零一个夜晚" in chtml, "two-column book keeps the custom cover text")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v180_book_modal.png"))
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 3) floating widget shapes in settings
            page.wait_for_selector("#widget-card")
            page.locator("#widget-card").scroll_into_view_if_needed()
            page.wait_for_timeout(200)
            check(page.locator("#widget-shapes .chip").count() == 3, "widget card offers three shapes")
            page.click('#widget-shapes .chip[data-shape="vertical"]')
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetShape === 'vertical')")
            check(True, "widget shape can be switched to the vertical card")
            page.click('#widget-shapes .chip[data-shape="mini"]')
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetShape === 'mini')")
            check("active" in (page.locator('#widget-shapes .chip[data-shape="mini"]').get_attribute("class") or ""),
                  "mini round widget shape can be selected")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v180_widget_settings.png"))
            page.click('#widget-shapes .chip[data-shape="card"]')
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.widgetShape === 'card')")

            # 4) offline write outbox: daily answer + note + photo, then auto replay on reconnect
            page.wait_for_function("""async () => {
              if (!('serviceWorker' in navigator)) return false;
              const reg = await navigator.serviceWorker.ready;
              return !!(reg && reg.active && reg.active.state === 'activated');
            }""", timeout=20000)
            page.wait_for_timeout(800)
            if not page.evaluate("() => !!navigator.serviceWorker.controller"):
                page.reload(wait_until="networkidle")
                unlock(page)
                page.wait_for_selector(".today-hero", timeout=15000)
                page.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=15000)
            check(page.evaluate("() => !!navigator.serviceWorker.controller"), "service worker controls the page")
            page.evaluate("fetch('/api/state').then(r => r.json())")
            page.wait_for_timeout(600)

            ctx.set_offline(True)
            page.wait_for_function("() => { const b = document.querySelector('#offline-bar'); return b && !b.classList.contains('hidden'); }", timeout=8000)
            bar_text = page.locator("#offline-bar").inner_text()
            check("离线模式" in bar_text and "可以继续写" in bar_text, "offline bar explains that writing can continue offline")
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector("#app:not(.hidden)", timeout=20000)
            page.wait_for_function("() => { const b = document.querySelector('#offline-bar'); return b && !b.classList.contains('hidden'); }", timeout=8000)
            check(True, "app opens offline with the cached data")
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero", timeout=10000)

            # 4a) daily answer offline
            page.fill('#daily-card textarea[name="text"]', "离线写下的每日一问答案")
            page.click('#daily-card button[type="submit"]')
            page.wait_for_selector("#daily-card .pending-tag", timeout=8000)
            check("离线写下的每日一问答案" in page.locator("#daily-card").inner_text()
                  and "待上传" in page.locator("#daily-card").inner_text(),
                  "offline daily answer appears immediately with a pending tag")
            page.wait_for_function("() => (document.querySelector('#offline-bar').innerText || '').includes('已离线保存 1 条')", timeout=8000)
            check(True, "offline bar counts the queued daily answer")

            # 4b) note offline
            page.click('button.nav[data-view="notes"]')
            page.wait_for_selector("#note-form")
            page.fill('#note-form textarea[name="text"]', "离线写下的情话")
            page.click('#note-form button[type="submit"]')
            page.wait_for_selector(".note-card.pending", timeout=8000)
            note_card = page.locator(".note-card.pending").inner_text()
            check("离线写下的情话" in note_card and "待上传" in note_card, "offline note appears on the wall with a pending tag")
            page.wait_for_function("() => (document.querySelector('#offline-bar').innerText || '').includes('已离线保存 2 条')", timeout=8000)
            check(True, "offline bar counts the queued note")

            # 4c) outbox modal while offline
            page.click('#offline-bar [data-action="open-outbox"]')
            page.wait_for_selector("#outbox-list .outbox-item")
            check(page.locator("#outbox-list .outbox-item").count() == 2, "outbox modal lists the two pending items")
            ob_text = page.locator("#outbox-list").inner_text()
            check("每日一问" in ob_text and "情话" in ob_text and "离线写下的情话" in ob_text,
                  "outbox modal describes each pending item")
            page.wait_for_timeout(250)
            page.screenshot(path=str(SHOTS / "v180_outbox_modal.png"))
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(200)

            # 4d) photo offline (existing city)
            page.click('button.nav[data-view="map"]')
            page.wait_for_selector('.marker:has(.mlabel:text-is("杭州"))', timeout=20000)
            page.locator('.marker:has(.mlabel:text-is("杭州"))').click()
            page.wait_for_selector("#city-panel .pgrid .add", timeout=10000)
            with page.expect_file_chooser() as fc:
                page.locator("#city-panel .pgrid .add").click()
            fc.value.set_files(str(SAMPLE))
            page.wait_for_function("() => (document.querySelector('#offline-bar').innerText || '').includes('已离线保存 3 条')", timeout=10000)
            check(True, "offline photo is queued and counted")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v180_offline_pending.png"))

            # 4e) reconnect -> automatic replay, merge and refresh
            ctx.set_offline(False)
            page.wait_for_function("() => { const b = document.querySelector('#offline-bar'); return b && b.classList.contains('hidden'); }", timeout=25000)
            check(True, "offline bar hides after the queue is uploaded")
            page.wait_for_function("""() => fetch('/api/state').then(r => r.json()).then(d => {
              const s = d.state;
              const hz = s.cities.find(c => c.name === '杭州');
              return s.notes.some(n => n.text === '离线写下的情话')
                && s.daily.answers.some(a => a.text === '离线写下的每日一问答案')
                && hz && hz.photos.length === 4;
            })""", timeout=15000)
            check(True, "queued daily answer, note and photo all reached the server exactly once")
            st = get_state(page)
            hz = [c for c in st["cities"] if c["name"] == "杭州"][0]
            check(len([n for n in st["notes"] if n["text"] == "离线写下的情话"]) == 1 and len(hz["photos"]) == 4,
                  "no duplicates after replay")
            # pending tags are gone from the UI
            page.click('button.nav[data-view="notes"]')
            page.wait_for_selector(".notes-wall .note-card")
            check(page.locator(".note-card.pending").count() == 0
                  and "离线写下的情话" in page.locator(".notes-wall").inner_text(),
                  "note wall shows the uploaded note without a pending tag")
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector("#daily-card")
            check(page.locator("#daily-card .pending-tag").count() == 0
                  and "离线写下的每日一问答案" in page.locator("#daily-card").inner_text(),
                  "daily card shows the uploaded answer without a pending tag")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v180_after_flush.png"))
            left = page.evaluate("""async () => {
              const names = await caches.keys();
              const key = names.find((k) => k.startsWith('olu-state-'));
              return key || '';
            }""")
            check(left.startswith("olu-state-v1.9.0"), "service worker uses the v1.9.0 state cache")

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI13 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
