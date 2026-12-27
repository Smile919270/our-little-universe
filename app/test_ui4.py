# -*- coding: utf-8 -*-
"""UI test part 4 (v1.0.5): 今天 overview, 每日一问 flow, wish -> memory, timeline moments,
footprint panel, reminder popup & settings toggle."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata4"
PORT = 8772
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOTS = Path(__file__).resolve().parent.parent / "preview" / "shots"


def check(cond, msg):
    if not cond:
        raise AssertionError("FAIL: " + msg)
    print("  ok -", msg)


def get_state(page):
    return page.evaluate("fetch('/api/state').then(r=>r.json()).then(d=>d.state)")


def unlock(page):
    page.wait_for_selector("#lock:not(.hidden) .keypad")
    for k in ["0", "4", "2", "7"]:
        page.click(f'[data-key="{k}"]')
    page.wait_for_selector("#app:not(.hidden)")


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

            # 1) default landing view = 今天 overview
            check(page.locator('button.nav[data-view="today"].active').count() == 1, "今天 nav item is active on launch")
            check(page.locator(".today-days .big b").first.inner_text().strip() != "", "together days shown on overview")
            check(page.locator(".today-next .name").inner_text().strip() != "", "next anniversary card rendered")
            check(page.locator(".today-mile .name").inner_text().strip() != "", "next milestone card rendered")
            check(page.locator("#daily-card .daily-q").inner_text().strip() != "", "daily question card rendered")
            check(page.locator("#memory-card").count() == 1, "那年今日 / 随机回忆 card rendered")
            check(page.locator(".recent-card b").inner_text().strip() != "", "recent memory card rendered")
            page.screenshot(path=str(SHOTS / "v105_01_today.png"))

            # 2) random memory can be shuffled
            if page.locator('[data-action="memory-next"]').count():
                t0 = page.locator("#memory-card .mem-body h3").inner_text()
                page.click('[data-action="memory-next"]')
                page.wait_for_timeout(200)
                t1 = page.locator("#memory-card .mem-body h3").inner_text()
                check(t0 != t1, "random memory shuffle shows another memory")

            # 3) daily Q&A flow: first answer -> locked, second answer -> revealed, save to memories
            check(page.locator("#daily-card .daily-who .chip.active").inner_text().strip() == "小雨", "daily card defaults to recipient")
            page.fill('#daily-card textarea[name="text"]', "第一次见面你穿了白色外套")
            page.click('#daily-card button[type="submit"]')
            page.wait_for_selector("#daily-card .ans-locked")
            check("阿林 还没回答" in page.locator("#daily-card .ans-locked").inner_text(), "other answer stays locked until they answer")
            check("第一次见面你穿了白色外套" in page.locator("#daily-card .ans-bubble").inner_text(), "my own answer is visible")
            page.click('#daily-card [data-action="daily-author"][data-author="阿林"]')
            page.wait_for_selector('#daily-card textarea[name="text"]')
            check("提交你的答案就能揭晓" in page.locator("#daily-card .daily-submit").inner_text(), "second person is hinted to reveal")
            page.fill('#daily-card textarea[name="text"]', "我记得是米色的毛衣")
            page.click('#daily-card button[type="submit"]')
            page.wait_for_function("() => document.querySelectorAll('#daily-card .ans-bubble').length === 2")
            body = page.locator("#daily-card").inner_text()
            check("第一次见面你穿了白色外套" in body and "我记得是米色的毛衣" in body, "both answers revealed after both submit")
            page.screenshot(path=str(SHOTS / "v105_02_daily_answered.png"))
            page.click('[data-action="daily-save"]')
            page.wait_for_selector("#daily-card .chip.static.active")
            st = get_state(page)
            dm = [m for m in st["moments"] if m["source"] == "daily"]
            check(len(dm) == 1 and dm[0]["title"].startswith("每日一问") and "米色的毛衣" in dm[0]["text"], "daily Q&A saved as a moment")
            check(page.locator('[data-action="daily-save"]').count() == 0, "save button turns into 已存入回忆")

            # 4) timeline shows the new moment card; clicking opens its detail modal
            page.click('button.nav[data-view="timeline"]')
            page.wait_for_selector(".tl-item")
            check(page.locator(".moment-item").count() >= 3, "timeline lists seeded moments + saved daily Q&A")
            check("每日一问" in page.locator(".moment-item").first.inner_text(), "newest moment sits on top of the timeline")
            page.screenshot(path=str(SHOTS / "v105_03_timeline_moments.png"))
            page.locator(".moment-item .moment-card").first.click()
            page.wait_for_selector(".moment-text")
            mtxt = page.locator(".modal").inner_text()
            check("每日一问" in mtxt and "米色的毛衣" in mtxt, "moment modal shows title & full text")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 5) completing a todo wish opens the memory modal, links city + photo and creates a moment
            page.click('button.nav[data-view="wishes"]')
            page.wait_for_selector(".todo-item")
            first_todo = page.locator(".todo-item").first
            wish_title = first_todo.locator("span").inner_text().strip()
            first_todo.locator(".hb").click()
            page.wait_for_selector("#wish-done-form")
            page.wait_for_timeout(350)
            check(wish_title in page.locator("#wish-done-form .wish-done-title").inner_text(), "wish done modal names the wish")
            page.screenshot(path=str(SHOTS / "v105_04_wish_done_modal.png"))
            page.fill('#wish-done-form textarea[name="note"]', "今天终于一起做到了")
            page.select_option("#wish-done-city", label="杭州")
            page.wait_for_function("() => document.querySelectorAll('#wish-photo-row .wish-photo').length === 3")
            page.locator("#wish-photo-row .wish-photo").first.click()
            check(page.locator("#wish-photo-row .wish-photo.active").count() == 1, "photo can be picked for the wish memory")
            page.click('#wish-done-form button[type="submit"]')
            page.wait_for_selector("#wish-done-form", state="detached")
            page.wait_for_timeout(350)
            check("done" in (page.locator(f'.todo-item:has-text("{wish_title}")').get_attribute("class") or ""), "wish is marked done")
            st = get_state(page)
            wms = [m for m in st["moments"] if m["source"] == "wish"]
            check(len(wms) == 1 and wms[0]["title"] == f"心愿达成 · {wish_title}", "wish completion creates a moment")
            check(wms[0]["city_name"] == "杭州" and wms[0]["photo_thumb"] and wms[0]["text"] == "今天终于一起做到了",
                  "wish moment links the chosen city, photo and note")
            check(st["stats"]["wishesDone"] == 1, "stats count the completed wish")

            # 6) today overview reflects the new wish memory as the latest memory
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".recent-card")
            recent = page.locator(".recent-card").inner_text()
            check(f"心愿达成 · {wish_title}" in recent and "今天终于一起做到了" in recent, "latest memory card shows the wish memory")

            # 7) footprint panel on the map
            page.click('button.nav[data-view="map"]')
            page.wait_for_selector(".marker")
            page.click('.map-legend [data-action="toggle-footprint"]')
            page.wait_for_selector("#footprint-panel")
            page.wait_for_timeout(350)
            fp = page.locator("#footprint-panel").inner_text()
            check(page.locator("#footprint-panel .fp-grid > div").count() == 8, "footprint panel shows 8 stats")
            check("个国家" in fp and "国内 / 国外" in fp and "完成心愿" in fp and "回忆碎片" in fp, "footprint panel covers countries / home-abroad / wishes / moments")
            check("1 / 7" in fp, "footprint panel shows wish completion 1 / 7")
            page.screenshot(path=str(SHOTS / "v105_05_footprint.png"))
            page.click('#footprint-panel [data-action="toggle-footprint"]')
            page.wait_for_timeout(200)
            check(page.locator("#footprint-panel").count() == 0, "footprint panel closes again")

            # 8) settings reminder switch
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector("#reminders-toggle", state="attached")
            check(page.locator("#reminders-toggle").is_checked(), "reminders switch is on by default")
            page.locator("label.switch:has(#reminders-toggle)").click()
            page.wait_for_timeout(500)
            check(get_state(page)["settings"]["remindersEnabled"] is False, "turning reminders off is saved")
            page.locator("label.switch:has(#reminders-toggle)").click()
            page.wait_for_timeout(500)
            check(get_state(page)["settings"]["remindersEnabled"] is True, "turning reminders back on is saved")

            # 9) reminder popup: anniversary today -> shows once, then stays dismissed for today
            page.evaluate("""async () => {
              const d = new Date();
              const s = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
              await fetch('/api/anniversary/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: '测试纪念日', date: s, yearly: true }) });
            }""")
            page.evaluate("() => localStorage.clear()")
            page.reload(wait_until="networkidle")
            unlock(page)
            page.wait_for_selector(".remind-list", timeout=6000)
            page.wait_for_timeout(350)
            rtxt = page.locator(".modal").inner_text()
            check("温馨提醒" in rtxt and "测试纪念日" in rtxt and "就是今天" in rtxt, "reminder popup lists the anniversary today")
            page.screenshot(path=str(SHOTS / "v105_06_reminder.png"))
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(300)
            page.reload(wait_until="networkidle")
            unlock(page)
            page.wait_for_timeout(1100)
            check(page.locator(".remind-list").count() == 0, "reminder is not shown twice on the same day")

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI4 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
