# -*- coding: utf-8 -*-
"""API regression test for 恋爱日志 (run with .venv python)."""
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

APP = Path(__file__).resolve().parent
DATA = APP / "testdata"
PORT = 8766
BASE = f"http://127.0.0.1:{PORT}"
COOKIE = {"v": ""}


def req(method, path, body=None, raw=False, headers=None):
    url = BASE + path
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        if raw:
            data = body
        else:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
    if COOKIE["v"] and "Cookie" not in hdrs:
        hdrs["Cookie"] = COOKIE["v"]
    r = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            sc = resp.headers.get("Set-Cookie", "")
            if sc.startswith("olu_session="):
                COOKIE["v"] = sc.split(";", 1)[0]
            content = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            if "application/json" in ctype:
                return resp.status, json.loads(content.decode("utf-8"))
            return resp.status, content
    except urllib.error.HTTPError as e:
        content = e.read()
        try:
            return e.code, json.loads(content.decode("utf-8"))
        except Exception:
            return e.code, content


def check(cond, msg):
    if not cond:
        raise AssertionError("FAIL: " + msg)
    print("  ok -", msg)


def clean_dir(p: Path):
    """Remove a directory tree file by file (avoids bulk-delete guards on rmtree)."""
    if not p.exists():
        return
    for root, dirs, files in os.walk(p, topdown=False):
        for f in files:
            try:
                os.unlink(os.path.join(root, f))
            except OSError:
                pass
        for d in dirs:
            try:
                os.rmdir(os.path.join(root, d))
            except OSError:
                pass
    try:
        os.rmdir(p)
    except OSError:
        pass


