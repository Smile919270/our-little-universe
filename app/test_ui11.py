# -*- coding: utf-8 -*-
"""UI test part 11 (v1.6): sync conflicts modal, sync diagnostics, cloud backup box and
restore list, lunar anniversary modal, daily Q&A archive modal, LAN QR code + manifest."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent
DATA = APP / "testuidata11"
PORT = 8780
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


def seed_city_conflict():
    con = sqlite3.connect(str(DATA / "our.db"))
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT uid,name,province,lng,lat,date,story,rating FROM cities WHERE name='成都'").fetchone()
    local_snap = {"name": row["name"], "province": row["province"], "lng": row["lng"], "lat": row["lat"],
                  "date": row["date"], "story": "本机写的故事", "rating": row["rating"], "tags": ["火锅"]}
    remote_snap = dict(local_snap, story="对方写的故事")
    now_ms = int(time.time() * 1000)
    con.execute("UPDATE cities SET story=? WHERE uid=?", ("本机写的故事", row["uid"]))
    con.execute("INSERT OR REPLACE INTO sync_conflicts(tbl,uid,title,local_json,remote_json,local_ts,remote_ts,created_at) "
                "VALUES('cities',?,?,?,?,?,?,?)",
                (row["uid"], "成都", json.dumps(local_snap, ensure_ascii=False),
                 json.dumps(remote_snap, ensure_ascii=False), now_ms - 2000, now_ms, "2026-12-21 20:00:00"))
    con.commit()
    con.close()


def main():
    if DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir(parents=True, exist_ok=True)
    shared = DATA / "_ui_shared"
    shared.mkdir(parents=True, exist_ok=True)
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
            page.wait_for_timeout(400)

            # manifest link for add-to-home-screen
            check(page.locator('link[rel="manifest"]').count() == 1, "page links the web manifest")

            # 1) settings: sync folder + cloud backup + webdav insecure option
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector("#sync-toggle", state="attached")
            check(page.locator('[data-action="open-conflicts"]').count() == 1
                  and page.locator('[data-action="open-sync-diag"]').count() == 1,
                  "sync card has conflict and diagnostics buttons")
            check(page.locator("#cloud-backup-toggle").count() == 1
                  and page.locator('[data-action="cloud-backup-now"]').count() == 1,
                  "sync card has the cloud backup box")
            page.click('[data-action="set-sync-mode"][data-mode="webdav"]')
            page.wait_for_selector("#webdav-insecure", state="attached")
            check(True, "WebDAV mode offers the self-signed certificate switch")
            page.click('[data-action="set-sync-mode"][data-mode="folder"]')
            page.wait_for_selector("#sync-dir")
            page.fill("#sync-dir", str(shared))
            page.locator("#sync-dir").press("Tab")
            page.wait_for_function("(d) => fetch('/api/state').then(r=>r.json()).then(s=>s.state.sync.dir === d)", arg=str(shared))
            page.locator("label.switch:has(#cloud-backup-toggle)").click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.settings.cloudBackupEnabled === true)")
            page.wait_for_timeout(300)
            check(get_state(page)["settings"]["cloudBackupEnabled"] is True, "cloud backup switch can be enabled")
            page.click('[data-action="cloud-backup-now"]')
            page.wait_for_function("() => document.querySelector('#toast-root').innerText.includes('云端备份完成')", timeout=30000)
            backups = list((shared / "backups").glob("恋爱日志自动备份_*.zip"))
            check(len(backups) == 1, "manual cloud backup writes a zip into the sync folder")
            page.wait_for_timeout(300)
            page.locator("#cloud-box").scroll_into_view_if_needed()
            page.wait_for_timeout(2000)
            page.screenshot(path=str(SHOTS / "v160_cloud_backup.png"))
            page.click('[data-action="open-cloud-restore"]')
            page.wait_for_selector("#cloud-restore-list .trash-item", timeout=15000)
            check("恋爱日志自动备份" in page.locator("#cloud-restore-list").inner_text()
                  and page.locator('#cloud-restore-list [data-action="cloud-restore"]').count() == 1,
                  "cloud restore modal lists the backup with a restore button")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 2) sync conflicts: seeded conflict -> compare -> merge text -> resolved
            seed_city_conflict()
            page.click('[data-action="open-conflicts"]')
            page.wait_for_selector("#conflict-list .conflict-card", timeout=15000)
            card_text = page.locator("#conflict-list .conflict-card").first.inner_text()
            check("成都" in card_text and "本机写的故事" in card_text and "对方写的故事" in card_text,
                  "conflict modal shows both versions side by side")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v160_conflicts.png"))
            page.locator('#conflict-list [data-action="conflict-merge"]').first.click()
            page.wait_for_selector("#conflict-list .conflict-merge:not(.hidden) textarea")
            ta = page.locator("#conflict-list .conflict-merge textarea").first
            ta.fill("本机写的故事 + 对方写的故事")
            page.locator('#conflict-list [data-action="conflict-merge-save"]').first.click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.conflictCount === 0)", timeout=15000)
            page.wait_for_function("() => document.querySelector('#conflict-list').innerText.includes('没有需要处理的冲突')", timeout=15000)
            st = get_state(page)
            chengdu = next(c for c in st["cities"] if c["name"] == "成都")
            check(chengdu["story"] == "本机写的故事 + 对方写的故事", "merged conflict text is saved to the city")
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 3) sync diagnostics modal
            page.click('[data-action="open-sync-diag"]')
            page.wait_for_selector("#diag-body .diag-grid", timeout=15000)
            diag_text = page.locator("#diag-body").inner_text()
            check("同步文件夹" in diag_text and "远端文件" in diag_text and "最近同步日志" in diag_text,
                  "diagnostics modal shows mode, remote files and logs")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v160_sync_diag.png"))
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 4) lunar anniversary via the modal
            page.click('button.nav[data-view="anniv"]')
            page.wait_for_selector('[data-action="add-anniv"]')
            page.click('[data-action="add-anniv"]')
            page.wait_for_selector("#anniv-lunar", state="attached")
            page.fill('#anniv-form [name="title"]', "中秋")
            page.locator("label.switch:has(#anniv-lunar)").click()
            page.wait_for_selector("#lunar-fields:not(.hidden)")
            check(page.locator("#anniv-solar-field").get_attribute("class").find("hidden") >= 0,
                  "lunar mode hides the solar date field")
            page.select_option('#anniv-form [name="lunarMonth"]', "8")
            page.select_option('#anniv-form [name="lunarDay"]', "15")
            page.click('#anniv-form button[type="submit"]')
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.anniversaries.some(a=>a.title==='中秋' && a.lunar===1))", timeout=15000)
            page.wait_for_selector(".anniv-card:has-text('中秋')")
            card = page.locator(".anniv-card:has-text('中秋')").first.inner_text()
            check("农历八月十五" in card, "lunar anniversary card shows the lunar date")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v160_lunar_anniv.png"))

            # 5) daily Q&A archive modal
            page.evaluate("""async () => {
              await fetch('/api/daily/answer', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({author:'小雨', text:'档案馆里的第一句回答'})});
              await fetch('/api/daily/answer', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({author:'阿林', text:'档案馆里的第二句回答'})});
            }""")
            page.click('button.nav[data-view="today"]')
            page.wait_for_selector(".today-hero")
            page.click('[data-action="open-daily-history"]')
            page.wait_for_selector("#daily-hist-list .dh-card", timeout=15000)
            hist_text = page.locator("#daily-hist-list").inner_text()
            check("档案馆里的第一句回答" in hist_text and "档案馆里的第二句回答" in hist_text,
                  "daily archive modal lists both answers for the day")
            check(page.locator("#daily-hist-years .chip").count() >= 2, "daily archive offers year filters")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v160_daily_history.png"))
            page.click('.modal [data-action="modal-close"]')
            page.wait_for_timeout(250)

            # 6) LAN QR code
            page.click('button.nav[data-view="settings"]')
            page.wait_for_selector("#lan-toggle", state="attached")
            page.locator("label.switch:has(#lan-toggle)").click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.lan && d.state.lan.enabled)", timeout=15000)
            page.wait_for_selector("img.lan-qr")
            page.wait_for_function("() => { const i = document.querySelector('img.lan-qr'); return i && i.complete && i.naturalWidth > 50; }", timeout=15000)
            check(page.locator("img.lan-qr").evaluate("i => i.naturalWidth") > 50, "LAN card shows a QR code image")
            page.locator("img.lan-qr").scroll_into_view_if_needed()
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v160_lan_qr.png"))
            page.locator("label.switch:has(#lan-toggle)").click()
            page.wait_for_function("() => fetch('/api/state').then(r=>r.json()).then(d=>d.state.lan && !d.state.lan.enabled)", timeout=15000)

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI11 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
