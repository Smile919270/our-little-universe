# -*- coding: utf-8 -*-
"""UI test part 14 (v1.9): two-person interaction page (asks + blind box), wish claiming on the
wishes page and whisper replies on the notes page."""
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
DATA = APP / "testuidata14"
PORT = 8783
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
            page.on("console", lambda m: errors.append("console.error: " + m.text) if m.type == "error" else None)
            page.goto(BASE + "/", wait_until="networkidle")
            unlock(page)
            page.wait_for_selector(".today-hero")
            page.wait_for_timeout(400)

            # 0) entry points: rail nav + today shortcut
            check(page.locator('button.nav[data-view="duet"]').count() == 1, "rail has the interaction nav item")
            check(page.locator('.today-links [data-view="duet"]').count() == 1, "today page links to the interaction page")
            page.click('button.nav[data-view="duet"]')
            page.wait_for_selector(".duet-grid .duet-card")
            check(page.locator(".duet-card").count() == 2, "interaction page has the blind box and ask sections")
            check("问答盲盒" in page.locator(".duet-grid").inner_text() and "互相出题" in page.locator(".duet-grid").inner_text(),
                  "interaction sections are titled blind box and asks")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v190_duet_empty.png"))

            # 1) 互相出题: ask -> partner answers -> edit answer -> second pending ask
            page.fill('.ask-form textarea[name="text"]', "如果只能带我再去一个地方，你会选哪里？")
            page.click('.ask-form button[type="submit"]')
            page.wait_for_selector(".ask-card.open")
            card_text = page.locator(".ask-card.open").first.inner_text()
            check("如果只能带我再去一个地方" in card_text and "等 阿林 来回答" in card_text,
                  "new ask appears with a waiting note for the partner")
            check("1 题等回答" in page.locator(".duet-card").nth(1).inner_text(), "pending ask counter is shown")
            page.click('.ask-card.open [data-action="answer-ask"]')
            page.wait_for_selector('.modal form[data-form="ask-answer-form"]')
            check("回答 小雨 的问题" in page.locator(".modal").inner_text(), "answer modal names the asker")
            page.fill('.modal form[data-form="ask-answer-form"] textarea[name="text"]', "想再去一次西湖，看一次日落")
            page.click('.modal form[data-form="ask-answer-form"] button[type="submit"]')
            page.wait_for_selector(".ask-card.answered")
            answered = page.locator(".ask-card.answered").first.inner_text()
            check("阿林 答" in answered and "想再去一次西湖，看一次日落" in answered and "改答案" in answered,
                  "answered ask shows the partner's answer and an edit button")
            page.click('.ask-card.answered [data-action="answer-ask"]')
            page.wait_for_selector('.modal form[data-form="ask-answer-form"]')
            pref = page.input_value('.modal form[data-form="ask-answer-form"] textarea[name="text"]')
            check(pref == "想再去一次西湖，看一次日落", "edit answer modal is prefilled with the previous answer")
            page.fill('.modal form[data-form="ask-answer-form"] textarea[name="text"]', "想再去一次西湖，看一次日落，然后吃顿好的")
            page.click('.modal form[data-form="ask-answer-form"] button[type="submit"]')
            page.wait_for_function("() => document.querySelector('.ask-card.answered') && document.querySelector('.ask-card.answered').innerText.includes('然后吃顿好的')")
            check(True, "answer can be edited")
            page.select_option('.ask-form select[name="asker"]', label="阿林")
            page.fill('.ask-form textarea[name="text"]', "你觉得我们最默契的一次是什么时候？")
            page.click('.ask-form button[type="submit"]')
            page.wait_for_function("() => document.querySelectorAll('.ask-card.open').length === 1 && document.querySelector('.ask-card.open').innerText.includes('你觉得我们最默契的一次')")
            check("等 小雨 来回答" in page.locator(".ask-card.open").first.inner_text(),
                  "a second ask from the other person waits for the first person")
            st = get_state(page)
            check(len(st["asks"]) == 2 and sum(1 for a in st["asks"] if a["answer"]) == 1, "two asks stored, one answered")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v190_duet_ask.png"))

            # 2) 问答盲盒: draw -> answer as 小雨 -> locked -> switch to 阿林 -> both revealed
            page.click('[data-action="box-draw"]')
            page.wait_for_selector(".box-round.latest")
            q_text = page.locator(".box-round.latest .box-q").inner_text().strip()
            check(len(q_text) > 5 and page.locator(".box-round.latest .daily-who .chip").count() == 2,
                  "drawing a blind box shows a question and both identity chips")
            check("最新一题" in page.locator(".box-round.latest .box-head").inner_text(), "the freshly drawn round is marked as latest")
            page.fill('.box-round.latest textarea[name="text"]', "盲盒里小雨写下的答案")
            page.click('.box-round.latest button[type="submit"]')
            page.wait_for_selector(".box-round.latest .ans-locked")
            locked = page.locator(".box-round.latest").inner_text()
            check("盲盒里小雨写下的答案" in locked and "阿林 还没回答" in locked and "换 阿林 来回答" in locked,
                  "after one answer the partner's answer stays locked and a switch button appears")
            page.click('.box-round.latest [data-action="box-me"]')
            page.wait_for_selector('.box-round.latest .daily-who .chip.active:has-text("阿林")')
            check("TA 已经答完啦，就等你" in page.locator(".box-round.latest").inner_text(),
                  "the second person sees a teaser instead of the hidden answer")
            check("盲盒里小雨写下的答案" not in page.locator(".box-round.latest").inner_text(),
                  "the first answer is not revealed before the second person answers")
            page.fill('.box-round.latest textarea[name="text"]', "阿林在盲盒里写下的答案")
            page.click('.box-round.latest button[type="submit"]')
            page.wait_for_selector(".box-round.latest.done")
            done_text = page.locator(".box-round.latest").inner_text()
            check("盲盒里小雨写下的答案" in done_text and "阿林在盲盒里写下的答案" in done_text
                  and "两个人都答完啦" in done_text, "both answers are revealed once both people answered")
            # second round, only one answer
            page.click('[data-action="box-draw"]')
            page.wait_for_function("() => document.querySelectorAll('.box-round').length === 2")
            check("再抽一题" in page.locator('[data-action="box-draw"]').inner_text(), "the draw button switches to draw-again")
            page.click('.box-round.latest [data-action="box-me"][data-author="小雨"]')
            page.wait_for_selector('.box-round.latest .daily-who .chip.active:has-text("小雨")')
            page.fill('.box-round.latest textarea[name="text"]', "第二题小雨只答了一半")
            page.click('.box-round.latest button[type="submit"]')
            page.wait_for_selector(".box-round.latest .ans-locked", timeout=8000)
            check(page.locator(".box-round.latest .ans-locked").count() == 1
                  and page.locator(".box-round.done .ans-bubble").count() == 2,
                  "newest round stays locked while the finished round keeps both answers")
            page.wait_for_timeout(350)
            page.screenshot(path=str(SHOTS / "v190_duet_box.png"))

            # 3) 心愿认领 on the wishes page
            page.click('button.nav[data-view="wishes"]')
            page.wait_for_selector(".todo-item")
            todo_title = page.locator(".todo-item").first.locator("span").inner_text().strip()
            first_todo = page.locator(".todo-item").first
            check(first_todo.locator(".claim-chip").count() == 1, "each open todo wish offers a claim button")
            first_todo.locator(".claim-chip").click()
            page.wait_for_selector(".modal .pick-person")
            check(page.locator(".modal .pick-person").count() == 2 and "谁来认领这个愿望" in page.locator(".modal").inner_text(),
                  "claiming asks which partner takes the wish")
            page.wait_for_timeout(250)
            page.screenshot(path=str(SHOTS / "v190_claim_modal.png"))
            page.click('.modal .pick-person[data-who="阿林"]')
            page.wait_for_selector(".todo-item.claimed")
            claimed = page.locator(".todo-item.claimed").first.inner_text()
            check("阿林 已认领" in claimed, "claimed wish shows who took it")
            st = get_state(page)
            wt = [w for w in st["wishes"] if w["title"] == todo_title][0]
            check(wt["claimed_by"] == "阿林" and wt["claimed_at"], "wish claim is saved on the server")
            page.click('.wish-city-card [data-action="claim-wish"]')
            page.wait_for_selector(".modal .pick-person")
            page.click('.modal .pick-person[data-who="小雨"]')
            page.wait_for_selector(".wish-city-card.claimed")
            st = get_state(page)
            cw = [w for w in st["wishes"] if w["kind"] == "city" and not w["done"] and w["claimed_by"] == "小雨"]
            check(len(cw) == 1 and "小雨 认领" in page.locator(".wish-city-card.claimed").first.inner_text(),
                  "a city wish can be claimed too")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOTS / "v190_wishes.png"))
            # cancel the todo claim
            page.locator(".todo-item.claimed .claim-chip").first.click()
            page.wait_for_selector('[data-action="confirm-ok"]')
            page.click('[data-action="confirm-ok"]')
            page.wait_for_function("() => !document.querySelector('.todo-item.claimed')")
            st = get_state(page)
            wt = [w for w in st["wishes"] if w["title"] == todo_title][0]
            check(wt["claimed_by"] == "" and wt["claimed_at"] == "", "a claim can be cancelled again")

            # 4) 悄悄话回信 on the notes page
            page.click('button.nav[data-view="notes"]')
            page.wait_for_selector(".note-filter .chip")
            check(page.locator(".note-filter .chip").count() == 3, "note wall offers all / waiting / replied filters")
            n_cards = page.locator(".note-card").count()
            check(page.locator(".note-card .reply-btn").count() == n_cards, "every note has a reply button")
            first_note = page.locator(".note-card").first
            note_text = first_note.locator(".nt").inner_text().strip()
            first_note.locator(".reply-btn").click()
            page.wait_for_selector('.modal form[data-form="note-reply-form"]')
            modal_text = page.locator(".modal").inner_text()
            check("回一封悄悄话" in modal_text and note_text[:10] in modal_text, "reply modal quotes the note")
            check(page.locator(".modal .daily-who .chip.static").count() == 1, "reply identity is fixed to the other person")
            page.fill('.modal form[data-form="note-reply-form"] textarea[name="text"]', "收到啦，晚上回家慢慢聊")
            page.click('.modal form[data-form="note-reply-form"] button[type="submit"]')
            page.wait_for_selector(".note-card .note-reply")
            nr = page.locator(".note-card .note-reply").first.inner_text()
            check("收到啦，晚上回家慢慢聊" in nr and "的回信" in nr, "the reply shows under the note")
            st = get_state(page)
            rn = [n for n in st["notes"] if n["text"] == note_text][0]
            check(rn["reply"] == "收到啦，晚上回家慢慢聊" and rn["reply_by"] and rn["reply_by"] != rn["author"],
                  "reply is stored with the partner as author")
            # filters
            page.click('.note-filter [data-filter="replied"]')
            page.wait_for_function("() => document.querySelector('.note-filter .chip.active').innerText.includes('有回信')")
            check(page.locator(".note-card").count() == 1 and page.locator(".note-card .note-reply").count() == 1,
                  "replied filter only shows notes with a reply")
            page.click('.note-filter [data-filter="open"]')
            page.wait_for_function("() => document.querySelector('.note-filter .chip.active').innerText.includes('等回信')")
            check(page.locator(".note-card .note-reply").count() == 0, "waiting filter hides notes that already have a reply")
            page.click('.note-filter [data-filter="all"]')
            page.wait_for_function("() => document.querySelectorAll('.note-card').length >= 2")
            # edit the reply
            page.locator(".note-card:has(.note-reply) .reply-btn").first.click()
            page.wait_for_selector('.modal form[data-form="note-reply-form"]')
            pref2 = page.input_value('.modal form[data-form="note-reply-form"] textarea[name="text"]')
            check(pref2 == "收到啦，晚上回家慢慢聊", "reply modal is prefilled when editing")
            page.fill('.modal form[data-form="note-reply-form"] textarea[name="text"]', "收到啦，晚上回家慢慢聊，顺便带杯奶茶")
            page.click('.modal form[data-form="note-reply-form"] button[type="submit"]')
            page.wait_for_function("() => document.querySelector('.note-card .note-reply') && document.querySelector('.note-card .note-reply').innerText.includes('顺便带杯奶茶')")
            check(True, "reply can be edited by the replier")
            page.wait_for_timeout(350)
            page.screenshot(path=str(SHOTS / "v190_notes_reply.png"))

            # 5) interaction page shortcut back to the notes wall
            page.click('button.nav[data-view="duet"]')
            page.wait_for_selector(".duet-grid")
            hint_btn = page.locator('.page-head [data-view="notes"]')
            st = get_state(page)
            open_n = len([n for n in st["notes"] if not (n.get("reply") or "").strip()])
            check(f"去回悄悄话 ({open_n})" in hint_btn.inner_text(), "interaction page counts notes still waiting for a reply")
            hint_btn.click()
            page.wait_for_selector(".note-filter")
            check(page.locator('button.nav[data-view="notes"].active').count() == 1, "shortcut opens the notes page")

            check(not errors, "no JS errors: " + "; ".join(errors))
            browser.close()
        print("\nALL UI14 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