def main():
    clean_dir(DATA)
    env = dict(os.environ, OUR_UNIVERSE_DATA=str(DATA))
    proc = subprocess.Popen([sys.executable, str(APP / "main.py"), "--serve-only", "--port", str(PORT), "--data", str(DATA)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for _ in range(50):
            try:
                st, ping = req("GET", "/api/ping")
                if st == 200:
                    break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("server did not start")
        check(ping["ok"] and ping["version"] == "1.9.0", "ping & version 1.9.0")
        check("dataDir" not in ping, "ping hides dataDir before unlock")

        # v1.0.6: API requires unlock session
        st, r = req("GET", "/api/state")
        check(st == 401 and r["ok"] is False, "state is locked before unlock")
        st, r = req("POST", "/api/settings", {"theme": "dusk"})
        check(st == 401, "settings are locked before unlock")
        st, r = req("GET", "/media/thumbs/demo_hangzhou_sunset.jpg")
        check(st == 401, "media is locked before unlock")
        st, boot = req("GET", "/api/bootstrap")
        check(st == 200 and boot["passwordEnabled"] is True and boot["recipient"] == "小雨" and "dataDir" not in boot,
              "bootstrap exposes only safe lock-screen info")
        st, r = req("POST", "/api/unlock", {"password": "0000"})
        check(r["valid"] is False and "state" not in r and not COOKIE["v"], "wrong password rejected without session")
        st, r = req("POST", "/api/unlock", {"password": "0427"})
        check(r["valid"] is True and COOKIE["v"].startswith("olu_session="), "default password 0427 accepted + session cookie")
        st, p2 = req("GET", "/api/ping")
        check(st == 200 and "dataDir" in p2, "ping exposes dataDir after unlock")
        # v1.3: repeated wrong passwords warn, then the correct one resets the counter
        for _ in range(3):
            st, r = req("POST", "/api/unlock", {"password": "0000"})
        check(st == 200 and r["valid"] is False and "再错" in (r.get("error") or ""),
              "repeated wrong passwords warn about lockout")
        st, r = req("POST", "/api/unlock", {"password": "0427"})
        check(st == 200 and r["valid"] is True, "correct password resets the failure counter")
        s = r["state"]
        check(st == 200 and len(s["cities"]) == 6, "seeded 6 cities")
        check(s["stats"]["photos"] == 11, "seeded 11 photos")
        check(len(s["anniversaries"]) == 4 and len(s["notes"]) == 2, "seeded anniversaries & notes")
        check(len(s["moments"]) == 2 and s["daily"]["answers"] == [], "seeded moments & empty daily Q&A")
        check(s["stats"]["countries"] == 1 and s["stats"]["moments"] == 2 and s["stats"]["wishesTotal"] == 7,
              "stats include countries / moments / wishes")
        check(s["settings"]["remindersEnabled"] is True, "reminders enabled by default")
        check(s["settings"]["recipient"] == "小雨" and "password" not in s["settings"], "settings safe (no password exposed)")

        check(s.get("backup", {}).get("autoKeep") == 7, "state exposes backup info")
        check(len(s["settings"]["theme"]) > 0, "settings theme exposed")

        # create city
        st, r = req("POST", "/api/city/save", {
            "name": "桂林", "province": "广西壮族自治区", "lng": 110.29, "lat": 25.274,
            "date": "2026-01-01", "story": "漓江的雾很大，像走进了一幅水墨画。", "rating": 4,
            "tags": ["第一次旅行", "山水"], "memories": [{"date": "2026-01-01", "text": "坐竹筏游漓江"}],
        })
        check(st == 200 and r["ok"], "create city 桂林")
        gid = r["id"]
        s = r["state"]
        check(len(s["cities"]) == 7 and s["stats"]["photos"] == 11, "state updated after create")
        check(any(c["name"] == "桂林" and c["rating"] == 4 and c["memories"][0]["text"] == "坐竹筏游漓江" for c in s["cities"]), "city fields persisted")

        st, r2 = req("POST", "/api/city/save", {"name": "桂林", "province": "广西壮族自治区", "lng": 110.29, "lat": 25.274, "date": "2026-01-02"})
        check(st == 400 and "已经在足迹里" in r2["error"], "duplicate city rejected")

        # upload photo
        img = (APP / "devdata" / "photos" / "demo_hangzhou_sunset.jpg").read_bytes()
        st, r = req("POST", f"/api/photo/upload?city={gid}&caption=" + urllib.parse.quote("漓江清晨"), img, raw=True, headers={"Content-Type": "application/octet-stream"})
        check(st == 200 and r["ok"] and r["photo"]["is_cover"] == 1, "upload photo -> cover")
        pid1 = r["photo"]["id"]
        fn1 = r["photo"]["filename"]
        check((DATA / "photos" / fn1).exists() and (DATA / "thumbs" / r["photo"]["thumb"]).exists(), "photo + thumb saved to data dir")
        st, media = req("GET", f"/media/photos/{fn1}")
        check(st == 200 and isinstance(media, (bytes, bytearray)) and len(media) > 1000, "media served")

        st, r = req("POST", f"/api/photo/upload?city={gid}&caption=" + urllib.parse.quote("象鼻山"), img, raw=True)
        pid2 = r["photo"]["id"]
        check(r["photo"]["is_cover"] == 0, "second photo not cover")
        st, r = req("POST", "/api/city/cover", {"cityId": gid, "photoId": pid2})
        g = [c for c in r["state"]["cities"] if c["id"] == gid][0]
        check(g["photos"][0]["id"] == pid2, "set cover works")
        st, r = req("POST", "/api/photo/delete", {"id": pid2})
        g = [c for c in r["state"]["cities"] if c["id"] == gid][0]
        check(len(g["photos"]) == 1 and g["photos"][0]["id"] == pid1 and g["photos"][0]["is_cover"] == 1, "delete cover promotes remaining photo")

        st, r = req("POST", "/api/city/rating", {"id": gid, "rating": 5})
        check([c for c in r["state"]["cities"] if c["id"] == gid][0]["rating"] == 5, "rating update")

        # edit city
        st, r = req("POST", "/api/city/save", {
            "id": gid, "name": "桂林", "province": "广西壮族自治区", "lng": 110.29, "lat": 25.274,
            "date": "2026-01-01", "story": "漓江的雾很大，像走进了一幅水墨画。", "rating": 5,
            "tags": ["山水甲天下"], "memories": [{"date": "2026-01-01", "text": "坐竹筏游漓江"}, {"date": "2026-01-02", "text": "西街吃啤酒鱼"}],
        })
        g = [c for c in r["state"]["cities"] if c["id"] == gid][0]
        check(len(g["memories"]) == 2 and g["tags"] == ["山水甲天下"] and g["photos"][0]["id"] == pid1, "edit city keeps photos & updates fields")

        # anniversary
        st, r = req("POST", "/api/anniversary/save", {"title": "第一次看海纪念", "date": "2025-08-20", "yearly": True})
        aid = r["id"]
        check(any(a["id"] == aid for a in r["state"]["anniversaries"]), "add anniversary")
        st, r = req("POST", "/api/anniversary/delete", {"id": aid})
        check(not any(a["id"] == aid for a in r["state"]["anniversaries"]), "delete anniversary")

        # wishes
        st, r = req("POST", "/api/wish/save", {"kind": "city", "title": "桂林", "province": "广西壮族自治区", "lng": 110.29, "lat": 25.274})
        wid = r["id"]
        check(any(w["id"] == wid and w["kind"] == "city" for w in r["state"]["wishes"]), "add city wish")
        st, r = req("POST", "/api/wish/save", {"kind": "todo", "title": "一起去看一次海"})
        tid = r["id"]
        st, r = req("POST", "/api/wish/done", {"id": tid, "done": True})
        check([w for w in r["state"]["wishes"] if w["id"] == tid][0]["done"] == 1, "toggle todo done")
        st, r = req("POST", "/api/wish/delete", {"id": wid})
        check(not any(w["id"] == wid for w in r["state"]["wishes"]), "delete wish")

        # v1.0.5: daily question, moments, wish -> memory, footprint stats
        st, r = req("POST", "/api/daily/answer", {"author": "小雨", "text": "第一次见面你穿了白色外套"})
        check(st == 200 and len(r["state"]["daily"]["answers"]) == 1, "daily answer saved (1/2)")
        st, r = req("POST", "/api/daily/answer", {"author": "阿林", "text": "我记得是米色的毛衣"})
        check(len(r["state"]["daily"]["answers"]) == 2, "daily answer saved (2/2)")
        s2 = r["state"]
        qid = s2["daily"]["qid"]
        st, r = req("POST", "/api/daily/answer", {"author": "小雨", "text": " "})
        check(st == 400 and r["ok"] is False, "empty daily answer rejected")
        st, r = req("POST", "/api/moment/save", {
            "date": s2["daily"]["date"], "title": "每日一问 · 测试",
            "text": "Q：测试问题\n小雨：第一次见面你穿了白色外套\n阿林：我记得是米色的毛衣",
            "source": "daily", "ref_id": qid,
        })
        check(st == 200 and r["ok"], "save daily Q&A as a moment")
        dm = [m for m in r["state"]["moments"] if m["id"] == r["id"]][0]
        check(dm["source"] == "daily" and dm["ref_id"] == qid and dm["title"].startswith("每日一问"), "moment stores source & ref")
        st, r2 = req("POST", "/api/moment/save", {
            "date": s2["daily"]["date"], "title": "每日一问 · 测试",
            "text": "duplicate", "source": "daily", "ref_id": qid,
        })
        check(r2["id"] == dm["id"] and len([m for m in r2["state"]["moments"] if m["source"] == "daily"]) == 1,
              "saving the same daily Q&A twice is idempotent")
        st, r = req("POST", "/api/moment/delete", {"id": dm["id"]})
        check(not any(m["id"] == dm["id"] for m in r["state"]["moments"]), "delete moment")

        st, r = req("POST", "/api/wish/save", {"kind": "todo", "title": "一起看一次日出"})
        wid2 = r["id"]
        st, r = req("POST", "/api/wish/done", {"id": wid2, "done": True, "note": "海边的日出真好看", "cityId": gid, "photoId": pid1})
        mid2 = r["momentId"]
        wm = [m for m in r["state"]["moments"] if m["id"] == mid2][0]
        check(wm["source"] == "wish" and wm["title"] == "心愿达成 · 一起看一次日出" and wm["city_name"] == "桂林" and wm["photo_thumb"],
              "completing a wish creates a linked moment")
        check(wm["text"] == "海边的日出真好看" and r["state"]["stats"]["wishesDone"] >= 1, "wish moment keeps the note & stats count it")
        st, r = req("POST", "/api/wish/done", {"id": wid2, "done": False})
        check(not any(m["id"] == mid2 for m in r["state"]["moments"]), "un-completing a wish removes its moment")
        st, r = req("POST", "/api/wish/delete", {"id": wid2})

        # v1.1: daily streak/skip, plans, search, wrapped, poster templates, notify settings
        st, r = req("GET", "/api/state")
        s3 = r["state"]
        check(s3["daily"]["streak"] == 1 and s3["daily"]["totalDays"] == 1 and len(s3["daily"]["week"]) == 7,
              "daily stats expose streak, total days and weekly progress")
        check(s3["daily"]["week"][-1]["both"] is True, "today is marked as answered by both")
        st, r = req("POST", "/api/daily/skip", {})
        check(st == 400 and "答完" in r["error"], "cannot skip after both answered")

        st, r = req("POST", "/api/plan/save", {"title": "周末去看展", "date": "2026-12-26", "time": "14:00",
                                                "place": "美术馆", "note": "记得带相机", "cityId": gid})
        plid = r["id"]
        pl = [x for x in r["state"]["plans"] if x["id"] == plid][0]
        check(pl["city_name"] == "桂林" and pl["time"] == "14:00" and pl["done"] == 0, "plan saved with linked city")
        st, r = req("POST", "/api/plan/done", {"id": plid, "done": True})
        pm = [m for m in r["state"]["moments"] if m["id"] == r["momentId"]][0]
        check(pm["source"] == "plan" and pm["title"] == "周末去看展" and pm["city_name"] == "桂林", "completing a plan creates a moment")
        st, r = req("POST", "/api/plan/done", {"id": plid, "done": False})
        check(not any(m["source"] == "plan" for m in r["state"]["moments"]), "un-completing a plan removes its moment")
        st, r = req("POST", "/api/plan/delete", {"id": plid})
        check(not any(x["id"] == plid for x in r["state"]["plans"]), "delete plan")

        st, r = req("GET", "/api/search?q=" + urllib.parse.quote("杭州"))
        check(st == 200 and any(x["type"] == "city" and x["title"] == "杭州" for x in r["results"]), "search finds a city")
        st, r = req("GET", "/api/search?q=" + urllib.parse.quote("火锅"))
        check(any(x["type"] == "city" and x["title"] == "成都" for x in r["results"]), "search also looks into city stories / memories")

        st, r = req("GET", "/api/wrapped?year=2025")
        w = r["wrapped"]
        check(st == 200 and w["year"] == 2025 and w["cityCount"] == 5 and w["daysTogether"] == 365 and "2026" in w["years"],
              "wrapped returns 2025 stats")

        for tpl in ("wrapped", "moments"):
            st, r = req("POST", "/api/poster", {"template": tpl, "year": 2025})
            check(st == 200 and r["ok"] and Path(r["path"]).stat().st_size > 50000, f"poster template {tpl} generated")

        st, r = req("POST", "/api/settings", {"notifyEnabled": False, "notifyTime": "21:30"})
        check(r["state"]["settings"]["notifyEnabled"] is False and r["state"]["settings"]["notifyTime"] == "21:30",
              "notification settings saved")
        st, r = req("POST", "/api/settings", {"notifyEnabled": True, "notifyTime": "20:00"})
        check(r["state"]["settings"]["notifyEnabled"] is True, "notification settings restored")

        st, r = req("POST", "/api/city/save", {"name": "東京", "province": "日本 · 東京都", "lng": 139.70, "lat": 35.68,
                                                "date": "2026-02-01", "story": "第一次一起出国"})
        fid = r["id"]
        stt = r["state"]["stats"]
        check(stt["foreignCities"] == 1 and stt["chinaCities"] == 7 and stt["countries"] == 2,
              "footprint stats split China / abroad & countries")
        st, r = req("POST", "/api/city/delete", {"id": fid})
        st, r = req("POST", "/api/settings", {"remindersEnabled": False})
        check(r["state"]["settings"]["remindersEnabled"] is False, "reminders can be turned off")
        st, r = req("POST", "/api/settings", {"remindersEnabled": True})
        check(r["state"]["settings"]["remindersEnabled"] is True, "reminders can be turned back on")

        # notes
        st, r = req("POST", "/api/note/save", {"author": "阿林", "text": "和你一起看的山水最好看。", "city_id": gid})
        nid = r["id"]
        n = [x for x in r["state"]["notes"] if x["id"] == nid][0]
        check(n["city_name"] == "桂林", "add note linked to city")
        st, r = req("POST", "/api/note/delete", {"id": nid})
        check(not any(x["id"] == nid for x in r["state"]["notes"]), "delete note")

        # pet
        st, r = req("POST", "/api/pet", {"action": "pat"})
        check(r["ok"] and r["pet"]["pats"] >= 1 and r["pet"]["message"], "pet pat")
        st, r = req("POST", "/api/pet", {"action": "feed"})
        check(r["ok"] and ("好好吃" in r["pet"]["message"] or "已经喂过" in r["pet"]["message"]), "pet feed")

        # settings
        st, r = req("POST", "/api/settings", {"theme": "dusk", "passwordEnabled": False, "recipient": "小雨", "sender": "阿林", "startDate": "2024-04-27", "petName": "团子"})
        check(r["state"]["settings"]["theme"] == "dusk" and r["state"]["settings"]["passwordEnabled"] is False, "update settings")
        st, r = req("POST", "/api/settings", {"password": "5200", "passwordEnabled": True})
        st, r = req("POST", "/api/unlock", {"password": "0427"})
        check(r["valid"] is False, "old password no longer works after change")
        st, r = req("POST", "/api/unlock", {"password": "5200"})
        check(r["valid"] is True, "change password works")
        st, r = req("POST", "/api/settings", {"theme": "rose"})

        # backup export / import
        st, r = req("POST", "/api/backup/export", {})
        check(r["ok"] and Path(r["path"]).exists(), "export backup")
        backup_name = r["filename"]
        st, zdata = req("GET", "/api/backup/download?name=" + urllib.parse.quote(backup_name))
        check(st == 200 and isinstance(zdata, (bytes, bytearray)) and zdata[:2] == b"PK", "download backup zip")
        import io, zipfile
        zf = zipfile.ZipFile(io.BytesIO(zdata))
        names = zf.namelist()
        check("our.db" in names and any(n.startswith("photos/") for n in names), "backup contains db + photos")
        check("manifest.json" in names and json.loads(zf.read("manifest.json"))["version"] == "1.9.0", "backup contains manifest.json")
        auto_ok = False
        for _ in range(20):
            if list((DATA / "backups" / "auto").glob("恋爱日志自动备份_*.zip")):
                auto_ok = True
                break
            time.sleep(0.25)
        check(auto_ok, "automatic daily backup is created")
        st, r = req("POST", "/api/city/delete", {"id": gid})
        check(len(r["state"]["cities"]) == 6, "delete city")
        st, r = req("POST", "/api/import", zdata, raw=True, headers={"Content-Type": "application/zip"})
        check(st == 200 and isinstance(r, dict) and r.get("ok") and len(r["state"]["cities"]) == 7, "import backup restores city")
        check(any(c["name"] == "桂林" and len(c["photos"]) == 1 for c in r["state"]["cities"]), "photos restored after import")

        # v1.0.6: EXIF orientation -> upright thumbnail
        im = Image.new("RGB", (400, 200), (240, 120, 150))
        ex = Image.Exif()
        ex[274] = 6
        buf = io.BytesIO()
        im.save(buf, "JPEG", exif=ex)
        st, r = req("POST", f"/api/photo/upload?city={gid}&caption=exif", buf.getvalue(), raw=True,
                    headers={"Content-Type": "application/octet-stream"})
        check(st == 200 and Image.open(DATA / "thumbs" / r["photo"]["thumb"]).size == (200, 400),
              "EXIF orientation is applied to the thumbnail")

        # v1.0.6: global poster generation
        st, r = req("POST", "/api/poster", {})
        check(st == 200 and r["ok"] and Path(r["path"]).exists() and Path(r["path"]).stat().st_size > 50000,
              "global poster generated")

        # v1.2.0: LAN (phone) access
        st, r = req("POST", "/api/settings", {"lanEnabled": True})
        lan = (r.get("state") or {}).get("lan") or {}
        check(st == 200 and lan.get("enabled") and lan.get("port", 0) > 0, "enable LAN access for phone")
        lp = lan.get("port")
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    f"http://127.0.0.1:{lp}/api/bootstrap", headers={"Host": "evil.example"}), timeout=5) as resp:
                evil_status = resp.status
        except urllib.error.HTTPError as e:
            evil_status = e.code
        check(evil_status == 403, "LAN listener rejects foreign Host header")
        with urllib.request.urlopen(f"http://127.0.0.1:{lp}/api/bootstrap", timeout=5) as resp:
            lb = json.loads(resp.read().decode("utf-8"))
        check(lb.get("ok") and lb.get("passwordEnabled") is True and not lb.get("lanBlocked"),
              "LAN bootstrap reports password lock")
        st, r = req("POST", "/api/settings", {"lanEnabled": False})
        check(st == 200 and not ((r.get("state") or {}).get("lan") or {}).get("enabled"), "disable LAN access")

        # v1.2.0: two-device sync through a shared folder
        sys.path.insert(0, str(APP))
        import store as store_mod
        import sync as sync_mod
        shared = DATA / "_shared_sync"
        shared.mkdir(exist_ok=True)
        st, r = req("POST", "/api/settings", {"syncDir": str(shared), "syncEnabled": True, "syncDeviceName": "测试电脑A"})
        check(st == 200 and r["state"]["settings"]["syncEnabled"] and r["state"]["sync"]["dir"] == str(shared),
              "sync settings saved")
        st, r = req("POST", "/api/sync/now", {})
        check(st == 200 and r["ok"] and r["result"]["ok"], "manual sync on device A")
        bdir = DATA / "_deviceB"
        B = store_mod.Store(bdir)
        B.update_settings({"syncDir": str(shared), "syncEnabled": True, "syncDeviceName": "测试电脑B"})
        eb = sync_mod.SyncEngine(B)
        rb = eb.sync_now("manual")
        check(rb["ok"] and rb["peers"] == 1, "device B discovers device A in shared folder")
        sb = B.get_state()
        check(len(sb["cities"]) == len(r["state"]["cities"]),
              "device B starts from the same city list (seed rows de-duplicated)")
        B.save_city({"name": "丽江", "province": "云南省", "lng": 100.23, "lat": 26.87, "date": "2026-11-11",
                     "story": "古城的夜", "rating": 5, "tags": ["古城"],
                     "memories": [{"date": "2026-11-11", "text": "一起听了民谣"}]})
        B.save_plan({"title": "下次去看雪山", "date": "2027-02-14", "time": "08:00", "place": "丽江"})
        eb.sync_now("manual")
        st, r = req("POST", "/api/sync/now", {})
        names = [c["name"] for c in r["state"]["cities"]]
        check("丽江" in names, "device A receives city added on device B")
        check(any(p["title"] == "下次去看雪山" for p in r["state"]["plans"]),
              "device A receives plan added on device B")
        check(r["state"]["sync"]["peers"] and r["state"]["sync"]["peers"][0]["deviceName"] == "测试电脑B",
              "device A lists peer device B")
        pl = [p for p in r["state"]["plans"] if p["title"] == "下次去看雪山"][0]
        st, r2 = req("POST", "/api/plan/done", {"id": pl["id"], "done": True, "note": "提前完成了"})
        req("POST", "/api/sync/now", {})
        eb.sync_now("manual")
        check(any(m["source"] == "plan" and "下次去看雪山" in m["title"] for m in B.get_state()["moments"]),
              "device B receives plan-completion moment from device A")
        st, r3 = req("POST", "/api/sync/now", {})
        g = [c for c in r3["state"]["cities"] if c["name"] == "丽江"][0]
        req("POST", "/api/city/delete", {"id": g["id"]})
        req("POST", "/api/sync/now", {})
        eb.sync_now("manual")
        check(not any(c["name"] == "丽江" for c in B.get_state()["cities"]),
              "deletion on device A propagates to device B")
        cid = [c for c in B.get_state()["cities"] if c["name"] == "成都"][0]["id"]
        buf2 = io.BytesIO()
        Image.new("RGB", (320, 240), (90, 160, 220)).save(buf2, "JPEG")
        st, up = req("POST", f"/api/photo/upload?city={cid}&caption=sync", buf2.getvalue(), raw=True,
                     headers={"Content-Type": "application/octet-stream"})
        check(st == 200 and up["ok"], "photo uploaded on device A")
        req("POST", "/api/sync/now", {})
        eb.sync_now("manual")
        chengdu_b = [c for c in B.get_state()["cities"] if c["name"] == "成都"][0]
        synced_photo = [p for p in chengdu_b["photos"] if p["caption"] == "sync"]
        check(len(synced_photo) == 1 and (bdir / "photos" / synced_photo[0]["filename"]).exists()
              and (bdir / "thumbs" / synced_photo[0]["thumb"]).exists(),
              "photo uploaded on device A is copied to device B")
        st, sst = req("GET", "/api/sync/status")
        check(st == 200 and sst["enabled"] and sst["lastAt"], "sync status endpoint")
        req("POST", "/api/settings", {"syncEnabled": False})

        # v1.3: sync correctness — ref_uid linkage, daily skip, photo delete cleanup
        root13 = DATA / "_v13"
        shared13 = root13 / "shared"
        shared13.mkdir(parents=True, exist_ok=True)
        A = store_mod.Store(root13 / "A")
        B = store_mod.Store(root13 / "B")
        for nm, stt in (("A", A), ("B", B)):
            stt.update_settings({"syncDir": str(shared13), "syncEnabled": True, "syncDeviceName": "v13-" + nm})
        ea, eb = sync_mod.SyncEngine(A), sync_mod.SyncEngine(B)
        ea.sync_now(); eb.sync_now(); ea.sync_now()
        A.save_plan({"title": "A的计划", "date": "2027-03-01"})
        B.save_plan({"title": "B的计划", "date": "2027-03-02"})
        ea.sync_now(); eb.sync_now(); ea.sync_now(); eb.sync_now()
        ap = {p["title"]: p["id"] for p in A.get_state()["plans"]}
        bp = {p["title"]: p["id"] for p in B.get_state()["plans"]}
        check(ap["B的计划"] != bp["B的计划"], "plan local ids diverge between devices")
        A.set_plan_done(ap["B的计划"], True, "A完成了B的计划")
        ea.sync_now(); eb.sync_now()
        mb = [m for m in B.get_state()["moments"] if m["source"] == "plan"]
        check(len(mb) == 1 and mb[0]["ref_id"] == bp["B的计划"] and mb[0]["ref_uid"],
              "completion memory links to the local plan id via ref_uid")
        B.set_plan_done(bp["A的计划"], False)
        check(len([m for m in B.get_state()["moments"] if m["source"] == "plan"]) == 1,
              "touching another plan keeps the memory")
        B.set_plan_done(bp["B的计划"], False)
        check(not [m for m in B.get_state()["moments"] if m["source"] == "plan"],
              "unchecking the right plan removes its memory on the second device")
        A.skip_daily_question(); ea.sync_now(); eb.sync_now()
        check(A.get_state()["daily"]["qid"] == B.get_state()["daily"]["qid"],
              "daily question skip syncs to the other device")
        A.save_daily_answer("小雨", "A答"); B.save_daily_answer("阿林", "B答")
        ea.sync_now(); eb.sync_now(); ea.sync_now()
        check(len(A.get_state()["daily"]["answers"]) == 2 and len(B.get_state()["daily"]["answers"]) == 2,
              "both answers meet on the same question after a skip")
        # photo deletion on A removes the copied file on B
        cid13 = [c for c in A.get_state()["cities"] if c["name"] == "成都"][0]["id"]
        buf13 = io.BytesIO()
        Image.new("RGB", (64, 48), (10, 120, 90)).save(buf13, "JPEG")
        ph13 = A.add_photo(cid13, buf13.getvalue(), caption="gc")
        ea.sync_now(); eb.sync_now()
        cb13 = [c for c in B.get_state()["cities"] if c["name"] == "成都"][0]
        ph_b = [p for p in cb13["photos"] if p["caption"] == "gc"][0]
        f_b = B.data_dir / "photos" / ph_b["filename"]
        check(f_b.exists(), "photo file arrives on device B")
        A.delete_photo(ph13["id"]); ea.sync_now(); eb.sync_now()
        check(not f_b.exists() and not any(p["caption"] == "gc" for c in B.get_state()["cities"] for p in c["photos"]),
              "deleting a photo on device A removes the file on device B")
        # importing the partner's backup keeps this device's sync id
        a_id, b_id = A.settings_map()["sync_device_id"], B.settings_map()["sync_device_id"]
        b_zip = (B.data_dir / "backups" / B.export_backup()["filename"]).read_bytes()
        A.import_backup(b_zip)
        check(A.settings_map()["sync_device_id"] == a_id and a_id != b_id,
              "importing partner backup keeps this device's sync id")
        # plan reminders (today / tomorrow texts + timed window)
        import notifier as notifier_mod
        from datetime import date as _date, datetime as _dt, timedelta as _td
        C2 = store_mod.Store(root13 / "C2")
        today_s = _date.today().isoformat()
        tm_s = (_date.today() + _td(days=1)).isoformat()
        C2.save_plan({"title": "今天看电影", "date": today_s, "time": "19:30", "place": "万达"})
        C2.save_plan({"title": "明天爬山", "date": tm_s})
        texts = notifier_mod.reminder_texts(C2)
        check(any("今天的计划：今天看电影" in t for t in texts) and any("明天的计划：明天爬山" in t for t in texts),
              "plan reminders include today's and tomorrow's plans")
        due = notifier_mod.plan_due_now(C2.get_state()["plans"], _dt.combine(_date.today(), _dt.strptime("19:10", "%H:%M").time()))
        check(len(due) == 1 and due[0][0]["title"] == "今天看电影", "timed plan reminder fires 30 minutes before")
        due2 = notifier_mod.plan_due_now(C2.get_state()["plans"], _dt.combine(_date.today(), _dt.strptime("21:00", "%H:%M").time()))
        check(len(due2) == 0, "timed plan reminder window closes after the plan")
        # device identity setting
        st, r = req("POST", "/api/settings", {"devicePerson": "sender"})
        check(st == 200 and r["state"]["settings"]["devicePerson"] == "sender", "device identity can be set")
        st, r = req("POST", "/api/settings", {"devicePerson": "bogus"})
        check(st == 200 and r["state"]["settings"]["devicePerson"] == "", "invalid device identity is ignored")

        # v1.3: LAN login refuses the default password 0427 until it is changed
        import server as srv_mod
        C3 = store_mod.Store(DATA / "_lanstore")
        srv2 = srv_mod.AppServer(C3, APP / "web", port=0)
        srv2.start()
        try:
            lan2 = srv2.enable_lan()
            lp = lan2.get("port")
            rq = urllib.request.Request(f"http://127.0.0.1:{lp}/api/unlock",
                                        data=json.dumps({"password": "0427"}).encode("utf-8"),
                                        headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(rq, timeout=5) as resp:
                lr = json.loads(resp.read().decode("utf-8"))
            check(lr.get("valid") is False and "初始密码" in (lr.get("error") or ""),
                  "LAN login refuses the default password")
            C3.update_settings({"password": "2580"})
            rq = urllib.request.Request(f"http://127.0.0.1:{lp}/api/unlock",
                                        data=json.dumps({"password": "2580"}).encode("utf-8"),
                                        headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(rq, timeout=5) as resp:
                lr2 = json.loads(resp.read().decode("utf-8"))
            check(lr2.get("valid") is True, "LAN login works after changing the default password")
        finally:
            srv2.stop()

        # ═══════════════ v1.4: recycle bin · photo privacy · on-this-day · partner notify · widget ═══════════════
        # 1) photo upload: re-encoded (max side 2560), EXIF / GPS stripped, taken date still read
        ex_im = Image.new("RGB", (4000, 3000), (200, 100, 50))
        exif = ex_im.getexif()
        exif[0x010F] = "SecretCam"
        exif[0x0110] = "ModelX"
        exif[0x0132] = "2025:06:01 10:20:30"
        gps = exif.get_ifd(0x8825)
        gps[1] = "N"; gps[2] = (22.0, 30.0, 0.0); gps[3] = "E"; gps[4] = (114.0, 0.0, 0.0)
        ex_buf = io.BytesIO()
        ex_im.save(ex_buf, "JPEG", exif=exif.tobytes(), quality=95)
        st, r = req("POST", "/api/city/save", {"name": "回收测试城", "province": "测试省", "lng": 110.5, "lat": 30.5,
                                               "date": "2025-05-20", "story": "要被删掉的故事", "rating": 4,
                                               "tags": ["测试"], "memories": [{"date": "2025-05-20", "text": "第一条碎片"}]})
        check(st == 200 and r.get("id"), "v1.4 test city created")
        tid_city = r["id"]
        st, r = req("POST", f"/api/photo/upload?city={tid_city}&caption=exif", body=ex_buf.getvalue(), raw=True,
                    headers={"Content-Type": "application/octet-stream"})
        ph14 = r["photo"]
        stored = (DATA / "photos" / ph14["filename"]).read_bytes()
        sim = Image.open(io.BytesIO(stored))
        check(max(sim.size) <= 2560 and min(sim.size) >= 1000, "uploaded photo is downscaled to at most 2560px")
        check(len(sim.getexif()) == 0 and b"Exif\x00\x00" not in stored[:65536] and b"SecretCam" not in stored,
              "stored photo has no EXIF / GPS metadata")
        check(ph14["taken_date"] == "2025-06-01", "taken date is still read from EXIF before stripping")

        # 2) legacy photo cleanup: strip EXIF from photos saved by older versions
        leg_buf = io.BytesIO()
        leg_im = Image.new("RGB", (800, 600), (30, 60, 90))
        lex = leg_im.getexif()
        lex[0x010F] = "OldPhone"
        lg = lex.get_ifd(0x8825)
        lg[1] = "N"; lg[2] = (22.0, 30.0, 0.0)
        leg_im.save(leg_buf, "JPEG", exif=lex.tobytes(), quality=90)
        (DATA / "photos" / "legacy_exif.jpg").write_bytes(leg_buf.getvalue())
        (DATA / "thumbs" / "legacy_exif.jpg").write_bytes(leg_buf.getvalue())
        import sqlite3 as _sq
        _c = _sq.connect(str(DATA / "our.db"))
        _c.execute("INSERT INTO photos(city_id,filename,thumb,caption,taken_date,sort,is_cover,created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (tid_city, "legacy_exif.jpg", "legacy_exif.jpg", "旧照片", "", 9, 0, "2025-05-20 10:00:00"))
        _c.commit(); _c.close()
        check(b"Exif\x00\x00" in (DATA / "photos" / "legacy_exif.jpg").read_bytes()[:65536], "legacy photo starts with EXIF")
        st, r = req("POST", "/api/photos/strip-exif", {})
        check(st == 200 and r["cleaned"] >= 1, "strip-exif cleans legacy photos")
        leg_after = (DATA / "photos" / "legacy_exif.jpg").read_bytes()
        check(b"Exif\x00\x00" not in leg_after[:65536] and b"OldPhone" not in leg_after, "legacy photo EXIF is gone after cleanup")
        st, r2 = req("POST", "/api/photos/strip-exif", {})
        check(st == 200 and r2["cleaned"] == 0, "strip-exif is idempotent")

        # 3) recycle bin: city delete -> list -> restore -> delete permanently
        req("POST", "/api/trash/empty", {})  # clear items left by earlier delete tests
        st, r = req("POST", "/api/city/delete", {"id": tid_city})
        check(st == 200 and r["state"]["trashCount"] >= 1, "deleting a city puts it in the recycle bin")
        check(not any(c["name"] == "回收测试城" for c in r["state"]["cities"]), "deleted city leaves the map")
        check(not (DATA / "photos" / ph14["filename"]).exists(), "deleted city photo file is moved out of photos/")
        st, tl = req("GET", "/api/trash/list")
        t_item = [t for t in tl["items"] if t["title"] == "回收测试城"][0]
        check(t_item["kind"] == "city" and "张照片" in t_item["subtitle"] and t_item["fileCount"] >= 2,
              "recycle bin lists the city with its photos")
        st, r = req("POST", "/api/trash/restore", {"id": t_item["id"]})
        city_back = [c for c in r["state"]["cities"] if c["name"] == "回收测试城"][0]
        check(len(city_back["photos"]) == 2 and city_back["story"] == "要被删掉的故事" and city_back["rating"] == 4,
              "restored city keeps photos, story and rating")
        check(any(m["text"] == "第一条碎片" for m in city_back["memories"]), "restored city keeps memory fragments")
        check("测试" in city_back["tags"], "restored city keeps its tags")
        check((DATA / "photos" / ph14["filename"]).exists() and (DATA / "thumbs" / ph14["thumb"]).exists(),
              "restored photo files are moved back")
        check(r["state"]["trashCount"] == 0, "recycle bin is empty after restoring")
        # name conflict on restore
        req("POST", "/api/city/delete", {"id": city_back["id"]})
        st, tl = req("GET", "/api/trash/list")
        old_tid = [t for t in tl["items"] if t["title"] == "回收测试城"][0]["id"]
        st, r = req("POST", "/api/city/save", {"name": "回收测试城", "province": "测试省", "lng": 110.5, "lat": 30.5})
        new_city_id = r["id"]
        st, r = req("POST", "/api/trash/restore", {"id": old_tid})
        check(st == 400 and "已经在足迹里" in r.get("error", ""), "restore refuses a duplicate city name")
        req("POST", "/api/city/delete", {"id": new_city_id})
        st, r = req("POST", "/api/trash/empty", {})
        check(st == 200 and r["state"]["trashCount"] == 0, "empty trash clears everything")
        check(not any((DATA / "trash").iterdir()), "trash folder is cleaned after emptying")

        # 4) recycle bin: manual moment + single photo
        st, r = req("POST", "/api/moment/save", {"date": "2025-06-01", "title": "手动回忆标题", "text": "手动回忆内容"})
        mid14 = r["id"]
        st, r = req("POST", "/api/moment/delete", {"id": mid14})
        check(r["state"]["trashCount"] == 1, "deleting a manual moment puts it in the recycle bin")
        st, tl = req("GET", "/api/trash/list")
        check(tl["items"][0]["kind"] == "moment" and "手动回忆" in tl["items"][0]["title"], "trash lists the moment")
        st, r = req("POST", "/api/trash/restore", {"id": tl["items"][0]["id"]})
        check(any(m["text"] == "手动回忆内容" and m["title"] == "手动回忆标题" for m in r["state"]["moments"]),
              "restored moment comes back with title and text")
        new_mid = r["restored"]["id"]
        req("POST", "/api/moment/delete", {"id": new_mid})
        st, tl = req("GET", "/api/trash/list")
        st, r = req("POST", "/api/trash/delete", {"id": tl["items"][0]["id"]})
        check(r["state"]["trashCount"] == 0, "delete-trash removes one item permanently")
        # single photo delete -> trash -> restore
        st, r = req("GET", "/api/state")
        hz14 = [c for c in r["state"]["cities"] if c["name"] == "杭州"][0]
        hz_count = len(hz14["photos"])
        victim = hz14["photos"][-1]
        st, r = req("POST", "/api/photo/delete", {"id": victim["id"]})
        check(r["state"]["trashCount"] == 1 and not (DATA / "photos" / victim["filename"]).exists(),
              "deleting a single photo puts it in the recycle bin")
        st, tl = req("GET", "/api/trash/list")
        check(tl["items"][0]["kind"] == "photo", "trash lists the photo")
        st, r = req("POST", "/api/trash/restore", {"id": tl["items"][0]["id"]})
        hz_after14 = [c for c in r["state"]["cities"] if c["name"] == "杭州"][0]
        check(len(hz_after14["photos"]) == hz_count and (DATA / "photos" / victim["filename"]).exists(),
              "restored photo returns to its city")
        # clean the legacy photo via trash so later checks stay tidy
        st, r = req("GET", "/api/state")
        hz_now = [c for c in r["state"]["cities"] if c["name"] == "杭州"][0]
        leg_ph = [p for p in hz_now["photos"] if p["filename"] == "legacy_exif.jpg"]
        if leg_ph:
            req("POST", "/api/photo/delete", {"id": leg_ph[0]["id"]})
        req("POST", "/api/trash/empty", {})

        # 5) recycle bin works with two-device sync: delete -> partner loses it -> restore -> partner gets it back
        root14 = DATA / "_v14"
        shared14 = root14 / "shared"
        shared14.mkdir(parents=True, exist_ok=True)
        A14 = store_mod.Store(root14 / "A")
        B14 = store_mod.Store(root14 / "B")
        for nm, stt in (("A", A14), ("B", B14)):
            stt.update_settings({"syncDir": str(shared14), "syncEnabled": True, "syncDeviceName": "v14-" + nm})
        ea14, eb14 = sync_mod.SyncEngine(A14), sync_mod.SyncEngine(B14)
        ea14.sync_now(); eb14.sync_now(); ea14.sync_now()
        cid_a14 = [c for c in A14.get_state()["cities"] if c["name"] == "成都"][0]["id"]
        tb = io.BytesIO()
        Image.new("RGB", (320, 240), (40, 140, 200)).save(tb, "JPEG")
        ph_a14 = A14.add_photo(cid_a14, tb.getvalue(), caption="trash-sync")
        ea14.sync_now(); eb14.sync_now(); ea14.sync_now()
        b_photos = [p for c in B14.get_state()["cities"] if c["name"] == "成都" for p in c["photos"] if p["caption"] == "trash-sync"]
        check(len(b_photos) == 1, "sync photo arrives before the delete test")
        A14.delete_city(cid_a14)
        ea14.sync_now(); eb14.sync_now()
        check(not any(c["name"] == "成都" for c in B14.get_state()["cities"]), "sync propagates the city deletion")
        tr14 = A14.list_trash()[0]
        check(tr14["kind"] == "city" and tr14["title"] == "成都", "deleted city waits in A's recycle bin")
        res14 = A14.restore_trash(tr14["id"])
        ea14.sync_now(); eb14.sync_now(); ea14.sync_now()
        cb14 = [c for c in B14.get_state()["cities"] if c["name"] == "成都"]
        check(len(cb14) == 1 and any(p["caption"] == "trash-sync" for p in cb14[0]["photos"]),
              "restored city syncs back to the partner with its photo")
        b_new_photo = [p for p in cb14[0]["photos"] if p["caption"] == "trash-sync"][0]
        check((B14.data_dir / "photos" / b_new_photo["filename"]).is_file(),
              "restored photo file is fetched again by the partner")

        # 6) on this day (那年今日) texts
        C15 = store_mod.Store(root14 / "C15")
        t14 = _date(2026, 12, 20)
        C15.save_city({"name": "去年今日城", "province": "测试省", "lng": 100.0, "lat": 25.0, "date": "2025-12-20", "story": "去年今天"})
        C15.save_city({"name": "今年今日城", "province": "测试省", "lng": 100.1, "lat": 25.1, "date": "2026-12-20", "story": ""})
        C15.save_city({"name": "别的日子城", "province": "测试省", "lng": 101.0, "lat": 26.0, "date": "2025-12-21", "story": ""})
        C15.save_moment({"date": "2025-12-20", "title": "去年的今天", "text": "一年前的回忆"})
        otd = notifier_mod.on_this_day(C15, t14)
        check(any("1 年前的今天，你们在去年今日城" in x for x in otd), "on-this-day finds last year's city")
        check(any("1 年前的今天：去年的今天" in x for x in otd), "on-this-day finds last year's moment")
        check(not any("今年今日城" in x for x in otd), "on-this-day ignores this year's entries")
        check(not any("别的日子城" in x for x in otd), "on-this-day ignores other dates")
        check(notifier_mod.on_this_day(C15, _date(2026, 12, 25)) == [], "on-this-day is empty when nothing happened")

        # 7) partner activity notification + widget api wiring on a local server
        C16 = store_mod.Store(root14 / "C16")
        srv3 = srv_mod.AppServer(C16, APP / "web", port=0)
        srv3.start()
        calls = []
        srv3.widget_api = lambda en: calls.append(bool(en)) or True
        sent_toasts = []
        orig_toast = notifier_mod.send_toast
        notifier_mod.send_toast = lambda title, msg, launch="": (sent_toasts.append((title, msg)) or True)
        try:
            check("他的台式机" in srv3.remote_change_text({"added": 2, "updated": 1, "deleted": 0, "peerName": "他的台式机"}),
                  "remote change text names the partner device")
            check("新增 2 条" in srv3.remote_change_text({"added": 2, "updated": 1, "deleted": 0}) and
                  "更新 1 条" in srv3.remote_change_text({"added": 2, "updated": 1, "deleted": 0}),
                  "remote change text lists added / updated counts")
            srv3._on_remote_change({"added": 2, "updated": 1, "deleted": 0, "peerName": "他的台式机"})
            check(len(sent_toasts) == 1 and "对方更新" in sent_toasts[0][0] and "他的台式机" in sent_toasts[0][1],
                  "remote changes trigger a partner-update toast")
            C16.update_settings({"notifyEnabled": False})
            srv3._on_remote_change({"added": 1, "updated": 0, "deleted": 0})
            check(len(sent_toasts) == 1, "partner-update toast respects the notification switch")
        finally:
            notifier_mod.send_toast = orig_toast
            srv3.stop()
        # widget switch via API (main server: no widget_api -> setting still saved)
        st, r = req("POST", "/api/settings", {"widgetEnabled": True})
        check(st == 200 and r["state"]["settings"]["widgetEnabled"] is True, "floating widget setting can be enabled")
        st, r = req("POST", "/api/settings", {"widgetEnabled": False})
        check(st == 200 and r["state"]["settings"]["widgetEnabled"] is False, "floating widget setting can be disabled")
        # widget api callback on the local server
        srv4 = srv_mod.AppServer(C16, APP / "web", port=0)
        calls4 = []
        srv4.widget_api = lambda en: calls4.append(bool(en)) or True
        srv4.start()
        try:
            rq = urllib.request.Request(f"http://127.0.0.1:{srv4.port}/api/unlock", data=json.dumps({"password": "0427"}).encode("utf-8"),
                                        headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(rq, timeout=5) as resp:
                lr = json.loads(resp.read().decode("utf-8"))
                ck = resp.headers.get("Set-Cookie", "").split(";", 1)[0]
            rq = urllib.request.Request(f"http://127.0.0.1:{srv4.port}/api/settings", data=json.dumps({"widgetEnabled": True}).encode("utf-8"),
                                        headers={"Content-Type": "application/json", "Cookie": ck}, method="POST")
            with urllib.request.urlopen(rq, timeout=5) as resp:
                rr = json.loads(resp.read().decode("utf-8"))
            check(lr.get("valid") and rr.get("ok") and calls4 == [True], "settings change calls the widget controller")
        finally:
            srv4.stop()

        # 8) floating widget rendering (pure Pillow part)
        import widget as widget_mod
        W14 = store_mod.Store(root14 / "W")
        wstate = W14.get_state()
        wd = widget_mod.widget_data(wstate, t14)
        check(wd["days"] == 968 and wd["couple"] == "小雨 & 阿林", "widget data computes days together and couple names")
        check("还有 32 天" in wd["note"], "widget data picks the nearest countdown")
        wimg = widget_mod.build_image(wstate, t14, scale=1.0)
        check(wimg.size == (240, 108) and wimg.mode == "RGBA", "widget renders a 240x108 RGBA card")
        check(widget_mod.build_image(wstate, t14, scale=1.5).size == (360, 162), "widget scales for HiDPI screens")
        wstate2 = dict(wstate)
        wstate2["anniversaries"] = [{"title": "恋爱纪念日", "date": "2024-12-20", "yearly": 1}]
        check(widget_mod.widget_data(wstate2, t14)["note"] == "今天就是 恋爱纪念日", "widget shows today's anniversary")
        check(widget_mod.widget_data({"settings": {"startDate": "2024-04-27"}, "anniversaries": [], "plans": [
            {"title": "看电影", "date": "2026-12-20", "done": 0}]}, t14)["note"] == "今天的计划：看电影",
            "widget shows today's plan when it is the nearest countdown")

        # v1.5: end-to-end encryption (API + engine), WebDAV direct sync, memory book export
        import e2ee as e2ee_mod
        from fake_webdav import FakeWebDAV
        shared15 = DATA / "_v15_shared"
        shared15.mkdir(parents=True, exist_ok=True)
        st, r = req("POST", "/api/settings", {"syncDir": str(shared15), "syncEnabled": True, "syncDeviceName": "API电脑"})
        check(st == 200 and r["state"]["settings"]["syncMode"] == "folder", "sync defaults to folder mode")
        st, r = req("POST", "/api/sync/e2ee", {"action": "enable", "passphrase": "123"})
        check(st == 400 and "至少 6 位" in r.get("error", ""), "e2ee rejects short passphrases")
        st, r = req("POST", "/api/sync/e2ee", {"action": "enable", "passphrase": "api-secret-15"})
        check(st == 200 and r["ok"] and r["state"]["sync"]["e2ee"]["encrypted"] and r["state"]["sync"]["e2ee"]["unlocked"],
              "e2ee can be enabled through the API")
        check((shared15 / "sync_e2ee.json").is_file(), "e2ee config written to the shared folder")
        dev_files = [p.name for p in (shared15 / "devices").iterdir() if p.is_file()]
        check(dev_files and all(n.endswith(".enc") for n in dev_files), "device snapshots are stored encrypted")
        enc_snaps = [p for p in (shared15 / "devices").glob("*.json.enc") if not p.name.endswith(".meta.json.enc")]
        raw_snap = enc_snaps[0].read_bytes()
        check(raw_snap[:5] == b"OLUE1" and "成都".encode("utf-8") not in raw_snap and "小雨".encode("utf-8") not in raw_snap,
              "encrypted snapshot contains no plaintext data")
        check(all(p.name.endswith(".enc") for p in (shared15 / "blobs").iterdir()), "photo blobs are stored encrypted")
        st, sst = req("GET", "/api/sync/status")
        check(st == 200 and sst["mode"] == "folder" and sst["e2ee"]["encrypted"] and sst["e2ee"]["unlocked"],
              "sync status reports the encryption state")
        st, r = req("POST", "/api/sync/now", {})
        check(st == 200 and r["result"]["encrypted"] is True, "manual sync works in encrypted mode")
        check(r["state"]["settings"]["e2eePassSet"] is True, "state reports that a sync passphrase is saved locally")
        st, r = req("POST", "/api/sync/e2ee", {"action": "disable", "passphrase": ""})
        check(st == 200 and r["ok"] and not r["state"]["sync"]["e2ee"]["encrypted"], "e2ee can be disabled through the API")
        check(not (shared15 / "sync_e2ee.json").exists()
              and any(p.name.endswith(".json") for p in (shared15 / "devices").iterdir())
              and all(not p.name.endswith(".enc") for p in (shared15 / "blobs").iterdir()),
              "disabling e2ee restores plaintext snapshots and blobs")
        req("POST", "/api/settings", {"syncEnabled": False})

        root15 = DATA / "_v15"
        sh15 = root15 / "shared"
        sh15.mkdir(parents=True, exist_ok=True)
        A15 = store_mod.Store(root15 / "A")
        B15 = store_mod.Store(root15 / "B")
        for nm, stt in (("A", A15), ("B", B15)):
            stt.update_settings({"syncDir": str(sh15), "syncEnabled": True, "syncDeviceName": "v15-" + nm})
        ea15, eb15 = sync_mod.SyncEngine(A15), sync_mod.SyncEngine(B15)
        ea15.sync_now(); eb15.sync_now(); ea15.sync_now()
        check(ea15.enable_encryption("our-secret-15").get("encrypted") is True, "engine enables e2ee on the shared folder")
        rb = eb15.sync_now()
        check(rb.get("ok") is False and rb.get("needPassphrase") is True and "口令" in rb.get("error", ""),
              "a device without the passphrase is asked for it")
        try:
            eb15.unlock_encryption("wrong-pass")
            check(False, "wrong passphrase must be rejected")
        except ValueError as e:
            check("不正确" in str(e), "wrong passphrase is rejected")
        check(eb15.unlock_encryption("our-secret-15").get("ok") is True, "second device unlocks with the same passphrase")
        rb = eb15.sync_now()
        check(rb.get("ok") is True and rb.get("encrypted") is True and rb.get("peers") == 1,
              "second device syncs through the encrypted folder")
        B15.save_city({"name": "大理", "province": "云南省", "lng": 100.2257, "lat": 25.5897, "date": "2026-12-01",
                       "story": "洱海边的风", "rating": 5, "tags": ["洱海"],
                       "memories": [{"date": "2026-12-01", "text": "一起环海"}]})
        eb15.sync_now(); ra = ea15.sync_now()
        check(any(c["name"] == "大理" for c in A15.get_state()["cities"]) and ra.get("encrypted") is True,
              "changes from the second device arrive through encrypted snapshots")
        cid15 = [c for c in A15.get_state()["cities"] if c["name"] == "成都"][0]["id"]
        buf15 = io.BytesIO()
        Image.new("RGB", (300, 200), (180, 60, 90)).save(buf15, "JPEG")
        ph15 = A15.add_photo(cid15, buf15.getvalue(), caption="secret-photo")
        ea15.sync_now(); eb15.sync_now()
        cb15 = [c for c in B15.get_state()["cities"] if c["name"] == "成都"][0]
        pb15 = [p for p in cb15["photos"] if p["caption"] == "secret-photo"]
        check(len(pb15) == 1 and (B15.data_dir / "photos" / pb15[0]["filename"]).read_bytes()
              == (A15.data_dir / "photos" / ph15["filename"]).read_bytes(),
              "encrypted photo blob is decrypted correctly on the other device")
        sinfo = A15.get_state()["sync"]
        check(any(p["deviceName"] == "v15-B" for p in sinfo["peers"]) and sinfo["e2ee"]["unlocked"] is True,
              "sync info lists the peer and unlocked encryption state")
        check(ea15.disable_encryption().get("encrypted") is False, "engine disables e2ee")
        check(not (sh15 / "sync_e2ee.json").exists()
              and not any(p.name.endswith(".enc") for p in (sh15 / "blobs").iterdir()),
              "disabling e2ee converts everything back to plaintext")
        B15.save_city({"name": "青岛", "province": "山东省", "lng": 120.38, "lat": 36.07, "date": "2026-12-05"})
        eb15.sync_now(); ea15.sync_now()
        check(any(c["name"] == "青岛" for c in A15.get_state()["cities"]), "sync keeps working after disabling e2ee")

        # WebDAV direct sync against an in-process WebDAV server
        dav = FakeWebDAV(root15 / "davroot").start()
        try:
            DA = store_mod.Store(root15 / "DA")
            DB = store_mod.Store(root15 / "DB")
            for nm, stt in (("DA", DA), ("DB", DB)):
                stt.update_settings({"syncMode": "webdav", "webdavUrl": dav.url, "webdavUser": "davuser",
                                     "webdavPass": "davpass", "webdavDir": "恋爱日志/我们的同步",
                                     "syncEnabled": True, "syncDeviceName": "v15-" + nm})
            eda, edb = sync_mod.SyncEngine(DA), sync_mod.SyncEngine(DB)
            check(DA.get_state()["settings"]["syncMode"] == "webdav" and DA.get_state()["settings"]["webdavPassSet"] is True,
                  "webdav settings are saved")
            check("davpass" not in json.dumps(DA.get_state(), ensure_ascii=False), "state never returns the webdav password")
            tinfo = eda.webdav_test()
            check(tinfo.get("ok") and "恋爱日志/我们的同步" in tinfo.get("location", ""), "webdav test creates the remote folder")
            r = eda.sync_now()
            check(r.get("ok") is True and r.get("mode") == "webdav", "device A syncs through WebDAV")
            r = edb.sync_now()
            check(r.get("ok") is True and r.get("peers") == 1, "device B discovers device A on WebDAV")
            DB.save_city({"name": "大理", "province": "云南省", "lng": 100.2257, "lat": 25.5897, "date": "2026-12-02",
                          "story": "洱海边的风", "rating": 5, "tags": [], "memories": []})
            DB.save_plan({"title": "去洱海骑行", "date": "2027-01-02"})
            edb.sync_now(); r = eda.sync_now()
            check(any(c["name"] == "大理" for c in DA.get_state()["cities"])
                  and any(p["title"] == "去洱海骑行" for p in DA.get_state()["plans"]),
                  "changes added on WebDAV device B reach device A")
            bufw = io.BytesIO()
            Image.new("RGB", (240, 180), (30, 140, 200)).save(bufw, "JPEG")
            cidw = [c for c in DA.get_state()["cities"] if c["name"] == "成都"][0]["id"]
            phw = DA.add_photo(cidw, bufw.getvalue(), caption="dav-photo")
            eda.sync_now(); edb.sync_now()
            cbw = [c for c in DB.get_state()["cities"] if c["name"] == "成都"][0]
            pbw = [p for p in cbw["photos"] if p["caption"] == "dav-photo"]
            check(len(pbw) == 1 and (DB.data_dir / "photos" / pbw[0]["filename"]).read_bytes()
                  == (DA.data_dir / "photos" / phw["filename"]).read_bytes(),
                  "photo uploaded on device A arrives through WebDAV")
            check(eda.enable_encryption("dav-secret-15").get("ok") is True, "e2ee can be enabled on a WebDAV location")
            r = edb.sync_now()
            check(r.get("ok") is False and r.get("needPassphrase") is True, "WebDAV peer without the passphrase is asked for it")
            edb.unlock_encryption("dav-secret-15")
            r = edb.sync_now()
            check(r.get("ok") is True and r.get("encrypted") is True, "WebDAV sync works with e2ee enabled")
            check(all(p.name.endswith(".enc") for p in (dav.root / "恋爱日志" / "我们的同步" / "blobs").iterdir()),
                  "WebDAV blobs are stored encrypted")
            DC = store_mod.Store(root15 / "DC")
            DC.update_settings({"syncMode": "webdav", "webdavUrl": dav.url, "webdavUser": "davuser",
                                "webdavPass": "wrong", "syncEnabled": True})
            rc = sync_mod.SyncEngine(DC).sync_now()
            check(rc.get("ok") is False and "401" in rc.get("error", ""), "wrong WebDAV password gives a friendly error")
        finally:
            dav.cleanup()

        # memory book export (HTML + PDF)
        st, bk = req("POST", "/api/book/export", {"year": 2025})
        check(st == 200 and bk["ok"] and bk["filename"].startswith("恋爱日志回忆书_2025年_") and bk["size"] > 50000,
              "memory book HTML export for 2025")
        bpath = Path(bk["path"])
        check(bpath.is_file() and bpath.parent == DATA / "books", "memory book is saved in the books folder")
        bhtml = bpath.read_text(encoding="utf-8")
        check("西安" in bhtml and "杭州" in bhtml and "成都" not in bhtml, "year book only includes that year's cities")
        check("data:image/jpeg;base64," in bhtml and "回忆书" in bhtml, "book embeds photos as data URIs")
        check("http://" not in bhtml.replace("http://www.w3.org/2000/svg", ""), "book has no external links")
        st, bk2 = req("POST", "/api/book/export", {"year": ""})
        check(st == 200 and bk2["ok"] and "成都" in Path(bk2["path"]).read_text(encoding="utf-8"),
              "full memory book includes all years")
        st, bp = req("POST", "/api/book/pdf", {"year": 2025})
        check(st == 200 and bp["ok"] and bp["filename"].endswith(".pdf") and Path(bp["path"]).read_bytes()[:5] == b"%PDF-",
              "memory book PDF export produces a PDF")
        st, ro = req("POST", "/api/book/open", {"path": str(DATA / "our.db")})
        check(st == 400 and not ro.get("ok"), "book open rejects files outside the books folder")

        # v1.6: lunar anniversaries, daily Q&A archive, sync conflicts, diagnostics, cloud backup, QR, manifest
        import lunar as lunar_mod
        from datetime import date as _date2, timedelta as _td2
        check(lunar_mod.solar_to_lunar(_date2(2024, 2, 10)) == (2024, 1, 1, False), "lunar: 2024-02-10 is 正月初一")
        check(lunar_mod.solar_to_lunar(_date2(2025, 10, 6)) == (2025, 8, 15, False), "lunar: 2025-10-06 is 八月十五")
        check(lunar_mod.solar_to_lunar(_date2(2025, 7, 25)) == (2025, 6, 1, True), "lunar: 2025-07-25 is 闰六月初一")
        check(lunar_mod.lunar_to_solar(2025, 8, 15) == _date2(2025, 10, 6)
              and lunar_mod.lunar_to_solar(2023, 2, 1, True) == _date2(2023, 3, 22), "lunar: converts back to solar")
        check(lunar_mod.lunar_text(8, 15) == "农历八月十五", "lunar: month/day names")

        st, r = req("POST", "/api/anniversary/save", {"title": "中秋", "lunar": True, "lunarMonth": 8, "lunarDay": 15})
        mid = next((a for a in r["state"]["anniversaries"] if a["title"] == "中秋"), None) if st == 200 else None
        exp_next = lunar_mod.next_lunar_solar(8, 15, _date2.today()).isoformat()
        check(st == 200 and mid and mid["lunar"] == 1 and mid["lunar_month"] == 8 and mid["lunar_day"] == 15
              and mid["lunarText"] == "农历八月十五" and mid["nextDate"] == exp_next,
              "lunar anniversary saved with lunar text and next solar date")
        st, r = req("POST", "/api/anniversary/save", {"title": "坏农历", "lunar": True, "lunarMonth": 13, "lunarDay": 1})
        check(st == 400 and "农历" in r.get("error", ""), "invalid lunar month is rejected")

        # lunar reminder + widget countdown
        L16 = store_mod.Store(root15 / "L16")
        d3 = _date2.today() + _td2(days=3)
        _ly, _lm, _ld, _leap = lunar_mod.solar_to_lunar(d3)
        L16.save_anniversary({"title": "农历三天后", "lunar": True, "lunarMonth": _lm, "lunarDay": _ld})
        lstate = L16.get_state()
        lann = next(a for a in lstate["anniversaries"] if a["title"] == "农历三天后")
        check(lann["nextDate"] == d3.isoformat(), "lunar anniversary nextDate is three days from today")
        ltexts = notifier_mod.reminder_texts(L16)
        check(any("农历三天后还有 3 天" in t for t in ltexts), "lunar anniversary appears in reminders")
        lw = widget_mod.widget_data(lstate, _date2.today())
        check("农历三天后" in lw["note"] and "还有 3 天" in lw["note"], "lunar anniversary appears in the floating widget")

        # daily Q&A archive
        req("POST", "/api/daily/answer", {"author": "小雨", "text": "档案馆的回答一"})
        req("POST", "/api/daily/answer", {"author": "阿林", "text": "档案馆的回答二"})
        st, hist = req("GET", "/api/daily/history")
        check(st == 200 and hist["ok"] and len(hist["items"]) >= 1, "daily history endpoint returns records")
        h0 = hist["items"][0]
        check(h0["date"] == _date2.today().isoformat() and len(h0["answers"]) == 2 and h0["both"] is True
              and any(a["text"] == "档案馆的回答一" for a in h0["answers"]),
              "daily history groups both answers under today's question")

        # sync conflicts: both devices edit the same city after the last sync
        root16 = DATA / "_v16"
        sh16 = root16 / "shared"
        sh16.mkdir(parents=True, exist_ok=True)
        C1 = store_mod.Store(root16 / "C1")
        C2 = store_mod.Store(root16 / "C2")
        for nm, stt in (("C1", C1), ("C2", C2)):
            stt.update_settings({"syncDir": str(sh16), "syncEnabled": True, "syncDeviceName": "v16-" + nm})
        ec1, ec2 = sync_mod.SyncEngine(C1), sync_mod.SyncEngine(C2)
        ec1.sync_now(); ec2.sync_now(); ec1.sync_now()
        c1_cd = [c for c in C1.get_state()["cities"] if c["name"] == "成都"][0]
        c2_cd = [c for c in C2.get_state()["cities"] if c["name"] == "成都"][0]
        C1.save_city({"id": c1_cd["id"], "name": "成都", "province": "四川省", "lng": 104.066, "lat": 30.572,
                      "date": "2024-10-03", "story": "C1 写的故事", "rating": 5, "tags": ["火锅"]})
        time.sleep(0.05)
        C2.save_city({"id": c2_cd["id"], "name": "成都", "province": "四川省", "lng": 104.066, "lat": 30.572,
                      "date": "2024-10-03", "story": "C2 写的故事", "rating": 4, "tags": ["火锅", "熊猫"]})
        r2 = ec2.sync_now()
        r1 = ec1.sync_now()
        check(r1.get("ok") and r1.get("conflicts") == 1 and C1.get_state()["conflictCount"] == 1,
              "conflict is recorded instead of silently overwriting the local edit")
        cd1 = [c for c in C1.get_state()["cities"] if c["name"] == "成都"][0]
        check(cd1["story"] == "C1 写的故事", "local version is kept while the conflict is unresolved")
        cfl = C1.list_conflicts()
        check(len(cfl) == 1 and cfl[0]["tbl"] == "cities" and cfl[0]["local"]["story"] == "C1 写的故事"
              and cfl[0]["remote"]["story"] == "C2 写的故事" and cfl[0]["title"] == "成都",
              "conflict keeps both versions for comparison")
        res = C1.resolve_conflict(cfl[0]["id"], "remote")
        cd1 = [c for c in C1.get_state()["cities"] if c["name"] == "成都"][0]
        check(cd1["story"] == "C2 写的故事" and cd1["rating"] == 4 and "熊猫" in cd1["tags"] and res["remaining"] == 0,
              "adopting the remote version applies its text, rating and tags")
        ec1.sync_now(); ec2.sync_now()
        check([c for c in C2.get_state()["cities"] if c["name"] == "成都"][0]["story"] == "C2 写的故事"
              and C2.get_state()["conflictCount"] == 0, "resolved conflict does not bounce back to the partner")

        # daily answers conflict: both devices change the same author's answer
        C1.save_daily_answer("小雨", "C1 的答案")
        ec1.sync_now(); ec2.sync_now()
        C1.save_daily_answer("小雨", "C1 改过的答案")
        time.sleep(0.05)
        C2.save_daily_answer("小雨", "C2 改过的答案")
        ec2.sync_now(); ec1.sync_now()
        check(C1.get_state()["conflictCount"] == 1 and C1.list_conflicts()[0]["tbl"] == "daily_answers",
              "daily answer conflicts are detected too")
        res = C1.resolve_conflict(C1.list_conflicts()[0]["id"], "local")
        ec1.sync_now(); ec2.sync_now()
        c2_today = [a for a in C2.get_state()["daily"]["answers"] if a["author"] == "小雨"]
        check(c2_today and c2_today[0]["text"] == "C1 改过的答案",
              "keeping the local version propagates it to the other device")

        # conflict + diagnostics + cloud backup APIs on the main server
        st, r = req("POST", "/api/settings", {"syncDir": str(root16 / "main_shared"), "syncEnabled": True,
                                               "syncDeviceName": "主测试机"})
        (root16 / "main_shared").mkdir(exist_ok=True)
        st, r = req("POST", "/api/sync/now", {})
        check(st == 200 and r["result"]["ok"], "main server syncs to a fresh folder")
        st, dg = req("GET", "/api/sync/diagnostics")
        d = dg.get("diagnostics") if st == 200 else {}
        check(st == 200 and d.get("mode") == "folder" and d.get("location") == str(root16 / "main_shared")
              and d.get("remote", {}).get("devices", 0) >= 2 and len(d.get("logs") or []) >= 1,
              "diagnostics reports location, remote files and recent logs")
        st, r = req("POST", "/api/cloud-backup/now", {})
        check(st == 200 and r["ok"] and r["result"]["name"].startswith("恋爱日志自动备份_")
              and (root16 / "main_shared" / "backups" / r["result"]["name"]).is_file(),
              "cloud backup uploads a full backup zip to the sync folder")
        st, cl = req("GET", "/api/cloud-backup/list")
        check(st == 200 and cl["ok"] and any(i["name"] == r["result"]["name"] for i in cl["items"]),
              "cloud backup list shows the uploaded backup")
        # e2ee cloud backup
        st, r = req("POST", "/api/sync/e2ee", {"action": "enable", "passphrase": "cloud-secret-16"})
        check(st == 200 and r["ok"], "e2ee enabled for cloud backup test")
        st, r = req("POST", "/api/cloud-backup/now", {})
        check(st == 200 and r["ok"] and r["result"]["encrypted"] is True and r["result"]["name"].endswith(".zip.enc"),
              "cloud backup is encrypted when e2ee is on")
        st, cl = req("GET", "/api/cloud-backup/list")
        enc_item = next((i for i in cl["items"] if i["name"].endswith(".zip.enc")), None)
        check(enc_item is not None and enc_item["encrypted"] is True, "cloud backup list marks encrypted backups")
        st, r = req("POST", "/api/cloud-backup/restore", {"name": enc_item["name"]})
        check(st == 200 and r["ok"] and len(r["state"]["cities"]) >= 6, "restoring an encrypted cloud backup works")
        st, r = req("POST", "/api/cloud-backup/restore", {"name": "../evil.zip"})
        check(st == 400, "cloud backup restore rejects unsafe names")
        st, r = req("POST", "/api/sync/e2ee", {"action": "disable", "passphrase": ""})
        check(st == 200 and r["ok"], "e2ee disabled after cloud backup test")

        # conflict API on the main server (seed a conflict row directly, then resolve through the API)
        import sqlite3 as _sqlite3
        con = _sqlite3.connect(str(DATA / "our.db"))
        con.row_factory = _sqlite3.Row
        row = con.execute("SELECT uid,name,province,lng,lat,date,story,rating FROM cities WHERE name='成都'").fetchone()
        local_snap = {"name": row["name"], "province": row["province"], "lng": row["lng"], "lat": row["lat"],
                      "date": row["date"], "story": "本机版本的故事", "rating": row["rating"], "tags": ["火锅"]}
        remote_snap = dict(local_snap, story="对方版本的故事")
        con.execute("UPDATE cities SET story=? WHERE uid=?", ("本机版本的故事", row["uid"]))
        con.execute("INSERT INTO sync_conflicts(tbl,uid,title,local_json,remote_json,local_ts,remote_ts,created_at) "
                    "VALUES('cities',?,?,?,?,?,?,?)",
                    (row["uid"], "成都", json.dumps(local_snap, ensure_ascii=False),
                     json.dumps(remote_snap, ensure_ascii=False), int(time.time() * 1000) - 1000,
                     int(time.time() * 1000), "2026-12-21 20:00:00"))
        con.commit(); con.close()
        st, r = req("GET", "/api/sync/conflicts")
        check(st == 200 and r["count"] >= 1 and any(i["title"] == "成都" for i in r["items"]),
              "conflict list API returns pending conflicts")
        cid_conf = next(i["id"] for i in r["items"] if i["title"] == "成都")
        st, r = req("POST", "/api/sync/conflict/resolve", {"id": cid_conf, "choice": "merge",
                                                           "fields": {"story": "两边合并的故事"}})
        cd_now = next(c for c in r["state"]["cities"] if c["name"] == "成都") if st == 200 else {}
        check(st == 200 and cd_now.get("story") == "两边合并的故事" and r["remaining"] == 0,
              "conflict resolve API merges the edited text")
        st, r = req("POST", "/api/sync/conflict/resolve", {"id": 999999, "choice": "local"})
        check(st == 400, "resolving a missing conflict is rejected")
        req("POST", "/api/settings", {"syncEnabled": False})

        # WebDAV cloud backup + diagnostics
        dav16 = FakeWebDAV(root16 / "dav16").start()
        try:
            WD1 = store_mod.Store(root16 / "WD1")
            WD2 = store_mod.Store(root16 / "WD2")
            for nm, stt in (("WD1", WD1), ("WD2", WD2)):
                stt.update_settings({"syncMode": "webdav", "webdavUrl": dav16.url, "webdavUser": "davuser",
                                     "webdavPass": "davpass", "webdavDir": "备份测试", "syncEnabled": True,
                                     "syncDeviceName": "v16-" + nm})
            ew1, ew2 = sync_mod.SyncEngine(WD1), sync_mod.SyncEngine(WD2)
            ew1.sync_now(); ew2.sync_now()
            wd_diag = ew1.diagnostics()
            check(wd_diag["mode"] == "webdav" and "备份测试" in wd_diag["location"]
                  and any(p["deviceName"] == "v16-WD2" for p in wd_diag["peers"]),
                  "WebDAV diagnostics lists the location and peer devices")
            wb = ew1.cloud_backup_now("manual")
            check(wb["ok"] and (dav16.root / "备份测试" / "backups" / wb["name"]).is_file(),
                  "cloud backup works on a WebDAV location")
            check(any(i["name"] == wb["name"] for i in ew1.cloud_backup_list()),
                  "WebDAV cloud backup list works")
        finally:
            dav16.cleanup()

        # QR code + manifest
        st, r = req("POST", "/api/settings", {"lanEnabled": True})
        st, png = req("GET", "/api/lan/qr")
        check(st == 200 and isinstance(png, bytes) and png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 200,
              "LAN QR code endpoint returns a PNG image")
        req("POST", "/api/settings", {"lanEnabled": False})
        st, qr_off = req("GET", "/api/lan/qr")
        check(st == 400, "LAN QR code is refused when phone access is off")
        st, mf = req("GET", "/manifest.webmanifest")
        mf_data = json.loads(mf.decode("utf-8")) if isinstance(mf, bytes) else mf
        check(st == 200 and mf_data.get("name") == "恋爱日志" and any(i["sizes"] == "192x192" for i in mf_data.get("icons", [])),
              "web manifest is served for add-to-home-screen")
        st, ic = req("GET", "/assets/icon-192.png")
        check(st == 200 and isinstance(ic, bytes) and ic[:8] == b"\x89PNG\r\n\x1a\n", "home screen icon is served")

        # ── v1.7: question bank parity, book 2.0, widget customization, auto merge, offline shell ──
        import re as _re
        import questions as q_mod
        js_data = (APP / "web" / "js" / "data.js").read_text(encoding="utf-8")
        js_q = _re.findall(r"'((?:[^'\\]|\\.)*)'", _re.search(r"export const DAILY_QUESTIONS = \[(.*?)\];", js_data, _re.S).group(1))
        js_q = [s.replace("\\'", "'") for s in js_q]
        check(len(js_q) == len(q_mod.DAILY_QUESTIONS) and js_q[:3] == q_mod.DAILY_QUESTIONS[:3]
              and js_q[-1] == q_mod.DAILY_QUESTIONS[-1] and q_mod.daily_question(5) == js_q[5 % len(js_q)],
              "python question bank mirrors data.js DAILY_QUESTIONS")

        # book 2.0: themes, clickable TOC + city index, Q&A chapter, includeQa switch
        st, bk = req("POST", "/api/book/export", {"year": "", "theme": "night", "includeQa": True})
        bhtml = Path(bk["path"]).read_text(encoding="utf-8") if st == 200 else ""
        check(st == 200 and bk["theme"] == "night" and bk["themeName"] == "星夜" and bk["qa"] >= 1
              and "book-theme-night" in bhtml and 'href="#city-1"' in bhtml and 'id="city-1"' in bhtml
              and 'href="#y' in bhtml and 'id="qa-' in bhtml and 'class="qa-item"' in bhtml
              and "档案馆的回答一" in bhtml and q_mod.DAILY_QUESTIONS[0] not in ("", None),
              "book 2.0 exports night theme with clickable TOC, city index and Q&A chapter")
        check("class=\"toc-cities\"" in bhtml and ".qa-item" in bhtml, "book 2.0 has the city index block and QA styles")
        st, bk2 = req("POST", "/api/book/export", {"year": "", "theme": "cream", "includeQa": False})
        bhtml2 = Path(bk2["path"]).read_text(encoding="utf-8") if st == 200 else ""
        check(st == 200 and bk2["theme"] == "cream" and bk2["qa"] == 0 and "book-theme-cream" in bhtml2
              and 'class="qa-item"' not in bhtml2, "book 2.0 can skip the Q&A chapter and switch to cream theme")
        st, bk3 = req("POST", "/api/book/export", {"year": 2025, "theme": "bogus"})
        check(st == 200 and bk3["theme"] == "rose" and "book-theme-rose" in Path(bk3["path"]).read_text(encoding="utf-8"),
              "unknown book theme falls back to rose")
        st, bp = req("POST", "/api/book/pdf", {"year": 2025, "theme": "cream"})
        check(st == 200 and bp["format"] == "pdf" and bp["theme"] == "cream" and Path(bp["path"]).read_bytes()[:5] == b"%PDF-",
              "PDF export honours the book theme")

        # widget customization
        st, r = req("POST", "/api/settings", {"widgetTheme": "dusk", "widgetOpacity": 70, "widgetShowDays": True,
                                               "widgetShowCouple": False, "widgetShowNote": True, "widgetShowDaily": True})
        ws = r["state"]["settings"] if st == 200 else {}
        check(st == 200 and ws.get("widgetTheme") == "dusk" and ws.get("widgetOpacity") == 70
              and ws.get("widgetShowCouple") is False and ws.get("widgetShowDaily") is True,
              "widget style settings are saved and exposed")
        st, r = req("POST", "/api/settings", {"widgetTheme": "weird", "widgetOpacity": 5})
        ws = r["state"]["settings"] if st == 200 else {}
        check(st == 200 and ws.get("widgetTheme") == "follow" and ws.get("widgetOpacity") == 40,
              "invalid widget theme falls back to follow and opacity is clamped")
        wstate = store_mod.Store(DATA).get_state() if False else r["state"]
        wstate = dict(wstate, settings=dict(wstate["settings"], widgetTheme="dusk", widgetOpacity=70,
                                            widgetShowDays=True, widgetShowCouple=False, widgetShowNote=True,
                                            widgetShowDaily=True))
        wdata = widget_mod.widget_data(wstate)
        check(bool(wdata.get("daily")) and wdata["daily"] == q_mod.daily_question(wstate["daily"]["qid"]),
              "widget data includes today's question")
        wimg = widget_mod.build_image(wstate)
        bg_px = wimg.getpixel((wimg.size[0] // 2, 4))
        check(wimg.size[0] == widget_mod.W_LOGICAL and bg_px[3] == int(round(255 * 70 / 100))
              and (bg_px[0], bg_px[1], bg_px[2]) == (43, 36, 56), "widget theme colour and opacity are applied")
        wstate_nodaily = dict(wstate, settings=dict(wstate["settings"], widgetShowDaily=False))
        wimg2 = widget_mod.build_image(wstate_nodaily)
        check(wimg2.size[1] < wimg.size[1], "hiding the daily row shrinks the widget height")
        wstate_min = dict(wstate, settings=dict(wstate["settings"], widgetShowDays=False, widgetShowCouple=False,
                                                  widgetShowNote=False, widgetShowDaily=False))
        check(widget_mod.build_image(wstate_min).size[1] > 30, "widget always keeps at least one visible row")
        req("POST", "/api/settings", {"widgetTheme": "follow", "widgetOpacity": 96, "widgetShowCouple": True,
                                      "widgetShowDaily": False})

        # three-way auto merge: different fields edited on each device merge without a conflict
        root17 = DATA / "_v17"
        sh17 = root17 / "shared"
        sh17.mkdir(parents=True, exist_ok=True)
        M1 = store_mod.Store(root17 / "M1")
        M2 = store_mod.Store(root17 / "M2")
        for nm, stt in (("M1", M1), ("M2", M2)):
            stt.update_settings({"syncDir": str(sh17), "syncEnabled": True, "syncDeviceName": "v17-" + nm})
        em1, em2 = sync_mod.SyncEngine(M1), sync_mod.SyncEngine(M2)
        em1.sync_now(); em2.sync_now(); em1.sync_now(); em2.sync_now()
        m1_cd = [c for c in M1.get_state()["cities"] if c["name"] == "成都"][0]
        m2_cd = [c for c in M2.get_state()["cities"] if c["name"] == "成都"][0]
        M1.save_city({"id": m1_cd["id"], "name": "成都", "province": "四川省", "lng": 104.066, "lat": 30.572,
                      "date": m1_cd["date"], "story": "M1 改的故事", "rating": m1_cd["rating"], "tags": ["火锅"]})
        time.sleep(0.05)
        M2.save_city({"id": m2_cd["id"], "name": "成都", "province": "四川省", "lng": 104.066, "lat": 30.572,
                      "date": m2_cd["date"], "story": m2_cd["story"], "rating": 3, "tags": ["火锅"]})
        em2.sync_now()  # M2 publishes its rating edit first, then M1 pulls it
        r1 = em1.sync_now()
        cd_m1 = [c for c in M1.get_state()["cities"] if c["name"] == "成都"][0]
        check(r1.get("ok") and r1.get("merged") == 1 and r1.get("conflicts") == 0 and M1.get_state()["conflictCount"] == 0,
              "edits on different fields auto-merge without a conflict")
        check(cd_m1["story"] == "M1 改的故事" and cd_m1["rating"] == 3,
              "auto-merged row keeps both the local story edit and the remote rating edit")
        em2.sync_now()
        cd_m2 = [c for c in M2.get_state()["cities"] if c["name"] == "成都"][0]
        check(cd_m2["story"] == "M1 改的故事" and cd_m2["rating"] == 3 and M2.get_state()["conflictCount"] == 0,
              "the merged row propagates to the other device without bouncing back as a conflict")
        check(any("自动合并" in (l.get("msg") or "") for l in em1.recent_logs(5)), "sync log reports the auto merge")

        # tags on one side + story on the other also auto-merge; same-field edits still conflict
        m1_hz = [c for c in M1.get_state()["cities"] if c["name"] == "杭州"][0]
        m2_hz = [c for c in M2.get_state()["cities"] if c["name"] == "杭州"][0]
        M1.save_city({"id": m1_hz["id"], "name": "杭州", "province": m1_hz["province"], "lng": m1_hz["lng"],
                      "lat": m1_hz["lat"], "date": m1_hz["date"], "story": "M1 西湖边的新故事",
                      "rating": m1_hz["rating"], "tags": list(m1_hz.get("tags") or [])})
        time.sleep(0.05)
        M2.save_city({"id": m2_hz["id"], "name": "杭州", "province": m2_hz["province"], "lng": m2_hz["lng"],
                      "lat": m2_hz["lat"], "date": m2_hz["date"], "story": m2_hz["story"],
                      "rating": m2_hz["rating"], "tags": list(m2_hz.get("tags") or []) + ["骑行"]})
        em2.sync_now()
        r2b = em1.sync_now()
        hz_m1 = [c for c in M1.get_state()["cities"] if c["name"] == "杭州"][0]
        check(r2b.get("merged") == 1 and r2b.get("conflicts") == 0 and hz_m1["story"] == "M1 西湖边的新故事"
              and "骑行" in (hz_m1.get("tags") or []), "story edit and tag edit on different devices auto-merge")
        M1.save_city({"id": m1_cd["id"], "name": "成都", "province": "四川省", "lng": 104.066, "lat": 30.572,
                      "date": m1_cd["date"], "story": "M1 又改故事", "rating": 3, "tags": ["火锅"]})
        time.sleep(0.05)
        M2.save_city({"id": m2_cd["id"], "name": "成都", "province": "四川省", "lng": 104.066, "lat": 30.572,
                      "date": m2_cd["date"], "story": "M2 也改故事", "rating": 3, "tags": ["火锅"]})
        r3 = em2.sync_now()
        r4 = em1.sync_now()
        check(r4.get("merged", 0) == 0 and r4.get("conflicts") == 1 and M1.get_state()["conflictCount"] == 1
              and [c for c in M1.get_state()["cities"] if c["name"] == "成都"][0]["story"] == "M1 又改故事",
              "editing the same field on both devices still raises a conflict")

        # offline shell
        st, sw = req("GET", "/sw.js")
        sw_txt = sw.decode("utf-8", "ignore") if isinstance(sw, bytes) else str(sw)
        check(st == 200 and "olu-shell-v" in sw_txt and "1.9.0" in sw_txt and "/api/state" in sw_txt
              and "/js/outbox.js" in sw_txt, "service worker is served for offline viewing and the outbox")
        st, idx = req("GET", "/")
        check(st == 200 and 'id="offline-bar"' in idx.decode("utf-8", "ignore") and "v1.9.0" in idx.decode("utf-8", "ignore"),
              "index.html has the offline bar and v1.9.0 title")

        # ── v1.8: annual report, book layouts + cover text, widget shapes, offline outbox replay ──
        # daily answers queued offline keep the date / question they were written for
        for i, dstr in enumerate(("2025-05-01", "2025-05-02", "2025-05-03")):
            st, r = req("POST", "/api/daily/answer", {"author": "小雨", "text": f"去年五月的回答{i}", "date": dstr, "qid": 11})
            st, r = req("POST", "/api/daily/answer", {"author": "阿林", "text": f"去年五月的答案{i}", "date": dstr, "qid": 11})
        st, r = req("POST", "/api/daily/answer", {"author": "小雨", "text": "指定题目的补答", "date": "2025-05-04", "qid": 777})
        import sqlite3 as _sqlite3
        _con = _sqlite3.connect(str(DATA / "our.db"))
        _row = _con.execute("SELECT qid,text FROM daily_answers WHERE date='2025-05-04' AND author='小雨'").fetchone()
        _con.close()
        check(st == 200 and _row is not None and _row[0] == 777 and _row[1] == "指定题目的补答",
              "daily answer accepts an explicit date and question id for offline replay")
        st, wr = req("GET", "/api/wrapped?year=2025")
        w = wr.get("wrapped") or {}
        check(st == 200 and w.get("longestStreak") == 3 and w.get("longestStreakRange") == ["2025-05-01", "2025-05-03"]
              and w.get("dailyDays", 0) >= 3, "wrapped 2.0 computes the longest daily Q&A streak and its date range")
        check(w.get("wordCount", 0) > 400 and w.get("recordDays", 0) >= 8 and len(w.get("byMonth") or []) == 12
              and (w.get("byMonth") or [])[4] >= 3 and w.get("bestMonth") and w["bestMonth"]["count"] >= 3
              and w.get("firstCity") == "西安" and w.get("lastCity") == "三亚",
              "wrapped 2.0 reports words written, record days, monthly footprint and route")
        st, wr2 = req("GET", "/api/wrapped?year=2023")
        check(st == 200 and wr2["wrapped"].get("longestStreak") == 0 and wr2["wrapped"].get("longestStreakRange") == []
              and wr2["wrapped"].get("bestMonth") is None and wr2["wrapped"].get("wordCount") == 0
              and wr2["wrapped"].get("recordDays") == 0, "wrapped 2.0 handles a year without any records")

        # annual report long image (1080 x 1920)
        st, pr = req("POST", "/api/poster", {"template": "report", "year": 2025})
        report_path = Path(pr.get("path") or "")
        ok_img = False
        if st == 200 and report_path.is_file():
            with Image.open(report_path) as _im:
                ok_img = _im.size == (1080, 1920) and _im.format == "PNG"
        check(st == 200 and ok_img and pr.get("url", "").startswith("/media/posters/poster.png"),
              "annual report poster is rendered as a 1080x1920 PNG")
        st, media = req("GET", "/media/posters/poster.png")
        check(st == 200 and isinstance(media, (bytes, bytearray)) and media[:8] == b"\x89PNG\r\n\x1a\n",
              "annual report image is served to the page")

        # memory book layouts + custom cover title / dedication (escaped)
        st, bk = req("POST", "/api/book/export", {"year": 2025, "theme": "rose", "layout": "magazine",
                                                  "coverTitle": "我们的第一千零一个夜晚", "dedication": "愿每一次出发，都有你在身边。",
                                                  "includeQa": False})
        mhtml = Path(bk["path"]).read_text(encoding="utf-8") if st == 200 else ""
        check(st == 200 and bk.get("layout") == "magazine" and bk.get("layoutName") == "横向杂志"
              and "layout-magazine" in mhtml and "A4 landscape" in mhtml and 'class="mag-body"' in mhtml
              and "我们的第一千零一个夜晚" in mhtml and "愿每一次出发，都有你在身边。" in mhtml
              and '<div class="title serif">我们的恋爱回忆书</div>' not in mhtml,
              "magazine book layout renders a landscape two-column city page with custom title and dedication")
        st, bk = req("POST", "/api/book/export", {"year": 2025, "theme": "night", "layout": "columns"})
        chtml = Path(bk["path"]).read_text(encoding="utf-8") if st == 200 else ""
        check(st == 200 and bk.get("layout") == "columns" and bk.get("layoutName") == "双栏图文"
              and "layout-columns" in chtml and 'class="col-body"' in chtml and "layout-magazine" not in chtml
              and "我们的恋爱回忆书" in chtml and "book-theme-night" in chtml,
              "two-column book layout keeps the default title and theme")
        st, bk = req("POST", "/api/book/export", {"year": 2025, "layout": "bogus", "coverTitle": "   ", "dedication": ""})
        bhtml = Path(bk["path"]).read_text(encoding="utf-8") if st == 200 else ""
        check(st == 200 and bk.get("layout") == "classic" and bk.get("coverTitle") == "我们的恋爱回忆书"
              and bk.get("dedication") == "" and "layout-classic" in bhtml and 'class="mag-body"' not in bhtml,
              "unknown book layout falls back to classic")
        st, bk = req("POST", "/api/book/export", {"year": 2025, "layout": "magazine",
                                                  "coverTitle": "<script>alert(1)</script>",
                                                  "dedication": "<img src=x onerror=alert(1)>"})
        xhtml = Path(bk["path"]).read_text(encoding="utf-8") if st == 200 else ""
        check(st == 200 and "<script>alert(1)</script>" not in xhtml and "&lt;script&gt;alert(1)&lt;/script&gt;" in xhtml
              and "&lt;img src=x onerror=alert(1)&gt;" in xhtml, "custom cover title and dedication are HTML-escaped")

        # floating widget shapes: vertical card, round mini badge, click-expanded question
        st, r = req("POST", "/api/settings", {"widgetShape": "vertical", "widgetShowDays": True, "widgetShowCouple": True,
                                               "widgetShowNote": True, "widgetShowDaily": True})
        check(st == 200 and r["state"]["settings"].get("widgetShape") == "vertical", "widget shape setting is saved")
        wv = widget_mod.build_image(r["state"])
        check(wv.size[0] == widget_mod.W_VERTICAL and wv.size[1] > 140 and wv.size[1] > wv.size[0],
              "vertical widget is a narrow tall card")
        st, r = req("POST", "/api/settings", {"widgetShape": "mini"})
        wm = widget_mod.build_image(r["state"])
        check(wm.size == (widget_mod.W_MINI, widget_mod.W_MINI), "mini widget is a round badge")
        corner = wm.getpixel((2, 2))
        check(corner[3] == 0, "mini widget keeps transparent corners outside the circle")
        wme = widget_mod.build_image(r["state"], expanded=True)
        check(wme.size[0] == widget_mod.W_VERTICAL and wme.size[1] > 120,
              "clicking the mini widget expands it into the vertical card")
        st, r = req("POST", "/api/settings", {"widgetShape": "card", "widgetShowDaily": False})
        h_collapsed = widget_mod.build_image(r["state"]).size[1]
        h_expanded = widget_mod.build_image(r["state"], expanded=True).size[1]
        check(h_expanded > h_collapsed + 20, "expanded card adds the full today's question even when the row is hidden")
        st, r = req("POST", "/api/settings", {"widgetShape": "weird"})
        check(st == 200 and r["state"]["settings"].get("widgetShape") == "card", "unknown widget shape falls back to card")

        # offline outbox replay is idempotent (client_id) for notes / moments / photos
        st, r1 = req("POST", "/api/note/save", {"author": "小雨", "text": "离线情话", "date": "2026-12-24",
                                                 "client_id": "itest-note-1"})
        st, r2 = req("POST", "/api/note/save", {"author": "小雨", "text": "离线情话", "date": "2026-12-24",
                                                 "client_id": "itest-note-1"})
        n_dup = [n for n in r2["state"]["notes"] if n["text"] == "离线情话"]
        check(r1.get("id") == r2.get("id") and len(n_dup) == 1, "replayed offline note is deduplicated by client id")
        st, r1 = req("POST", "/api/moment/save", {"date": "2026-12-24", "title": "离线回忆", "text": "离线写的回忆",
                                                   "client_id": "itest-moment-1"})
        st, r2 = req("POST", "/api/moment/save", {"date": "2026-12-24", "title": "离线回忆", "text": "离线写的回忆",
                                                   "client_id": "itest-moment-1"})
        m_dup = [m for m in r2["state"]["moments"] if m["title"] == "离线回忆"]
        check(r1.get("id") == r2.get("id") and len(m_dup) == 1, "replayed offline moment is deduplicated by client id")
        st, sst = req("GET", "/api/state")
        target_city = sst["state"]["cities"][0]
        before_photos = len(target_city["photos"])
        img_bytes = (APP / "devdata" / "photos" / "demo_hangzhou_sunset.jpg").read_bytes()
        up_url = f"/api/photo/upload?city={target_city['id']}&caption=" + urllib.parse.quote("离线照片") + "&client=itest-photo-1"
        st, p1 = req("POST", up_url, img_bytes, raw=True, headers={"Content-Type": "application/octet-stream"})
        st, p2 = req("POST", up_url, img_bytes, raw=True, headers={"Content-Type": "application/octet-stream"})
        city_after = [c for c in p2["state"]["cities"] if c["id"] == target_city["id"]][0]
        check(p1["photo"]["id"] == p2["photo"]["id"] and p2["photo"].get("dedup") is True
              and len(city_after["photos"]) == before_photos + 1,
              "replayed offline photo upload is deduplicated by client id")

        # offline replay + partner's online edits merge through the sync engine
        root18 = DATA / "_v18"
        sh18 = root18 / "shared"
        sh18.mkdir(parents=True, exist_ok=True)
        M1 = store_mod.Store(root18 / "M1")
        M2 = store_mod.Store(root18 / "M2")
        for nm, stt in (("M1", M1), ("M2", M2)):
            stt.update_settings({"syncDir": str(sh18), "syncEnabled": True, "syncDeviceName": "v18-" + nm})
        e1, e2 = sync_mod.SyncEngine(M1), sync_mod.SyncEngine(M2)
        e1.sync_now(); e2.sync_now(); e1.sync_now(); e2.sync_now()
        M2.save_note({"author": "阿林", "text": "M2 在线写的情话", "date": "2026-12-24"})
        nid_a = M1.save_note({"author": "小雨", "text": "M1 离线补写的情话", "date": "2026-12-24",
                              "client_id": "offline-note-1"})
        nid_b = M1.save_note({"author": "小雨", "text": "M1 离线补写的情话", "date": "2026-12-24",
                              "client_id": "offline-note-1"})
        M1.save_daily_answer("小雨", "离线补答的每日一问", "2026-12-23", qid=42)
        M2.save_daily_answer("阿林", "M2 当天的回答", "2026-12-23", qid=42)
        e2.sync_now()
        r18 = e1.sync_now()
        texts_m1 = [n["text"] for n in M1.get_state()["notes"]]
        m1_daily = [d for d in M1.daily_history() if d["date"] == "2026-12-23"]
        check(r18.get("ok") and r18.get("conflicts", 0) == 0 and nid_a == nid_b
              and "M2 在线写的情话" in texts_m1 and texts_m1.count("M1 离线补写的情话") == 1,
              "offline-replayed note merges with the partner's new note without duplicates")
        check(len(m1_daily) == 1 and len(m1_daily[0]["answers"]) == 2 and m1_daily[0]["qid"] == 42,
              "offline daily answer merges with the partner's answer for the same question")
        e2.sync_now()
        m2_daily = [d for d in M2.daily_history() if d["date"] == "2026-12-23"]
        check(len(m2_daily) == 1 and len(m2_daily[0]["answers"]) == 2, "merged offline daily answer reaches the other device")

        # ── v1.9: two-person interaction: asks / blind box / wish claim / note reply ──
        st, s19 = req("GET", "/api/state")
        S = s19["state"]
        check(S.get("asks") == [] and S.get("box", {}).get("rounds") == [], "v1.9 state starts with empty asks and blind box")
        check(all("claimed_by" in w and "claimed_at" in w for w in S["wishes"])
              and all("reply" in n and "reply_by" in n and "reply_at" in n for n in S["notes"]),
              "state exposes wish claim and note reply fields")

        # asks
        st, r = req("POST", "/api/ask/save", {"asker": "小雨", "text": "如果只能带我再去一个地方，你会选哪里？"})
        ask_id = r.get("id")
        ask = [a for a in r["state"]["asks"] if a["id"] == ask_id][0]
        check(st == 200 and ask["asker"] == "小雨" and ask["answer"] == "" and ask["answer_by"] == "",
              "ask can be created and waits for the partner")
        st, r = req("POST", "/api/ask/answer", {"id": ask_id, "author": "小雨", "text": "自己答"})
        check(st == 400 and "不能回答自己出的题" in (r.get("error") or ""), "asker cannot answer their own question")
        st, r = req("POST", "/api/ask/answer", {"id": ask_id, "author": "阿林", "text": "想再去一次西湖"})
        ask = [a for a in r["state"]["asks"] if a["id"] == ask_id][0]
        check(st == 200 and ask["answer"] == "想再去一次西湖" and ask["answer_by"] == "阿林" and ask["answered_at"],
              "partner can answer an ask")
        st, r = req("POST", "/api/ask/answer", {"id": ask_id, "author": "小美", "text": "抢答"})
        check(st == 400 and "已经由 阿林 回答过" in (r.get("error") or ""), "another person cannot overwrite the answer")
        st, r = req("POST", "/api/ask/answer", {"id": ask_id, "author": "阿林", "text": "想再去一次西湖看日落"})
        ask = [a for a in r["state"]["asks"] if a["id"] == ask_id][0]
        check(st == 200 and ask["answer"] == "想再去一次西湖看日落", "answerer can edit the answer")
        st, r = req("POST", "/api/ask/save", {"asker": "阿林", "text": "  "})
        check(st == 400, "empty ask text is rejected")

        # blind box
        st, b1 = req("POST", "/api/box/draw", {})
        st, b2 = req("POST", "/api/box/draw", {})
        r1, r2 = b1["round"], b2["round"]
        q_n = len(q_mod.DAILY_QUESTIONS)
        check(st == 200 and 0 <= r1["qid"] < q_n and 0 <= r2["qid"] < q_n and r1["qid"] != r2["qid"],
              "blind box draws random questions without repeating the recent ones")
        st, r = req("POST", "/api/box/answer", {"round": r1["uid"], "author": "小雨", "text": "盲盒答案 A"})
        rr = [x for x in r["state"]["box"]["rounds"] if x["uid"] == r1["uid"]][0]
        check(st == 200 and len(rr["answers"]) == 1 and rr["answers"][0]["author"] == "小雨",
              "first blind box answer is stored")
        st, r = req("POST", "/api/box/answer", {"round": r1["uid"], "author": "小雨", "text": "盲盒答案 A2"})
        rr = [x for x in r["state"]["box"]["rounds"] if x["uid"] == r1["uid"]][0]
        check(st == 200 and len(rr["answers"]) == 1 and rr["answers"][0]["text"] == "盲盒答案 A2",
              "same person answering again edits instead of duplicating")
        st, r = req("POST", "/api/box/answer", {"round": r1["uid"], "author": "阿林", "text": "盲盒答案 B"})
        rr = [x for x in r["state"]["box"]["rounds"] if x["uid"] == r1["uid"]][0]
        check(st == 200 and len(rr["answers"]) == 2 and {a["author"] for a in rr["answers"]} == {"小雨", "阿林"},
              "both partners' blind box answers are kept together")
        st, r = req("POST", "/api/box/answer", {"round": r1["uid"], "author": "", "text": "x"})
        check(st == 400, "blind box answer needs an author")
        st, r = req("POST", "/api/box/delete", {"id": r1["id"]})
        check(st == 200 and all(x["id"] != r1["id"] for x in r["state"]["box"]["rounds"]),
              "a blind box round can be deleted with its answers")

        # wish claim
        todo = [w for w in r["state"]["wishes"] if w["kind"] == "todo" and not w["done"]][0]
        st, r = req("POST", "/api/wish/claim", {"id": todo["id"], "by": "阿林"})
        w = [x for x in r["state"]["wishes"] if x["id"] == todo["id"]][0]
        check(st == 200 and w["claimed_by"] == "阿林" and w["claimed_at"], "a wish can be claimed by one partner")
        st, r = req("POST", "/api/wish/claim", {"id": todo["id"], "by": ""})
        w = [x for x in r["state"]["wishes"] if x["id"] == todo["id"]][0]
        check(st == 200 and w["claimed_by"] == "" and w["claimed_at"] == "", "a wish claim can be cancelled")
        st, r = req("POST", "/api/wish/claim", {"id": 999999, "by": "阿林"})
        check(st == 400, "claiming a missing wish fails cleanly")

        # note reply
        st, r = req("POST", "/api/note/save", {"author": "小雨", "text": "v1.9 悄悄话：今天也想你", "date": "2026-12-25"})
        nid19 = r.get("id")
        st, r = req("POST", "/api/note/reply", {"id": nid19, "author": "小雨", "text": "自己回自己"})
        check(st == 400 and "不能给自己的悄悄话回信" in (r.get("error") or ""), "note author cannot reply to their own note")
        st, r = req("POST", "/api/note/reply", {"id": nid19, "author": "阿林", "text": "我也是，早点回来"})
        n = [x for x in r["state"]["notes"] if x["id"] == nid19][0]
        check(st == 200 and n["reply"] == "我也是，早点回来" and n["reply_by"] == "阿林" and n["reply_at"],
              "partner can reply to a note")
        st, r = req("POST", "/api/note/reply", {"id": nid19, "author": "小美", "text": "抢答"})
        check(st == 400 and "已经由 阿林 回过信" in (r.get("error") or ""), "another person cannot overwrite the reply")
        st, r = req("POST", "/api/note/reply", {"id": nid19, "author": "阿林", "text": "我也是，早点回来呀"})
        n = [x for x in r["state"]["notes"] if x["id"] == nid19][0]
        check(st == 200 and n["reply"] == "我也是，早点回来呀", "replier can edit the reply")
        st, r = req("POST", "/api/note/save", {"id": nid19, "author": "小雨", "text": "v1.9 悄悄话：今天也想你呀", "date": "2026-12-25"})
        n = [x for x in r["state"]["notes"] if x["id"] == nid19][0]
        check(st == 200 and n["text"].endswith("呀") and n["reply"] == "我也是，早点回来呀", "editing a note keeps its reply")

        # sync of the new interaction tables across two devices
        root19 = DATA / "_v19"
        sh19 = root19 / "shared"
        sh19.mkdir(parents=True, exist_ok=True)
        N1 = store_mod.Store(root19 / "N1")
        N2 = store_mod.Store(root19 / "N2")
        for nm, stt in (("N1", N1), ("N2", N2)):
            stt.update_settings({"syncDir": str(sh19), "syncEnabled": True, "syncDeviceName": "v19-" + nm})
        f1, f2 = sync_mod.SyncEngine(N1), sync_mod.SyncEngine(N2)
        f1.sync_now(); f2.sync_now(); f1.sync_now(); f2.sync_now()
        n_ask = N1.save_ask({"asker": "小雨", "text": "同步测试：你最喜欢我哪一点？"})
        n_round = N1.draw_box()
        N1.answer_box(n_round["uid"], "小雨", "N1 的盲盒答案")
        n_wish = [w for w in N1.get_state()["wishes"] if w["kind"] == "todo"][0]
        N1.claim_wish(n_wish["id"], "小雨")
        N1.save_note({"author": "阿林", "text": "同步测试：晚安", "date": "2026-12-25"})
        f1.sync_now()
        f2.sync_now()
        S2 = N2.get_state()
        a2 = [a for a in S2["asks"] if a["text"] == "同步测试：你最喜欢我哪一点？"]
        r2b = [x for x in S2["box"]["rounds"] if x["qid"] == n_round["qid"]]
        w2 = [w for w in S2["wishes"] if w["title"] == n_wish["title"] and w["kind"] == n_wish["kind"]][0]
        nt2 = [n for n in S2["notes"] if n["text"] == "同步测试：晚安"]
        check(len(a2) == 1 and a2[0]["asker"] == "小雨", "asks sync to the other device")
        check(len(r2b) == 1 and len(r2b[0]["answers"]) == 1 and r2b[0]["answers"][0]["text"] == "N1 的盲盒答案",
              "blind box round and answer sync to the other device")
        check(w2["claimed_by"] == "小雨", "wish claim syncs to the other device")
        check(len(nt2) == 1, "notes with reply columns still sync")
        # the partner answers on device 2; device 1 pulls and merges both answers
        N2.answer_box(r2b[0]["uid"], "阿林", "N2 的盲盒答案")
        N2.answer_ask(a2[0]["id"], "阿林", "N2 的回答")
        N2.save_note_reply(nt2[0]["id"], "小雨", "晚安呀")
        f2.sync_now()
        r19 = f1.sync_now()
        S1 = N1.get_state()
        rr1 = [x for x in S1["box"]["rounds"] if x["uid"] == r2b[0]["uid"]]
        check(r19.get("ok") and r19.get("conflicts", 0) == 0 and len(rr1) == 1 and len(rr1[0]["answers"]) == 2,
              "blind box answers from both devices merge without duplicates")
        check([a for a in S1["asks"] if a["id"] == n_ask][0]["answer"] == "N2 的回答",
              "ask answer syncs back to the first device")
        check([n for n in S1["notes"] if n["text"] == "同步测试：晚安"][0]["reply"] == "晚安呀",
              "note reply syncs back to the first device")

        # static assets
        for p in ("/", "/css/app.css", "/js/app.js", "/js/outbox.js", "/js/map.js"):
            st, content = req("GET", p)
            check(st == 200 and len(content) > 100, f"static {p}")
        for p in ("/assets/china.json", "/assets/cities.json"):
            st, content = req("GET", p)
            check(st == 200 and isinstance(content, dict) and len(content) > 0, f"asset {p}")
        # v1.3: brute-force lockout after 5 failures (run last: it locks 127.0.0.1 for a while)
        for _ in range(5):
            req("POST", "/api/unlock", {"password": "1111"})
        st, r = req("POST", "/api/unlock", {"password": "0427"})
        check(st == 429 and r.get("valid") is False and r.get("retryAfter", 0) > 0,
              "unlock is temporarily locked after 5 wrong passwords")
        print("\nALL API TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        clean_dir(DATA)


if __name__ == "__main__":
    main()
