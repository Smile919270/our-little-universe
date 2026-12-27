# -*- coding: utf-8 -*-
"""UI test part 6 (v1.1): daily streak/skip, plan calendar -> memory, global search,
wrapped annual review, poster templates and notification settings."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata6"
PORT = 8774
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

            # 1) daily question: theme + skip, then streak after both answer
            check("·" in page.locator("#daily-card .daily-title small").inner_text(), "daily question shows a theme label")
            q0 = page.locator("#daily-card .daily-q").inner_text()
            page.click('[data-action="daily-skip"]')
            page.wait_for_function("(q) => document.querySelector('#daily-card .daily-q')?.innerText !== q", arg=q0)
            q1 = page.locator("#daily-card .daily-q").inner_text()
            check(q0 != q1, "换一题 loads a different question")
            page.evaluate("""async () => {
              await fetch('/api/daily/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ author: '小雨', text: '白色外套' }) });
              await fetch('/api/daily/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ author: '阿林', text: '米色毛衣' }) });
            }""")
            page.reload(wait_until="networkidle")
            unlock(page)
            page.wait_for_selector(".today-hero")
            page.wait_for_timeout(650)
            check(page.locator("#daily-card .daily-week .dw.on").count() == 1, "weekly progress shows today as completed")
            check("连续 1 天" in page.locator("#daily-card .daily-badge").inner_text(), "streak badge shows 连续 1 天")

            # 2) plan: add from calendar cell, show on today, complete -> moment
            page.click('button.nav[data-view="plan"]')
            page.wait_for_selector(".cal-grid")
            page.click('[data-action="plan-add"][data-date="2026-12-28"]')
            page.wait_for_selector("#plan-form")
            page.fill('#plan-form [name="title"]', "一起跨年")
            page.fill('#plan-form [name="time"]', "20:00")
            page.fill('#plan-form [name="place"]', "家里")
            page.fill('#plan-form [name="note"]', "准备烟花和小蛋糕")
            page.click('#plan-form button[type="submit"]')
            page.wait_for_selector("#plan-form", state="detached")
            page.wait_for_timeout(350)
            check("一起跨年" in page.locator(".cal-grid").inner_text(), "plan chip appears on the calendar")
            check("一起跨年" in page.locator(".plan-side").inner_text(), "plan appears in the upcoming list")
            page.screenshot(path=str(SHOTS / "v110_plan.png"))
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-plan")
            check("一起跨年" in page.locator(".today-plan").inner_text(), "today overview shows the next plan")
            page.click('button.nav[data-view="plan"]')
            page.wait_for_selector(".plan-item")
            page.locator('.plan-item:has-text("一起跨年") [data-action="plan-done"]').click()
            page.wait_for_selector(".plan-item.done")
            st = get_state(page)
            pm = [m for m in st["moments"] if m["source"] == "plan"]
            check(len(pm) == 1 and pm[0]["title"] == "一起跨年" and "准备烟花" in pm[0]["text"], "completing a plan creates a linked moment")

            # 3) global search -> jump to city
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.click('[data-action="open-search"]')
            page.wait_for_selector("#global-search")
            page.fill("#global-search", "杭州")
            page.wait_for_selector(".search-item")
            check("杭州" in page.locator(".search-results").inner_text(), "search finds 杭州")
            page.locator(".search-item").first.click()
            page.wait_for_selector("#city-panel h2")
            check(page.locator("#city-panel h2").inner_text().strip() == "杭州", "search result jumps to the city card")

            # 4) wrapped annual review + year switch + poster templates
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.click('.today-links [data-action="open-wrapped"]')
            page.wait_for_selector(".wrapped-hero")
            check("2026" in page.locator(".page-head h1").inner_text(), "wrapped opens on the current year")
            check(page.locator(".wrapped-grid .wrapped-stat").count() == 8, "wrapped shows 8 stat cards")
            page.click('.wrapped-years [data-year="2025"]')
            page.wait_for_function("() => document.querySelector('.page-head h1')?.innerText.includes('2025')")
            page.wait_for_timeout(300)
            check(page.locator(".wrapped-grid .wrapped-stat b").first.inner_text().strip() == "5", "2025 wrapped counts 5 cities")
            page.screenshot(path=str(SHOTS / "v110_wrapped.png"))
            page.click('[data-action="wrapped-poster"]')
            page.wait_for_selector(".poster-tabs", timeout=15000)
            page.wait_for_timeout(400)
            check(page.locator(".poster-tabs .chip.active").inner_text().strip() == "年度回顾", "poster modal opens on the wrapped template")
            page.click('.poster-tabs [data-template="moments"]')
            page.wait_for_function("() => document.querySelector('.poster-tabs .chip.active')?.innerText.trim() === '回忆卡片'")
            page.wait_for_timeout(900)
            check(page.locator("#poster-img").get_attribute("src").startswith("/media/posters/"), "poster template can be switched")
            page.screenshot(path=str(SHOTS / "v110_poster_modal.png"))
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 5) notification settings (do not touch auto-start in tests)
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector("#notify-toggle", state="attached")
            check(page.locator("#notify-toggle").is_checked(), "system notifications are on by default")
            check(page.locator("#notify-time").input_value() == "20:00", "daily question reminder defaults to 20:00")
            page.locator("label.switch:has(#notify-toggle)").click()
            page.wait_for_timeout(450)
            check(get_state(page)["settings"]["notifyEnabled"] is False, "system notifications can be turned off")
            page.locator("label.switch:has(#notify-toggle)").click()
            page.wait_for_timeout(450)
            check(get_state(page)["settings"]["notifyEnabled"] is True, "system notifications can be turned back on")

            # 6) Ctrl+K opens global search
            page.keyboard.press("Control+k")
            page.wait_for_selector("#global-search")
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            check(page.locator("#global-search").count() == 0, "Ctrl+K opens search and Escape closes it")

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI6 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
