# -*- coding: utf-8 -*-
"""SQLite data layer for 恋爱日志."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import math
import os
import random
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from PIL import Image, ImageOps

try:  # optional: iPhone HEIC / HEIF photos
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:  # pragma: no cover - optional dependency
    pass

import demo
import lunar as lunar_mod
import questions as questions_mod

VERSION = "1.9.0"
APP_TITLE = "恋爱日志"
DATA_FOLDER_NAME = "OurLittleUniverse"
MAX_UPLOAD_BYTES = 40 * 1024 * 1024
BACKUP_KEEP = 7
PBKDF2_ITER = 200_000
PHOTO_MAX_SIDE = 2560          # longest side kept when re-encoding uploads
PHOTO_JPEG_QUALITY = 88        # re-encode quality (also strips EXIF / GPS)

# tables that take part in two-device sync (uid / updated_at / tombstones)
SYNC_TABLES = ("cities", "photos", "memories", "anniversaries", "wishes",
               "notes", "moments", "daily_answers", "plans",
               "asks", "box_rounds", "box_answers")
# settings keys shared by both people (theme / password / notify stay device-local)
# daily_skip_* keep both devices on the same daily question after "换一题"
SYNC_SETTING_KEYS = ("recipient", "sender", "start_date", "pet_name",
                     "daily_skip_date", "daily_skip_n")

# user-editable columns compared when both devices changed the same row (v1.6)
CONFLICT_COLS = {
    "cities": ["name", "province", "lng", "lat", "date", "story", "rating"],
    "memories": ["date", "text"],
    "anniversaries": ["title", "date", "yearly", "lunar", "lunar_month", "lunar_day"],
    "wishes": ["kind", "title", "province", "lng", "lat", "done", "done_date", "claimed_by", "claimed_at"],
    "notes": ["author", "text", "date", "reply", "reply_by", "reply_at"],
    "moments": ["date", "title", "text", "source", "ref_uid"],
    "plans": ["title", "date", "time", "place", "note", "done", "done_date"],
    "daily_answers": ["text"],
    "asks": ["asker", "text", "answer", "answer_by", "answered_at"],
}
CONFLICT_LABELS = {
    "name": "名称", "province": "省份", "lng": "经度", "lat": "纬度", "date": "日期", "story": "故事",
    "rating": "心动指数", "text": "内容", "title": "标题", "author": "作者", "time": "时间",
    "place": "地点", "note": "备注", "done": "完成", "done_date": "完成日期", "yearly": "每年重复",
    "kind": "类型", "lunar": "农历", "lunar_month": "农历月", "lunar_day": "农历日", "source": "来源",
    "ref_uid": "关联编号", "claimed_by": "认领人", "claimed_at": "认领时间",
    "reply": "回信", "reply_by": "回信人", "reply_at": "回信时间",
    "asker": "出题人", "answer": "回答", "answer_by": "回答人", "answered_at": "回答时间",
}


def _now_ms() -> int:
    return int(time.time() * 1000)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITER)
    return f"pbkdf2_sha256${PBKDF2_ITER}${salt.hex()}${dk.hex()}"


def check_password_hash(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_hex, hash_hex = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS cities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  province TEXT DEFAULT '',
  lng REAL, lat REAL,
  date TEXT DEFAULT '',
  story TEXT DEFAULT '',
  rating INTEGER DEFAULT 5,
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS photos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  city_id INTEGER NOT NULL,
  filename TEXT NOT NULL,
  thumb TEXT NOT NULL,
  caption TEXT DEFAULT '',
  taken_date TEXT DEFAULT '',
  sort INTEGER DEFAULT 0,
  is_cover INTEGER DEFAULT 0,
  created_at TEXT DEFAULT '',
  client_id TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS memories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  city_id INTEGER NOT NULL,
  date TEXT DEFAULT '',
  text TEXT DEFAULT '',
  sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tags (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS city_tags (city_id INTEGER, tag_id INTEGER, PRIMARY KEY (city_id, tag_id));
CREATE TABLE IF NOT EXISTS anniversaries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  date TEXT NOT NULL,
  yearly INTEGER DEFAULT 1,
  lunar INTEGER DEFAULT 0,
  lunar_month INTEGER DEFAULT 0,
  lunar_day INTEGER DEFAULT 0,
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS wishes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT DEFAULT 'todo',
  title TEXT NOT NULL,
  province TEXT DEFAULT '',
  lng REAL, lat REAL,
  done INTEGER DEFAULT 0,
  done_date TEXT DEFAULT '',
  claimed_by TEXT DEFAULT '',
  claimed_at TEXT DEFAULT '',
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  author TEXT DEFAULT '',
  text TEXT NOT NULL,
  date TEXT DEFAULT '',
  city_id INTEGER,
  created_at TEXT DEFAULT '',
  client_id TEXT DEFAULT '',
  reply TEXT DEFAULT '',
  reply_by TEXT DEFAULT '',
  reply_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS moments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date TEXT DEFAULT '',
  title TEXT DEFAULT '',
  text TEXT DEFAULT '',
  city_id INTEGER,
  photo_id INTEGER,
  source TEXT DEFAULT 'manual',
  ref_id INTEGER,
  ref_uid TEXT DEFAULT '',
  created_at TEXT DEFAULT '',
  client_id TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS daily_answers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date TEXT NOT NULL,
  qid INTEGER NOT NULL,
  author TEXT DEFAULT '',
  text TEXT NOT NULL,
  created_at TEXT DEFAULT '',
  UNIQUE(date, qid, author)
);
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  date TEXT NOT NULL,
  time TEXT DEFAULT '',
  place TEXT DEFAULT '',
  city_id INTEGER,
  note TEXT DEFAULT '',
  done INTEGER DEFAULT 0,
  done_date TEXT DEFAULT '',
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS asks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  asker TEXT DEFAULT '',
  text TEXT NOT NULL,
  answer TEXT DEFAULT '',
  answer_by TEXT DEFAULT '',
  answered_at TEXT DEFAULT '',
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS box_rounds (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  qid INTEGER NOT NULL,
  date TEXT DEFAULT '',
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS box_answers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  round_uid TEXT NOT NULL,
  author TEXT DEFAULT '',
  text TEXT NOT NULL,
  created_at TEXT DEFAULT '',
  UNIQUE(round_uid, author)
);
CREATE TABLE IF NOT EXISTS trash (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  title TEXT DEFAULT '',
  subtitle TEXT DEFAULT '',
  payload TEXT DEFAULT '{}',
  files TEXT DEFAULT '[]',
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sync_conflicts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tbl TEXT NOT NULL,
  uid TEXT NOT NULL,
  title TEXT DEFAULT '',
  local_json TEXT DEFAULT '{}',
  remote_json TEXT DEFAULT '{}',
  local_ts INTEGER DEFAULT 0,
  remote_ts INTEGER DEFAULT 0,
  created_at TEXT DEFAULT '',
  UNIQUE(tbl, uid)
);
CREATE TABLE IF NOT EXISTS sync_base (
  tbl TEXT NOT NULL,
  uid TEXT NOT NULL,
  base_json TEXT DEFAULT '{}',
  updated_at INTEGER DEFAULT 0,
  PRIMARY KEY (tbl, uid)
);
"""

DEFAULT_SETTINGS = {
    "recipient": "小雨",
    "sender": "阿林",
    "start_date": "2024-04-27",
    "password_enabled": "1",
    "password": "0427",
    "theme": "rose",
    "pet_name": "团子",
    "pet_happiness": "82",
    "pet_last_fed": "",
    "pet_pats": "0",
    "reminders_enabled": "1",
    "notify_enabled": "1",
    "notify_time": "20:00",
    "auto_start": "0",
    "sync_enabled": "0",
    "sync_dir": "",
    "sync_mode": "folder",
    "sync_device_name": "",
    "sync_device_id": "",
    "sync_last_at": "",
    "sync_last_summary": "",
    "sync_e2ee_pass": "",
    "sync_e2ee_known": "0",
    "webdav_url": "",
    "webdav_user": "",
    "webdav_pass": "",
    "webdav_dir": "恋爱日志",
    "webdav_insecure": "0",
    "cloud_backup_enabled": "0",
    "cloud_backup_last_at": "",
    "cloud_backup_last_name": "",
    "sync_last_ok_at": "0",
    "lan_enabled": "0",
    "device_person": "",
    "widget_enabled": "0",
    "widget_theme": "follow",
    "widget_opacity": "96",
    "widget_show_days": "1",
    "widget_show_couple": "1",
    "widget_show_note": "1",
    "widget_show_daily": "0",
    "widget_shape": "card",
    "notify_otd_seen": "",
}

CHINA_PROVINCES = {
    "北京市", "天津市", "河北省", "山西省", "内蒙古自治区", "辽宁省", "吉林省", "黑龙江省",
    "上海市", "江苏省", "浙江省", "安徽省", "福建省", "江西省", "山东省", "河南省", "湖北省",
    "湖南省", "广东省", "广西壮族自治区", "海南省", "重庆市", "四川省", "贵州省", "云南省",
    "西藏自治区", "陕西省", "甘肃省", "青海省", "宁夏回族自治区", "新疆维吾尔自治区",
    "香港特别行政区", "澳门特别行政区", "台湾省",
}


def country_of(province) -> str:
    """Country name for a stored province string (china provinces or '国家 · 州/省')."""
    p = (province or "").strip()
    if not p:
        return ""
    if p in CHINA_PROVINCES:
        return "中国"
    return p.split(" · ")[0].strip() or p


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return date.today().isoformat()


def haversine_km(a, b):
    lng1, lat1 = a
    lng2, lat2 = b
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def resolve_data_dir() -> Path:
    env = os.environ.get("OUR_UNIVERSE_DATA", "").strip()
    if env:
        base = Path(env)
    elif getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        portable = exe_dir / "data"
        base = portable if portable.exists() else Path(os.environ.get("APPDATA", str(Path.home()))) / DATA_FOLDER_NAME
    else:
        base = Path(os.environ.get("APPDATA", str(Path.home()))) / DATA_FOLDER_NAME
    base.mkdir(parents=True, exist_ok=True)
    for sub in ("photos", "thumbs", "backups", "posters"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base


class Store:
    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else resolve_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("photos", "thumbs", "backups", "posters", "trash"):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "our.db"
        self.state_extra = None  # optional callable set by the HTTP server (lan info)
        self._init_db()
        if not self._get_setting("recipient"):
            self._seed()
        self._migrate_password()
        self._ensure_sync_identity()
        self._schedule_auto_backup()

    # ── low level ────────────────────────────────────────────
    def conn(self):
        con = sqlite3.connect(str(self.db_path), timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=OFF")
        return con

    def _init_db(self):
        with self.conn() as con:
            con.executescript(SCHEMA)
            self._migrate_sync(con)
            self._migrate_v18(con)
            self._migrate_v19(con)

    # ── v1.9 two-person interaction columns ──────────────────
    def _migrate_v19(self, con):
        """Wish claiming (wishes.claimed_by/claimed_at) and note replies (notes.reply*)."""
        for tbl, cols in (("wishes", (("claimed_by", "TEXT DEFAULT ''"), ("claimed_at", "TEXT DEFAULT ''"))),
                          ("notes", (("reply", "TEXT DEFAULT ''"), ("reply_by", "TEXT DEFAULT ''"),
                                     ("reply_at", "TEXT DEFAULT ''")))):
            have = {r["name"] for r in con.execute(f"PRAGMA table_info({tbl})")}
            for col, ddl in cols:
                if col not in have:
                    con.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {ddl}")

    # ── v1.8 offline outbox idempotency ──────────────────────
    def _migrate_v18(self, con):
        """Add client_id columns used to dedupe writes replayed from the offline outbox."""
        for tbl in ("photos", "notes", "moments"):
            cols = {r["name"] for r in con.execute(f"PRAGMA table_info({tbl})")}
            if "client_id" not in cols:
                con.execute(f"ALTER TABLE {tbl} ADD COLUMN client_id TEXT DEFAULT ''")
            con.execute(f"CREATE INDEX IF NOT EXISTS ix_{tbl}_client ON {tbl}(client_id)")

    # ── v1.2 sync metadata ───────────────────────────────────
    def _migrate_sync(self, con):
        """Add uid / updated_at columns, tombstones and triggers for two-device sync."""
        con.execute(
            "CREATE TABLE IF NOT EXISTS sync_tombstones ("
            "tbl TEXT NOT NULL, uid TEXT NOT NULL, deleted_at INTEGER NOT NULL, PRIMARY KEY (tbl, uid))")
        con.execute(
            "CREATE TABLE IF NOT EXISTS settings_sync (key TEXT PRIMARY KEY, updated_at INTEGER NOT NULL DEFAULT 0)")
        con.execute(
            "CREATE TABLE IF NOT EXISTS sync_base (tbl TEXT NOT NULL, uid TEXT NOT NULL, "
            "base_json TEXT DEFAULT '{}', updated_at INTEGER DEFAULT 0, PRIMARY KEY (tbl, uid))")
        now_ms = "CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)"
        for tbl in SYNC_TABLES:
            cols = {r["name"] for r in con.execute(f"PRAGMA table_info({tbl})")}
            if "uid" not in cols:
                con.execute(f"ALTER TABLE {tbl} ADD COLUMN uid TEXT DEFAULT ''")
            if "updated_at" not in cols:
                con.execute(f"ALTER TABLE {tbl} ADD COLUMN updated_at INTEGER DEFAULT 0")
            self._backfill_uids(con, tbl)
            con.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS ux_{tbl}_uid ON {tbl}(uid)")
            con.execute(f"CREATE INDEX IF NOT EXISTS ix_{tbl}_updated ON {tbl}(updated_at)")
            con.execute(
                f"CREATE TRIGGER IF NOT EXISTS trg_{tbl}_ai AFTER INSERT ON {tbl} "
                f"WHEN NEW.uid IS NULL OR NEW.uid = '' OR NEW.updated_at IS NULL OR NEW.updated_at = 0 "
                f"BEGIN "
                f"UPDATE {tbl} SET "
                f"uid = CASE WHEN NEW.uid IS NULL OR NEW.uid = '' THEN lower(hex(randomblob(16))) ELSE NEW.uid END, "
                f"updated_at = {now_ms} WHERE id = NEW.id; END")
            con.execute(
                f"CREATE TRIGGER IF NOT EXISTS trg_{tbl}_au AFTER UPDATE ON {tbl} "
                f"WHEN NEW.uid IS NULL OR NEW.uid = '' OR NEW.updated_at IS NULL OR NEW.updated_at = OLD.updated_at "
                f"BEGIN "
                f"UPDATE {tbl} SET "
                f"uid = CASE WHEN NEW.uid IS NULL OR NEW.uid = '' THEN lower(hex(randomblob(16))) ELSE NEW.uid END, "
                f"updated_at = CASE WHEN NEW.updated_at IS NULL OR NEW.updated_at = OLD.updated_at "
                f"THEN {now_ms} ELSE NEW.updated_at END WHERE id = NEW.id; END")
            con.execute(
                f"CREATE TRIGGER IF NOT EXISTS trg_{tbl}_ad AFTER DELETE ON {tbl} "
                f"WHEN OLD.uid IS NOT NULL AND OLD.uid <> '' "
                f"BEGIN INSERT OR REPLACE INTO sync_tombstones(tbl, uid, deleted_at) "
                f"VALUES('{tbl}', OLD.uid, {now_ms}); END")
        keys_sql = ",".join(f"'{k}'" for k in SYNC_SETTING_KEYS)
        # recreate settings triggers every time so newly synced keys are picked up
        con.execute("DROP TRIGGER IF EXISTS trg_settings_ai")
        con.execute("DROP TRIGGER IF EXISTS trg_settings_au")
        for ev in ("INSERT", "UPDATE OF value"):
            con.execute(
                f"CREATE TRIGGER trg_settings_{'ai' if ev == 'INSERT' else 'au'} AFTER {ev} ON settings "
                f"WHEN NEW.key IN ({keys_sql}) "
                f"BEGIN INSERT INTO settings_sync(key, updated_at) VALUES(NEW.key, {now_ms}) "
                f"ON CONFLICT(key) DO UPDATE SET updated_at = excluded.updated_at; END")
        have = {r["key"] for r in con.execute("SELECT key FROM settings_sync")}
        for k in SYNC_SETTING_KEYS:
            if k not in have:
                con.execute("INSERT OR IGNORE INTO settings_sync(key, updated_at) VALUES(?, ?)", (k, _now_ms()))
        # v1.3: moments reference their source row by global uid (ref_uid) so that
        # plan / wish completion memories stay linked after syncing to another device
        mcols = {r["name"] for r in con.execute("PRAGMA table_info(moments)")}
        if "ref_uid" not in mcols:
            con.execute("ALTER TABLE moments ADD COLUMN ref_uid TEXT DEFAULT ''")
        con.execute(
            "UPDATE moments SET ref_uid = COALESCE((SELECT uid FROM plans WHERE plans.id = moments.ref_id), '') "
            "WHERE source = 'plan' AND (ref_uid IS NULL OR ref_uid = '') AND ref_id IS NOT NULL")
        con.execute(
            "UPDATE moments SET ref_uid = COALESCE((SELECT uid FROM wishes WHERE wishes.id = moments.ref_id), '') "
            "WHERE source = 'wish' AND (ref_uid IS NULL OR ref_uid = '') AND ref_id IS NOT NULL")
        # v1.6: lunar anniversaries / birthdays
        acols = {r["name"] for r in con.execute("PRAGMA table_info(anniversaries)")}
        for col, ddl in (("lunar", "INTEGER DEFAULT 0"), ("lunar_month", "INTEGER DEFAULT 0"),
                         ("lunar_day", "INTEGER DEFAULT 0")):
            if col not in acols:
                con.execute(f"ALTER TABLE anniversaries ADD COLUMN {col} {ddl}")

    @staticmethod
    def _det_uid(tbl, row):
        """Stable uid for rows created before v1.2 so both devices agree on seed data."""
        def h(s):
            return hashlib.sha1(str(s).encode("utf-8")).hexdigest()[:16]
        if tbl == "cities":
            return "c-" + h(f"{row['name']}|{row['province']}|{row['lng']}|{row['lat']}")
        if tbl == "photos":
            return "p-" + h(row["filename"])
        if tbl == "memories":
            return "m-" + h(f"{row['_city']}|{row['date']}|{row['text']}")
        if tbl == "anniversaries":
            return "a-" + h(f"{row['title']}|{row['date']}")
        if tbl == "wishes":
            return "w-" + h(f"{row['kind']}|{row['title']}")
        if tbl == "notes":
            return "n-" + h(f"{row['author']}|{row['date']}|{row['text']}")
        if tbl == "moments":
            return "o-" + h(f"{row['date']}|{row['title']}|{row['text']}")
        if tbl == "daily_answers":
            return "d-" + h(f"{row['date']}|{row['qid']}|{row['author']}")
        if tbl == "plans":
            return "pl-" + h(f"{row['title']}|{row['date']}|{row['time']}|{row['place']}")
        return "x-" + h(row["id"])

    def _backfill_uids(self, con, tbl):
        rows = con.execute(
            f"SELECT * FROM {tbl} WHERE uid IS NULL OR uid = '' OR updated_at IS NULL OR updated_at = 0 ORDER BY id").fetchall()
        if not rows:
            return
        used = {r["uid"] for r in con.execute(f"SELECT uid FROM {tbl} WHERE uid IS NOT NULL AND uid <> ''")}
        city_names = {}
        if tbl == "memories":
            city_names = {r["id"]: r["name"] for r in con.execute("SELECT id,name FROM cities")}
        now_ms = _now_ms()
        for r in rows:
            d = dict(r)
            uid = d.get("uid") or ""
            if not uid:
                if tbl == "memories":
                    d["_city"] = city_names.get(d.get("city_id"), "")
                base = self._det_uid(tbl, d)
                uid, n = base, 2
                while uid in used:
                    uid = f"{base}-{n}"
                    n += 1
                used.add(uid)
            ts = int(d.get("updated_at") or 0) or now_ms
            con.execute(f"UPDATE {tbl} SET uid = ?, updated_at = ? WHERE id = ?", (uid, ts, d["id"]))

    def _ensure_sync_identity(self):
        s = self.settings_map()
        if not (s.get("sync_device_id") or "").strip():
            self._set_setting("sync_device_id", uuid.uuid4().hex)
        if not (s.get("sync_device_name") or "").strip():
            import socket as _socket
            try:
                name = _socket.gethostname() or "我的设备"
            except Exception:
                name = "我的设备"
            self._set_setting("sync_device_name", name)

    def sync_info(self) -> dict:
        s = self.settings_map()
        mode = "webdav" if (s.get("sync_mode") or "folder") == "webdav" else "folder"
        pass_ = (s.get("sync_e2ee_pass") or "").strip()
        info = {
            "enabled": s.get("sync_enabled", "0") == "1",
            "mode": mode,
            "dir": s.get("sync_dir", "") or "",
            "deviceId": s.get("sync_device_id", "") or "",
            "deviceName": s.get("sync_device_name", "") or "",
            "lastSyncAt": s.get("sync_last_at", "") or "",
            "lastOkAt": int(s.get("sync_last_ok_at") or 0),
            "summary": {},
            "peers": [],
            "cloudBackup": {
                "enabled": s.get("cloud_backup_enabled", "0") == "1",
                "lastAt": s.get("cloud_backup_last_at", "") or "",
                "lastName": s.get("cloud_backup_last_name", "") or "",
            },
            "webdav": {
                "url": s.get("webdav_url", "") or "",
                "user": s.get("webdav_user", "") or "",
                "dir": s.get("webdav_dir", "") or "恋爱日志",
                "passSet": bool((s.get("webdav_pass") or "").strip()),
                "insecure": s.get("webdav_insecure", "0") == "1",
            },
            "e2ee": {"encrypted": False, "passSet": bool(pass_), "unlocked": False, "known": s.get("sync_e2ee_known", "0") == "1"},
        }
        try:
            info["summary"] = json.loads(s.get("sync_last_summary") or "{}")
        except Exception:
            info["summary"] = {}
        # encryption state: folder mode can be probed directly, webdav mode relies on the last known state
        cfg = None
        if mode == "folder":
            d = info["dir"]
            cfg_path = Path(d) / "sync_e2ee.json" if d else None
            if cfg_path is not None and cfg_path.is_file():
                try:
                    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                except Exception:
                    cfg = {"v": 0}
        elif info["e2ee"]["known"]:
            cfg = {"v": 1}  # known encrypted, config lives on the server
        if cfg is not None:
            info["e2ee"]["encrypted"] = True
            if pass_ and isinstance(cfg, dict) and cfg.get("v") == 1 and cfg.get("salt"):
                try:
                    import e2ee as e2ee_mod
                    info["e2ee"]["unlocked"] = bool(e2ee_mod.key_from_config(cfg, pass_))
                except Exception:
                    info["e2ee"]["unlocked"] = False
            elif pass_ and mode == "webdav":
                info["e2ee"]["unlocked"] = True  # cannot verify offline; last sync succeeded
        d = info["dir"]
        if mode == "folder" and d:
            dev_dir = Path(d) / "devices"
            if dev_dir.is_dir():
                peers = []
                for f in list(dev_dir.glob("*.meta.json")) + list(dev_dir.glob("*.meta.json.enc")):
                    try:
                        raw = f.read_bytes()
                        if f.name.endswith(".enc"):
                            if not pass_ or not cfg_path or not cfg_path.is_file():
                                continue
                            import e2ee as e2ee_mod
                            key = e2ee_mod.key_from_config(json.loads(cfg_path.read_text(encoding="utf-8")), pass_)
                            if not key:
                                continue
                            raw = e2ee_mod.decrypt_bytes(key, raw)
                        m = json.loads(raw.decode("utf-8"))
                    except Exception:
                        continue
                    if m.get("device") and m.get("device") != info["deviceId"]:
                        peers.append({"device": m.get("device"), "deviceName": m.get("deviceName") or "",
                                      "exportedAt": int(m.get("exportedAt") or 0)})
                peers.sort(key=lambda x: -x["exportedAt"])
                info["peers"] = peers
        return info

    def _migrate_password(self):
        """Upgrade old plaintext passwords to PBKDF2 hashes (one-time)."""
        s = self.settings_map()
        plain = s.get("password", "")
        if plain and not s.get("password_hash"):
            self._set_setting("password_hash", hash_password(plain))
            self._set_setting("password", "")
        elif plain and s.get("password_hash"):
            self._set_setting("password", "")

    def _schedule_auto_backup(self):
        """Create one automatic backup per day in backups/auto (keep newest 7)."""
        try:
            auto_dir = self.data_dir / "backups" / "auto"
            auto_dir.mkdir(parents=True, exist_ok=True)
            target = auto_dir / f"恋爱日志自动备份_{today_str()}.zip"
            if target.exists():
                return
            t = threading.Thread(target=self._auto_backup_worker, args=(auto_dir, target), daemon=True)
            t.start()
        except Exception:
            pass

    def _auto_backup_worker(self, auto_dir: Path, target: Path):
        try:
            self._write_backup_zip(target)
            files = sorted(auto_dir.glob("恋爱日志自动备份_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in files[BACKUP_KEEP:]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except Exception:
            pass

    def _get_setting(self, key, default=""):
        with self.conn() as con:
            row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def _set_setting(self, key, value, con=None):
        sql = "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        if con is not None:
            con.execute(sql, (key, str(value)))
        else:
            with self.conn() as c2:
                c2.execute(sql, (key, str(value)))

    def settings_map(self) -> dict:
        with self.conn() as con:
            return {r["key"]: r["value"] for r in con.execute("SELECT key,value FROM settings")}

    # ── seed ─────────────────────────────────────────────────
    def _seed(self):
        demo.ensure_demo_photos(self.data_dir / "photos", self.data_dir / "thumbs")
        with self.conn() as con:
            for k, v in DEFAULT_SETTINGS.items():
                con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v))
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", ("pet_last_fed", today_str()))

            def add_city(name, province, lng, lat, d, story, rating, tags, memories, photos):
                cur = con.execute(
                    "INSERT INTO cities(name,province,lng,lat,date,story,rating,created_at,uid,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (name, province, lng, lat, d, story, rating, now_iso(),
                     self._det_uid("cities", {"name": name, "province": province, "lng": lng, "lat": lat}), _now_ms()),
                )
                cid = cur.lastrowid
                for t in tags:
                    con.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (t,))
                    tid = con.execute("SELECT id FROM tags WHERE name=?", (t,)).fetchone()["id"]
                    con.execute("INSERT OR IGNORE INTO city_tags(city_id,tag_id) VALUES(?,?)", (cid, tid))
                for i, (md, mt) in enumerate(memories):
                    con.execute(
                        "INSERT INTO memories(city_id,date,text,sort,uid,updated_at) VALUES(?,?,?,?,?,?)",
                        (cid, md, mt, i, self._det_uid("memories", {"_city": name, "date": md, "text": mt}), _now_ms()))
                for i, (fn, cap) in enumerate(photos):
                    con.execute(
                        "INSERT INTO photos(city_id,filename,thumb,caption,sort,is_cover,created_at,uid,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        (cid, fn, fn, cap, i, 1 if i == 0 else 0, now_iso(),
                         self._det_uid("photos", {"filename": fn}), _now_ms()),
                    )

            add_city("成都", "四川省", 104.066, 30.572, "2024-10-03",
                     "国庆的第一站。为了吃一顿火锅排了两小时队，你说这是最值得的一次排队。", 5,
                     ["火锅", "第一次旅行", "最心动"],
                     [("2024-10-03", "春熙路的人潮里差点走散，你回头牵住了我"),
                      ("2024-10-04", "玉林路的小酒馆，听了一首很旧的歌"),
                      ("2024-10-05", "熊猫基地，你被一只滚滚逗笑了好久")],
                     [("demo_chengdu_hotpot.jpg", "火锅之夜"), ("demo_chengdu_street.jpg", "玉林路的夜")])
            add_city("西安", "陕西省", 108.948, 34.263, "2025-01-12",
                     "在城墙上骑车绕了一整圈，零下的风把两个人都吹笑了。回民街的肉夹馍，是你念念不忘的味道。", 5,
                     ["城墙", "初雪", "肉夹馍"],
                     [("2025-01-12", "城墙上骑双人自行车，逆风也开心"), ("2025-01-13", "大唐不夜城，人很多，手一直牵着")],
                     [("demo_xian_wall.jpg", "城墙日落"), ("demo_xian_snow.jpg", "长安初雪")])
            add_city("上海", "上海市", 121.473, 31.230, "2025-03-08",
                     "外滩的风很大，霓虹倒映在江面上。你说，下次要带我去看一场江边的日出。", 4,
                     ["外滩", "夜景"],
                     [("2025-03-08", "外滩夜景，等到了整点亮灯"), ("2025-03-09", "弄堂里的早餐铺，生煎很好吃")],
                     [("demo_shanghai_bund.jpg", "外滩夜色")])
            add_city("杭州", "浙江省", 120.155, 30.274, "2025-04-12",
                     "那天绕西湖走了半圈，风很大，你把围巾分了我一半。后来在断桥边等到日落，你说下次还要来。", 5,
                     ["西湖", "第一次看日落", "最心动"],
                     [("2025-04-12", "西湖边等到一场日落"), ("2025-04-13", "河坊街吃到定胜糕"), ("2025-04-14", "灵隐寺求了一支签")],
                     [("demo_hangzhou_sunset.jpg", "西湖日落"), ("demo_hangzhou_alley.jpg", "河坊街"), ("demo_hangzhou_temple.jpg", "灵隐寺")])
            add_city("厦门", "福建省", 118.089, 24.479, "2025-06-15",
                     "台风前的海特别蓝，我们在鼓浪屿迷路，却正好撞见一场晚霞。", 4,
                     ["海边", "鼓浪屿"],
                     [("2025-06-15", "环岛路骑车，海风把头发吹乱"), ("2025-06-16", "鼓浪屿迷路，撞见晚霞")],
                     [("demo_xiamen_sea.jpg", "环岛路的海")])
            add_city("三亚", "海南省", 109.512, 18.253, "2025-08-20",
                     "第一次一起看海上的日落。你说时间要是能停在这一刻就好了，我说以后还会有很多次。", 5,
                     ["海边", "日落", "第一次看海"],
                     [("2025-08-20", "海边日落，等到太阳掉进海里"), ("2025-08-21", "清晨的沙滩，捡了一枚小贝壳")],
                     [("demo_sanya_beach.jpg", "海边日落"), ("demo_sanya_sea.jpg", "清晨的海")])

            for title, prov, lng, lat in (("北京", "北京市", 116.4053, 39.905), ("大理", "云南省", 100.2257, 25.5897)):
                con.execute("INSERT INTO wishes(kind,title,province,lng,lat,done,created_at,uid,updated_at) "
                            "VALUES('city',?,?,?,?,0,?,?,?)",
                            (title, prov, lng, lat, now_iso(),
                             self._det_uid("wishes", {"kind": "city", "title": title}), _now_ms()))
            for t in ("一起去看一场雪", "一起养一只猫", "去海边看一次日出", "学会做一道你爱吃的菜", "一起跨年看烟花"):
                con.execute("INSERT INTO wishes(kind,title,done,created_at,uid,updated_at) VALUES('todo',?,0,?,?,?)",
                            (t, now_iso(), self._det_uid("wishes", {"kind": "todo", "title": t}), _now_ms()))

            for title, d, yearly in (("在一起纪念日", "2024-04-27", 1), ("小雨的生日", "2000-05-20", 1),
                                     ("阿林的生日", "1999-10-08", 1), ("第一次一起旅行", "2024-10-03", 0)):
                con.execute("INSERT INTO anniversaries(title,date,yearly,created_at,uid,updated_at) VALUES(?,?,?,?,?,?)",
                            (title, d, yearly, now_iso(),
                             self._det_uid("anniversaries", {"title": title, "date": d}), _now_ms()))

            hz = con.execute("SELECT id FROM cities WHERE name='杭州'").fetchone()["id"]
            sy = con.execute("SELECT id FROM cities WHERE name='三亚'").fetchone()["id"]
            for author, text, city in (("阿林", "喜欢你，是我做过最确定的事。", hz),
                                       ("小雨", "下次还要和你去看很多次日落。", sy)):
                con.execute("INSERT INTO notes(author,text,date,city_id,created_at,uid,updated_at) VALUES(?,?,?,?,?,?,?)",
                            (author, text, "2026-12-17", city, now_iso(),
                             self._det_uid("notes", {"author": author, "date": "2026-12-17", "text": text}), _now_ms()))

            for md, mt, mtxt in (
                ("2025-02-14", "一起做的一顿饭", "你负责切菜，我负责掌勺，最后盐放多了，但还是吃得很干净。"),
                ("2025-12-31", "第一次一起跨年", "人挤人的广场上，倒计时结束的时候，你转头对我说了句新年快乐。"),
            ):
                con.execute("INSERT INTO moments(date,title,text,source,created_at,uid,updated_at) VALUES(?,?,?,?,?,?,?)",
                            (md, mt, mtxt, "manual", now_iso(),
                             self._det_uid("moments", {"date": md, "title": mt, "text": mtxt}), _now_ms()))

    # ── read state ───────────────────────────────────────────
    def _city_row(self, con, row):
        cid = row["id"]
        photos = [dict(r) for r in con.execute(
            "SELECT id,city_id,filename,thumb,caption,taken_date,sort,is_cover FROM photos WHERE city_id=? ORDER BY is_cover DESC, sort, id", (cid,))]
        memories = [dict(r) for r in con.execute("SELECT id,date,text FROM memories WHERE city_id=? ORDER BY sort,id", (cid,))]
        tags = [r["name"] for r in con.execute(
            "SELECT t.name FROM tags t JOIN city_tags ct ON ct.tag_id=t.id WHERE ct.city_id=? ORDER BY t.id", (cid,))]
        return {
            "id": cid, "name": row["name"], "province": row["province"], "lng": row["lng"], "lat": row["lat"],
            "date": row["date"], "story": row["story"], "rating": row["rating"], "tags": tags,
            "memories": memories, "photos": photos,
        }

    def pet_state(self, city_count=None, photo_count=None):
        s = self.settings_map()
        with self.conn() as con:
            if city_count is None:
                city_count = con.execute("SELECT COUNT(*) c FROM cities").fetchone()["c"]
            if photo_count is None:
                photo_count = con.execute("SELECT COUNT(*) c FROM photos").fetchone()["c"]
        levels = [(0, 1, "奶团子"), (2, 2, "小团子"), (4, 3, "大团子"), (6, 4, "招财团子")]
        level, level_name, next_need = 1, "奶团子", 2
        for need, lv, nm in levels:
            if city_count >= need:
                level, level_name = lv, nm
        for need, lv, nm in levels:
            if need > city_count:
                next_need = need
                break
        else:
            next_need = None
        return {
            "name": s.get("pet_name") or "团子",
            "level": level, "levelName": level_name,
            "happiness": int(s.get("pet_happiness") or 0),
            "lastFed": s.get("pet_last_fed") or "",
            "pats": int(s.get("pet_pats") or 0),
            "nextNeed": next_need, "cityCount": city_count, "photoCount": photo_count,
        }

    def stats(self, cities=None):
        with self.conn() as con:
            if cities is None:
                rows = con.execute("SELECT * FROM cities ORDER BY date, id").fetchall()
                cities = [dict(r) for r in rows]
            photo_count = con.execute("SELECT COUNT(*) c FROM photos").fetchone()["c"]
            wish_total = con.execute("SELECT COUNT(*) c FROM wishes").fetchone()["c"]
            wish_done = con.execute("SELECT COUNT(*) c FROM wishes WHERE done=1").fetchone()["c"]
            moment_count = con.execute("SELECT COUNT(*) c FROM moments").fetchone()["c"]
        ordered = sorted(cities, key=lambda c: (c.get("date") or "", c.get("id") or 0))
        km = 0.0
        for i in range(1, len(ordered)):
            if ordered[i].get("lng") is not None and ordered[i - 1].get("lng") is not None:
                km += haversine_km((ordered[i - 1]["lng"], ordered[i - 1]["lat"]), (ordered[i]["lng"], ordered[i]["lat"]))
        provinces = {c.get("province") for c in cities if c.get("province")}
        countries = {country_of(c.get("province")) for c in cities if country_of(c.get("province"))}
        china_cities = sum(1 for c in cities if country_of(c.get("province")) == "中国")
        return {
            "cities": len(cities), "provinces": len(provinces), "countries": len(countries),
            "chinaCities": china_cities, "foreignCities": len(cities) - china_cities,
            "km": round(km), "photos": photo_count,
            "wishesTotal": wish_total, "wishesDone": wish_done, "moments": moment_count,
        }

    def _daily_qid(self, d=None, s=None):
        d = d or date.today()
        s = s if s is not None else self.settings_map()
        skip_n = 0
        if s.get("daily_skip_date", "") == d.isoformat():
            try:
                skip_n = int(s.get("daily_skip_n") or 0)
            except (TypeError, ValueError):
                skip_n = 0
        return d.toordinal() + skip_n * 1000003

    def _daily_stats(self, con):
        rows = con.execute("SELECT date, COUNT(DISTINCT author) c FROM daily_answers GROUP BY date").fetchall()
        both = {r["date"] for r in rows if r["c"] >= 2}
        today = date.today()
        cur = today if today.isoformat() in both else today - timedelta(days=1)
        streak = 0
        while cur.isoformat() in both:
            streak += 1
            cur -= timedelta(days=1)
        by_date = {r["date"]: r["c"] for r in rows}
        week = []
        for i in range(6, -1, -1):
            d = today - timedelta(days=i)
            ds = d.isoformat()
            c = by_date.get(ds, 0)
            week.append({"date": ds, "count": c, "both": c >= 2})
        return {"streak": streak, "totalDays": len(both), "week": week}

    def get_state(self) -> dict:
        s = self.settings_map()
        with self.conn() as con:
            city_rows = con.execute("SELECT * FROM cities ORDER BY date, id").fetchall()
            cities = [self._city_row(con, r) for r in city_rows]
            today_d = date.today()
            anns = []
            for r in con.execute("SELECT id,title,date,yearly,lunar,lunar_month,lunar_day FROM anniversaries ORDER BY date"):
                a = dict(r)
                a["lunar"] = int(a.get("lunar") or 0)
                a["lunar_month"] = int(a.get("lunar_month") or 0)
                a["lunar_day"] = int(a.get("lunar_day") or 0)
                try:
                    nd = lunar_mod.next_occurrence(a, today_d)
                    a["nextDate"] = nd.isoformat() if nd else ""
                except Exception:
                    a["nextDate"] = ""
                a["lunarText"] = lunar_mod.lunar_text(a["lunar_month"], a["lunar_day"]) if a["lunar"] else ""
                anns.append(a)
            wishes = [dict(r) for r in con.execute(
                "SELECT id,kind,title,province,lng,lat,done,done_date,"
                "COALESCE(claimed_by,'') AS claimed_by,COALESCE(claimed_at,'') AS claimed_at FROM wishes ORDER BY done, id")]
            notes = [dict(r) for r in con.execute(
                "SELECT n.id,n.author,n.text,n.date,n.city_id,c.name AS city_name,"
                "COALESCE(n.reply,'') AS reply,COALESCE(n.reply_by,'') AS reply_by,COALESCE(n.reply_at,'') AS reply_at "
                "FROM notes n LEFT JOIN cities c ON c.id=n.city_id ORDER BY n.id DESC")]
            asks = [dict(r) for r in con.execute(
                "SELECT id,asker,text,COALESCE(answer,'') AS answer,COALESCE(answer_by,'') AS answer_by,"
                "COALESCE(answered_at,'') AS answered_at,created_at FROM asks ORDER BY id DESC")]
            box_rounds = self._box_rounds(con)
            moments = [dict(r) for r in con.execute(
                "SELECT m.id,m.date,m.title,m.text,m.city_id,m.photo_id,m.source,m.ref_id,m.ref_uid,m.created_at,"
                "c.name AS city_name,p.thumb AS photo_thumb,p.filename AS photo_filename "
                "FROM moments m LEFT JOIN cities c ON c.id=m.city_id LEFT JOIN photos p ON p.id=m.photo_id "
                "ORDER BY m.date DESC, m.id DESC")]
            plans = [dict(r) for r in con.execute(
                "SELECT p.id,p.uid,p.title,p.date,p.time,p.place,p.city_id,p.note,p.done,p.done_date,p.created_at,"
                "c.name AS city_name FROM plans p LEFT JOIN cities c ON c.id=p.city_id "
                "ORDER BY p.done, p.date, p.time, p.id")]
            today = today_str()
            qid = self._daily_qid(s=s)
            answers = [dict(r) for r in con.execute(
                "SELECT author,text,created_at FROM daily_answers WHERE date=? AND qid=? ORDER BY id", (today, qid))]
            dstats = self._daily_stats(con)
            trash_count = int(con.execute("SELECT COUNT(*) c FROM trash").fetchone()["c"])
            conflict_count = int(con.execute("SELECT COUNT(*) c FROM sync_conflicts").fetchone()["c"])
        stats = self.stats(cities)
        pet = self.pet_state(stats["cities"], stats["photos"])
        return {
            "version": VERSION,
            "today": today,
            "settings": {
                "recipient": s.get("recipient", ""), "sender": s.get("sender", ""),
                "startDate": s.get("start_date", ""), "passwordEnabled": s.get("password_enabled", "1") == "1",
                "theme": s.get("theme", "rose"),
                "remindersEnabled": s.get("reminders_enabled", "1") == "1",
                "notifyEnabled": s.get("notify_enabled", "1") == "1",
                "notifyTime": s.get("notify_time", "20:00") or "20:00",
                "autoStart": s.get("auto_start", "0") == "1",
                "syncEnabled": s.get("sync_enabled", "0") == "1",
                "syncDir": s.get("sync_dir", "") or "",
                "syncMode": "webdav" if (s.get("sync_mode") or "folder") == "webdav" else "folder",
                "syncDeviceName": s.get("sync_device_name", "") or "",
                "webdavUrl": s.get("webdav_url", "") or "",
                "webdavUser": s.get("webdav_user", "") or "",
                "webdavDir": s.get("webdav_dir", "") or "恋爱日志",
                "webdavPassSet": bool((s.get("webdav_pass") or "").strip()),
                "webdavInsecure": s.get("webdav_insecure", "0") == "1",
                "cloudBackupEnabled": s.get("cloud_backup_enabled", "0") == "1",
                "cloudBackupLastAt": s.get("cloud_backup_last_at", "") or "",
                "cloudBackupLastName": s.get("cloud_backup_last_name", "") or "",
                "e2eePassSet": bool((s.get("sync_e2ee_pass") or "").strip()),
                "lanEnabled": s.get("lan_enabled", "0") == "1",
                "devicePerson": s.get("device_person", "") if s.get("device_person", "") in ("recipient", "sender") else "",
                "widgetEnabled": s.get("widget_enabled", "0") == "1",
                "widgetTheme": (s.get("widget_theme", "follow") if s.get("widget_theme", "follow") in ("follow", "rose", "peach", "dusk", "taro") else "follow"),
                "widgetOpacity": max(40, min(100, int(s.get("widget_opacity", "96") or 96))) if str(s.get("widget_opacity", "96") or "96").strip().lstrip("-").isdigit() else 96,
                "widgetShowDays": s.get("widget_show_days", "1") != "0",
                "widgetShowCouple": s.get("widget_show_couple", "1") != "0",
                "widgetShowNote": s.get("widget_show_note", "1") != "0",
                "widgetShowDaily": s.get("widget_show_daily", "0") == "1",
                "widgetShape": (s.get("widget_shape", "card") if s.get("widget_shape", "card") in ("card", "vertical", "mini") else "card"),
            },
            "cities": cities, "anniversaries": anns, "wishes": wishes, "notes": notes, "moments": moments, "plans": plans,
            "asks": asks, "box": {"rounds": box_rounds},
            "daily": {"date": today, "qid": qid, "answers": answers, **dstats},
            "stats": stats, "pet": pet,
            "backup": self.last_backup_info(),
            "sync": self.sync_info(),
            "trashCount": trash_count,
            "conflictCount": conflict_count,
            **(self.state_extra() if self.state_extra else {}),
            "dataDir": str(self.data_dir),
        }

    # ── settings ─────────────────────────────────────────────
    def update_settings(self, payload: dict):
        with self.conn() as con:
            mapping = {
                "recipient": "recipient", "sender": "sender", "startDate": "start_date",
                "theme": "theme", "petName": "pet_name", "notifyTime": "notify_time",
                "syncDir": "sync_dir", "syncDeviceName": "sync_device_name",
                "webdavUrl": "webdav_url", "webdavUser": "webdav_user",
            }
            for k, sk in mapping.items():
                if k in payload and payload[k] is not None:
                    self._set_setting(sk, str(payload[k]).strip(), con)
            if "syncMode" in payload:
                self._set_setting("sync_mode", "webdav" if str(payload["syncMode"] or "") == "webdav" else "folder", con)
            if "webdavDir" in payload and payload["webdavDir"] is not None:
                v = str(payload["webdavDir"]).strip().strip("/")
                self._set_setting("webdav_dir", v or "恋爱日志", con)
            if payload.get("webdavPass"):
                self._set_setting("webdav_pass", str(payload["webdavPass"]).strip(), con)
            if payload.get("webdavClearPass"):
                self._set_setting("webdav_pass", "", con)
            if "devicePerson" in payload:
                v = str(payload["devicePerson"] or "").strip()
                self._set_setting("device_person", v if v in ("recipient", "sender") else "", con)
            if "passwordEnabled" in payload:
                self._set_setting("password_enabled", "1" if payload["passwordEnabled"] else "0", con)
            if "remindersEnabled" in payload:
                self._set_setting("reminders_enabled", "1" if payload["remindersEnabled"] else "0", con)
            if "notifyEnabled" in payload:
                self._set_setting("notify_enabled", "1" if payload["notifyEnabled"] else "0", con)
            if "autoStart" in payload:
                self._set_setting("auto_start", "1" if payload["autoStart"] else "0", con)
            if "syncEnabled" in payload:
                self._set_setting("sync_enabled", "1" if payload["syncEnabled"] else "0", con)
            if "lanEnabled" in payload:
                self._set_setting("lan_enabled", "1" if payload["lanEnabled"] else "0", con)
            if "widgetEnabled" in payload:
                self._set_setting("widget_enabled", "1" if payload["widgetEnabled"] else "0", con)
            if "widgetTheme" in payload:
                wt = str(payload.get("widgetTheme") or "follow").strip()
                self._set_setting("widget_theme", wt if wt in ("follow", "rose", "peach", "dusk", "taro") else "follow", con)
            if "widgetOpacity" in payload:
                try:
                    wo = int(float(payload.get("widgetOpacity")))
                except (TypeError, ValueError):
                    wo = 96
                self._set_setting("widget_opacity", str(max(40, min(100, wo))), con)
            for pk, sk in (("widgetShowDays", "widget_show_days"), ("widgetShowCouple", "widget_show_couple"),
                           ("widgetShowNote", "widget_show_note"), ("widgetShowDaily", "widget_show_daily")):
                if pk in payload:
                    self._set_setting(sk, "1" if payload[pk] else "0", con)
            if "widgetShape" in payload:
                ws = str(payload.get("widgetShape") or "card").strip()
                self._set_setting("widget_shape", ws if ws in ("card", "vertical", "mini") else "card", con)
            if "cloudBackupEnabled" in payload:
                self._set_setting("cloud_backup_enabled", "1" if payload["cloudBackupEnabled"] else "0", con)
            if "webdavInsecure" in payload:
                self._set_setting("webdav_insecure", "1" if payload["webdavInsecure"] else "0", con)
            if payload.get("password"):
                pw = str(payload["password"]).strip()
                if pw:
                    self._set_setting("password_hash", hash_password(pw[:12]), con)
                    self._set_setting("password", "", con)
            if "password" in payload and payload["password"] == "":
                pass
        return self.get_state()

    def verify_password(self, pw: str) -> bool:
        s = self.settings_map()
        if s.get("password_enabled", "1") != "1":
            return True
        stored = s.get("password_hash", "")
        if stored:
            return check_password_hash(str(pw).strip(), stored)
        legacy = s.get("password", "")
        return bool(legacy) and str(pw).strip() == legacy

    def is_default_password(self) -> bool:
        """True when the lock is enabled and still uses the shipped default 0427."""
        s = self.settings_map()
        if s.get("password_enabled", "1") != "1":
            return False
        stored = s.get("password_hash", "")
        if stored:
            return check_password_hash("0427", stored)
        return (s.get("password", "") or "") == "0427"

    # ── cities ───────────────────────────────────────────────
    def save_city(self, payload: dict) -> int:
        name = (payload.get("name") or "").strip()
        if not name:
            raise ValueError("请选择或填写城市名称")
        province = (payload.get("province") or "").strip()
        lng = payload.get("lng")
        lat = payload.get("lat")
        if lng is None or lat is None:
            raise ValueError("缺少城市坐标，请从城市列表中选择")
        d = (payload.get("date") or "").strip() or today_str()
        story = (payload.get("story") or "").strip()
        rating = max(1, min(5, int(payload.get("rating") or 5)))
        tags = [str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()]
        memories = [m for m in (payload.get("memories") or []) if (m.get("text") or "").strip()]
        cid = payload.get("id")
        with self.conn() as con:
            dup = con.execute("SELECT id FROM cities WHERE name=? AND id<>?", (name, cid or -1)).fetchone()
            if dup:
                raise ValueError(f"「{name}」已经在足迹里了，直接编辑它吧")
            if cid:
                con.execute("UPDATE cities SET name=?,province=?,lng=?,lat=?,date=?,story=?,rating=? WHERE id=?",
                            (name, province, float(lng), float(lat), d, story, rating, cid))
                con.execute("DELETE FROM memories WHERE city_id=?", (cid,))
                con.execute("DELETE FROM city_tags WHERE city_id=?", (cid,))
            else:
                cur = con.execute(
                    "INSERT INTO cities(name,province,lng,lat,date,story,rating,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (name, province, float(lng), float(lat), d, story, rating, now_iso()))
                cid = cur.lastrowid
                # a wish city becomes done automatically
                con.execute("UPDATE wishes SET done=1, done_date=? WHERE kind='city' AND title=? AND done=0", (d, name))
            for t in tags:
                con.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (t,))
                tid = con.execute("SELECT id FROM tags WHERE name=?", (t,)).fetchone()["id"]
                con.execute("INSERT OR IGNORE INTO city_tags(city_id,tag_id) VALUES(?,?)", (cid, tid))
            for i, m in enumerate(memories):
                con.execute("INSERT INTO memories(city_id,date,text,sort) VALUES(?,?,?,?)",
                            (cid, (m.get("date") or d), m["text"].strip(), i))
        return int(cid)

    def delete_city(self, cid: int, to_trash: bool = True):
        with self.conn() as con:
            city = con.execute("SELECT * FROM cities WHERE id=?", (cid,)).fetchone()
            rows = con.execute("SELECT * FROM photos WHERE city_id=? ORDER BY sort,id", (cid,)).fetchall()
            mems = con.execute("SELECT date,text,sort FROM memories WHERE city_id=? ORDER BY sort,id", (cid,)).fetchall()
            tag_names = [r["name"] for r in con.execute(
                "SELECT t.name FROM tags t JOIN city_tags ct ON ct.tag_id=t.id WHERE ct.city_id=?", (cid,))]
            if city and to_trash:
                payload = {"city": dict(city), "photos": [dict(r) for r in rows],
                           "memories": [dict(r) for r in mems], "tags": tag_names}
                sub = f"{len(rows)} 张照片 · {len(mems)} 条回忆碎片" + (f" · {city['date']}" if city["date"] else "")
                files = []
                for r in rows:
                    files.append(("photos", r["filename"]))
                    files.append(("thumbs", r["thumb"]))
                self._trash_add(con, "city", city["name"], sub, payload, files)
            else:
                for r in rows:
                    for folder, fn in (("photos", r["filename"]), ("thumbs", r["thumb"])):
                        try:
                            (self.data_dir / folder / fn).unlink(missing_ok=True)
                        except OSError:
                            pass
            con.execute("UPDATE moments SET photo_id=NULL WHERE photo_id IN (SELECT id FROM photos WHERE city_id=?)", (cid,))
            con.execute("UPDATE moments SET city_id=NULL WHERE city_id=?", (cid,))
            con.execute("UPDATE plans SET city_id=NULL WHERE city_id=?", (cid,))
            con.execute("DELETE FROM photos WHERE city_id=?", (cid,))
            con.execute("DELETE FROM memories WHERE city_id=?", (cid,))
            con.execute("DELETE FROM city_tags WHERE city_id=?", (cid,))
            con.execute("UPDATE notes SET city_id=NULL WHERE city_id=?", (cid,))
            con.execute("DELETE FROM cities WHERE id=?", (cid,))

    def set_rating(self, cid: int, rating: int):
        rating = max(1, min(5, int(rating)))
        with self.conn() as con:
            con.execute("UPDATE cities SET rating=? WHERE id=?", (rating, cid))

    # ── v1.4 recycle bin ─────────────────────────────────────
    @staticmethod
    def _encode_photo(im, keep_alpha: bool = False):
        """Re-encode an image with no metadata (EXIF / GPS / XMP stripped) and cap its size."""
        w, h = im.size
        longest = max(w, h)
        if longest > PHOTO_MAX_SIDE:
            scale = PHOTO_MAX_SIDE / float(longest)
            im = im.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.LANCZOS)
        buf = io.BytesIO()
        if keep_alpha and im.mode in ("RGBA", "LA", "P"):
            if im.mode == "P":
                im = im.convert("RGBA")
            im.save(buf, "PNG", optimize=True)
            return buf.getvalue(), "png"
        if im.mode != "RGB":
            im = im.convert("RGB")
        im.save(buf, "JPEG", quality=PHOTO_JPEG_QUALITY, optimize=True, progressive=True)
        return buf.getvalue(), "jpg"

    def strip_photo_metadata(self) -> dict:
        """Remove EXIF / GPS metadata from photos stored by older versions."""
        checked = cleaned = 0
        with self.conn() as con:
            rows = con.execute("SELECT filename FROM photos").fetchall()
        for r in rows:
            fn = r["filename"] or ""
            p = self.data_dir / "photos" / fn
            if not fn or not p.is_file():
                continue
            checked += 1
            ext = p.suffix.lower()
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            head = raw[:65536]
            has_meta = (
                (ext in (".jpg", ".jpeg") and (b"Exif\x00\x00" in head or b"http://ns.adobe.com/xap" in head
                                               or b"Photoshop" in head or b"ICC_PROFILE" in head))
                or (ext == ".png" and any(k in raw[:8192] for k in (b"eXIf", b"tEXt", b"iTXt", b"zTXt")))
                or (ext == ".webp" and (b"EXIF" in raw[:4096] or b"XMP " in raw[:4096] or b"ICCP" in raw[:4096]))
            )
            if not has_meta:
                continue
            try:
                im = Image.open(io.BytesIO(raw))
                im.load()
                try:
                    im = ImageOps.exif_transpose(im)
                except Exception:
                    pass
                buf = io.BytesIO()
                if ext in (".jpg", ".jpeg"):
                    if im.mode != "RGB":
                        im = im.convert("RGB")
                    im.save(buf, "JPEG", quality=PHOTO_JPEG_QUALITY, optimize=True, progressive=True)
                elif ext == ".png":
                    im.save(buf, "PNG", optimize=True)
                elif ext == ".webp":
                    im.save(buf, "WEBP", quality=PHOTO_JPEG_QUALITY)
                else:
                    continue
                p.write_bytes(buf.getvalue())
                cleaned += 1
            except Exception:
                continue
        return {"checked": checked, "cleaned": cleaned}

    def _trash_add(self, con, kind: str, title: str, subtitle: str, payload: dict, files) -> int:
        cur = con.execute(
            "INSERT INTO trash(kind,title,subtitle,payload,files,created_at) VALUES(?,?,?,?,?,?)",
            (kind, title or "", subtitle or "", json.dumps(payload, ensure_ascii=False), "[]", now_iso()))
        tid = int(cur.lastrowid)
        moved = []
        if files:
            tdir = self.data_dir / "trash" / str(tid)
            tdir.mkdir(parents=True, exist_ok=True)
            for folder, fn in files:
                if not fn:
                    continue
                src = self.data_dir / folder / fn
                if not src.is_file():
                    continue
                try:
                    os.replace(src, tdir / fn)
                    moved.append({"folder": folder, "name": fn})
                except OSError:
                    try:
                        shutil.copy2(src, tdir / fn)
                        src.unlink(missing_ok=True)
                        moved.append({"folder": folder, "name": fn})
                    except OSError:
                        pass
        con.execute("UPDATE trash SET files=? WHERE id=?", (json.dumps(moved, ensure_ascii=False), tid))
        return tid

    def _rm_trash_dir(self, tid: int):
        tdir = self.data_dir / "trash" / str(tid)
        if not tdir.is_dir():
            return
        try:
            for f in tdir.iterdir():
                if f.is_file():
                    f.unlink(missing_ok=True)
            tdir.rmdir()
        except OSError:
            pass

    def _trash_restore_files(self, tid: int, files_json: str):
        """Move files from trash/<tid>/ back into photos/ and thumbs/."""
        try:
            entries = json.loads(files_json or "[]")
        except Exception:
            entries = []
        tdir = self.data_dir / "trash" / str(tid)
        for e in entries:
            folder, name = e.get("folder") or "", e.get("name") or ""
            if folder not in ("photos", "thumbs") or not name or "/" in name or "\\" in name or ".." in name:
                continue
            src = tdir / name
            if not src.is_file():
                continue
            dst = self.data_dir / folder / name
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(src, dst)
            except OSError:
                try:
                    shutil.copy2(src, dst)
                    src.unlink(missing_ok=True)
                except OSError:
                    pass

    def list_trash(self) -> list:
        with self.conn() as con:
            rows = con.execute("SELECT id,kind,title,subtitle,files,created_at FROM trash ORDER BY id DESC").fetchall()
        out = []
        for r in rows:
            try:
                n = len(json.loads(r["files"] or "[]"))
            except Exception:
                n = 0
            out.append({"id": int(r["id"]), "kind": r["kind"], "title": r["title"] or "",
                        "subtitle": r["subtitle"] or "", "fileCount": n, "createdAt": r["created_at"] or ""})
        return out

    def trash_count(self) -> int:
        with self.conn() as con:
            return int(con.execute("SELECT COUNT(*) c FROM trash").fetchone()["c"])

    def restore_trash(self, tid: int) -> dict:
        """Put a recycled city / moment / photo back. Items come back as new rows (new uid),
        so the restore also propagates to the other device through sync."""
        tid = int(tid)
        with self.conn() as con:
            row = con.execute("SELECT * FROM trash WHERE id=?", (tid,)).fetchone()
            if not row:
                raise ValueError("回收站里已经没有这一项了")
            try:
                payload = json.loads(row["payload"] or "{}")
            except Exception:
                payload = {}
            kind = row["kind"]
            new_id = None
            if kind == "city":
                c = payload.get("city") or {}
                name = (c.get("name") or "").strip()
                if not name:
                    raise ValueError("回收站里的数据已损坏，无法恢复")
                dup = con.execute("SELECT id FROM cities WHERE name=?", (name,)).fetchone()
                if dup:
                    raise ValueError(f"「{name}」已经在足迹里了，先删掉现有的或改个名字再恢复")
                self._trash_restore_files(tid, row["files"])
                cur = con.execute(
                    "INSERT INTO cities(name,province,lng,lat,date,story,rating,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (name, c.get("province") or "", c.get("lng"), c.get("lat"), c.get("date") or "",
                     c.get("story") or "", max(1, min(5, int(c.get("rating") or 5))), c.get("created_at") or now_iso()))
                cid = int(cur.lastrowid)
                new_id = cid
                for m in payload.get("memories") or []:
                    con.execute("INSERT INTO memories(city_id,date,text,sort) VALUES(?,?,?,?)",
                                (cid, m.get("date") or c.get("date") or "", m.get("text") or "", int(m.get("sort") or 0)))
                for t in payload.get("tags") or []:
                    con.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (t,))
                    trow = con.execute("SELECT id FROM tags WHERE name=?", (t,)).fetchone()
                    if trow:
                        con.execute("INSERT OR IGNORE INTO city_tags(city_id,tag_id) VALUES(?,?)", (cid, trow["id"]))
                for p in payload.get("photos") or []:
                    fn, th = p.get("filename") or "", p.get("thumb") or ""
                    if not fn or not (self.data_dir / "photos" / fn).is_file():
                        continue
                    # thumbnails are always rebuilt from the original when missing
                    if th and not (self.data_dir / "thumbs" / th).is_file():
                        try:
                            im = Image.open(self.data_dir / "photos" / fn)
                            im = im.convert("RGB")
                            im.thumbnail((720, 720), Image.LANCZOS)
                            im.save(self.data_dir / "thumbs" / th, "JPEG", quality=84, optimize=True)
                        except Exception:
                            pass
                    con.execute(
                        "INSERT INTO photos(city_id,filename,thumb,caption,taken_date,sort,is_cover,created_at) VALUES(?,?,?,?,?,?,?,?)",
                        (cid, fn, th, p.get("caption") or "", p.get("taken_date") or "", int(p.get("sort") or 0),
                         int(p.get("is_cover") or 0), p.get("created_at") or now_iso()))
            elif kind == "moment":
                m = payload.get("moment") or {}
                text = m.get("text") or ""
                title = m.get("title") or "回忆碎片"
                if not text and not title:
                    raise ValueError("回收站里的数据已损坏，无法恢复")
                cid, pid = m.get("city_id"), m.get("photo_id")
                if cid is not None and not con.execute("SELECT 1 FROM cities WHERE id=?", (cid,)).fetchone():
                    cid = None
                if pid is not None and not con.execute("SELECT 1 FROM photos WHERE id=?", (pid,)).fetchone():
                    pid = None
                cur = con.execute(
                    "INSERT INTO moments(date,title,text,city_id,photo_id,source,ref_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (m.get("date") or today_str(), title, text, cid, pid, m.get("source") or "manual", None, now_iso()))
                new_id = int(cur.lastrowid)
            elif kind == "photo":
                p = payload.get("photo") or {}
                city = con.execute("SELECT id,name FROM cities WHERE id=?", (p.get("city_id"),)).fetchone()
                if not city:
                    raise ValueError("这张照片所属的城市已经被删除，无法恢复到原处")
                fn, th = p.get("filename") or "", p.get("thumb") or ""
                if not fn or not ((self.data_dir / "trash" / str(tid) / fn).is_file()
                                  or (self.data_dir / "photos" / fn).is_file()):
                    raise ValueError("照片文件已丢失，无法恢复")
                self._trash_restore_files(tid, row["files"])
                cur = con.execute(
                    "INSERT INTO photos(city_id,filename,thumb,caption,taken_date,sort,is_cover,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (city["id"], fn, th, p.get("caption") or "", p.get("taken_date") or "", int(p.get("sort") or 0),
                     1 if p.get("is_cover") else 0, p.get("created_at") or now_iso()))
                new_id = int(cur.lastrowid)
                if p.get("is_cover"):
                    con.execute("UPDATE photos SET is_cover=0 WHERE city_id=? AND id<>?", (city["id"], new_id))
            else:
                raise ValueError("未知的回收站类型")
            con.execute("DELETE FROM trash WHERE id=?", (tid,))
        self._rm_trash_dir(tid)
        return {"id": new_id, "kind": kind}

    def delete_trash(self, tid: int):
        tid = int(tid)
        with self.conn() as con:
            con.execute("DELETE FROM trash WHERE id=?", (tid,))
        self._rm_trash_dir(tid)

    def empty_trash(self) -> int:
        with self.conn() as con:
            ids = [int(r["id"]) for r in con.execute("SELECT id FROM trash")]
            con.execute("DELETE FROM trash")
        for tid in ids:
            self._rm_trash_dir(tid)
        return len(ids)

    # ── photos ───────────────────────────────────────────────
    def add_photo(self, city_id: int, data: bytes, orig_name: str = "", caption: str = "", client_id: str = "") -> dict:
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("照片太大了（上限 40MB）")
        client_id = (client_id or "").strip()[:64]
        if client_id:
            # a replayed offline upload must not create a duplicate photo
            with self.conn() as con:
                row = con.execute("SELECT * FROM photos WHERE client_id=? ORDER BY id LIMIT 1", (client_id,)).fetchone()
            if row:
                return {"id": row["id"], "city_id": row["city_id"], "filename": row["filename"], "thumb": row["thumb"],
                        "caption": row["caption"], "taken_date": row["taken_date"], "is_cover": row["is_cover"],
                        "sort": row["sort"], "dedup": True}
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
        except Exception:
            raise ValueError("无法识别的图片格式，请使用 JPG / PNG / WebP / HEIC")
        fmt = (im.format or "JPEG").upper()
        ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}.get(fmt)
        taken = ""
        try:
            exif = im.getexif()
            raw = exif.get(36867) or exif.get(306)
            if raw:
                taken = str(raw).strip()[:10].replace(":", "-")
        except Exception:
            taken = ""
        # phone photos often store orientation only in EXIF; rotate pixels before
        # generating the thumbnail (the thumbnail has no EXIF, so it must be upright)
        try:
            im = ImageOps.exif_transpose(im)
        except Exception:
            pass
        # v1.4: always re-encode the stored photo. This caps the longest side at
        # 2560px (smaller files) and strips ALL metadata - notably GPS location,
        # camera serials and embedded thumbnails - so photos never leak where you were.
        keep_alpha = fmt == "PNG" and im.mode in ("RGBA", "LA", "P")
        data, ext = self._encode_photo(im, keep_alpha=keep_alpha)
        base = uuid.uuid4().hex
        filename = f"{base}.{ext}"
        thumb_name = f"{base}.jpg"
        (self.data_dir / "photos" / filename).write_bytes(data)
        thumb = im.convert("RGB")
        thumb.thumbnail((720, 720), Image.LANCZOS)
        thumb.save(self.data_dir / "thumbs" / thumb_name, "JPEG", quality=84, optimize=True)
        with self.conn() as con:
            cnt = con.execute("SELECT COUNT(*) c, COALESCE(MAX(sort),-1) m FROM photos WHERE city_id=?", (city_id,)).fetchone()
            is_cover = 1 if cnt["c"] == 0 else 0
            cur = con.execute(
                "INSERT INTO photos(city_id,filename,thumb,caption,taken_date,sort,is_cover,created_at,client_id) VALUES(?,?,?,?,?,?,?,?,?)",
                (city_id, filename, thumb_name, caption.strip(), taken, cnt["m"] + 1, is_cover, now_iso(), client_id))
            pid = cur.lastrowid
        return {"id": pid, "city_id": city_id, "filename": filename, "thumb": thumb_name,
                "caption": caption.strip(), "taken_date": taken, "is_cover": is_cover, "sort": cnt["m"] + 1}

    def delete_photo(self, pid: int, to_trash: bool = True):
        with self.conn() as con:
            row = con.execute("SELECT * FROM photos WHERE id=?", (pid,)).fetchone()
            if not row:
                return
            if to_trash:
                city = con.execute("SELECT name FROM cities WHERE id=?", (row["city_id"],)).fetchone()
                cap = (row["caption"] or "").strip()
                payload = {"photo": {k: row[k] for k in ("city_id", "filename", "thumb", "caption", "taken_date", "sort", "is_cover", "created_at")}}
                self._trash_add(con, "photo", cap or "照片", f"{city['name'] if city else ''} · {row['created_at'] or ''}".strip(" ·"),
                                payload, [("photos", row["filename"]), ("thumbs", row["thumb"])])
            else:
                for folder, fn in (("photos", row["filename"]), ("thumbs", row["thumb"])):
                    try:
                        (self.data_dir / folder / fn).unlink(missing_ok=True)
                    except OSError:
                        pass
            con.execute("UPDATE moments SET photo_id=NULL WHERE photo_id=?", (pid,))
            con.execute("DELETE FROM photos WHERE id=?", (pid,))
            if row["is_cover"]:
                nxt = con.execute("SELECT id FROM photos WHERE city_id=? ORDER BY sort,id LIMIT 1", (row["city_id"],)).fetchone()
                if nxt:
                    con.execute("UPDATE photos SET is_cover=1 WHERE id=?", (nxt["id"],))

    def set_cover(self, city_id: int, photo_id: int):
        with self.conn() as con:
            con.execute("UPDATE photos SET is_cover=0 WHERE city_id=?", (city_id,))
            con.execute("UPDATE photos SET is_cover=1 WHERE id=? AND city_id=?", (photo_id, city_id))

    def update_photo(self, pid: int, caption: str):
        with self.conn() as con:
            con.execute("UPDATE photos SET caption=? WHERE id=?", (caption.strip(), pid))

    # ── anniversaries ────────────────────────────────────────
    def save_anniversary(self, payload: dict) -> int:
        title = (payload.get("title") or "").strip()
        lunar = 1 if payload.get("lunar") else 0
        lunar_month = int(payload.get("lunarMonth") or payload.get("lunar_month") or 0) if lunar else 0
        lunar_day = int(payload.get("lunarDay") or payload.get("lunar_day") or 0) if lunar else 0
        d = (payload.get("date") or "").strip()
        if lunar:
            if not (1 <= lunar_month <= 12) or not (1 <= lunar_day <= 30):
                raise ValueError("请选择农历月份和日期")
            yearly = 1  # lunar birthdays / festivals always repeat every year
            if not d:
                try:
                    d = lunar_mod.next_lunar_solar(lunar_month, lunar_day, date.today()).isoformat()
                except Exception:
                    d = date.today().isoformat()
            try:
                date.fromisoformat(d)
            except Exception:
                raise ValueError("日期格式不正确")
        else:
            if not title or not d:
                raise ValueError("请填写纪念日名称和日期")
            date.fromisoformat(d)
            yearly = 1 if payload.get("yearly", True) else 0
        if not title:
            raise ValueError("请填写纪念日名称")
        aid = payload.get("id")
        with self.conn() as con:
            if aid:
                con.execute(
                    "UPDATE anniversaries SET title=?,date=?,yearly=?,lunar=?,lunar_month=?,lunar_day=? WHERE id=?",
                    (title, d, yearly, lunar, lunar_month, lunar_day, aid))
            else:
                cur = con.execute(
                    "INSERT INTO anniversaries(title,date,yearly,lunar,lunar_month,lunar_day,created_at) VALUES(?,?,?,?,?,?,?)",
                    (title, d, yearly, lunar, lunar_month, lunar_day, now_iso()))
                aid = cur.lastrowid
        return int(aid)

    def delete_anniversary(self, aid: int):
        with self.conn() as con:
            con.execute("DELETE FROM anniversaries WHERE id=?", (aid,))

    # ── v1.6 sync conflicts ──────────────────────────────────
    def conflict_count(self) -> int:
        with self.conn() as con:
            return int(con.execute("SELECT COUNT(*) c FROM sync_conflicts").fetchone()["c"])

    @staticmethod
    def _conflict_title(tbl, row):
        if tbl == "cities":
            return str(row.get("name") or "城市回忆")
        if tbl == "anniversaries":
            return str(row.get("title") or "纪念日")
        if tbl == "wishes":
            return str(row.get("title") or "愿望")
        if tbl == "plans":
            return str(row.get("title") or "计划")
        if tbl == "notes":
            return str(row.get("text") or "")[:24] or "情话"
        if tbl == "moments":
            return str(row.get("title") or "") or (str(row.get("text") or "")[:24] or "回忆碎片")
        if tbl == "memories":
            return str(row.get("text") or "")[:24] or "回忆碎片"
        if tbl == "daily_answers":
            return f"{row.get('date', '')} 每日一问 · {row.get('author', '')}".strip()
        if tbl == "asks":
            return str(row.get("text") or "")[:24] or "互相出题"
        return "同步内容"

    def list_conflicts(self) -> list:
        with self.conn() as con:
            rows = con.execute("SELECT * FROM sync_conflicts ORDER BY id DESC").fetchall()
        out = []
        for r in rows:
            try:
                local = json.loads(r["local_json"] or "{}")
            except Exception:
                local = {}
            try:
                remote = json.loads(r["remote_json"] or "{}")
            except Exception:
                remote = {}
            out.append({
                "id": r["id"], "tbl": r["tbl"], "uid": r["uid"], "title": r["title"] or "",
                "local": local, "remote": remote,
                "localTs": int(r["local_ts"] or 0), "remoteTs": int(r["remote_ts"] or 0),
                "createdAt": r["created_at"] or "",
                "fields": CONFLICT_COLS.get(r["tbl"], []),
            })
        return out

    def _apply_conflict_values(self, con, tbl, uid, vals: dict, now_ms: int, tags=None):
        cols = CONFLICT_COLS.get(tbl, [])
        sets = []
        params = []
        for c in cols:
            if c in vals:
                v = vals[c]
                if c in ("yearly", "lunar", "lunar_month", "lunar_day", "done", "rating"):
                    v = int(v or 0)
                sets.append(f"{c}=?")
                params.append(v)
        if tbl in ("memories", "notes", "plans") and "city_uid" in vals:
            row = con.execute("SELECT id FROM cities WHERE uid=?", (vals.get("city_uid") or "",)).fetchone()
            sets.append("city_id=?")
            params.append(row["id"] if row else None)
        if tbl == "moments":
            if "city_uid" in vals:
                row = con.execute("SELECT id FROM cities WHERE uid=?", (vals.get("city_uid") or "",)).fetchone()
                sets.append("city_id=?")
                params.append(row["id"] if row else None)
            if "photo_uid" in vals:
                row = con.execute("SELECT id FROM photos WHERE uid=?", (vals.get("photo_uid") or "",)).fetchone()
                sets.append("photo_id=?")
                params.append(row["id"] if row else None)
            if "ref_uid" in vals:
                src = vals.get("source") or "manual"
                table = "plans" if src == "plan" else ("wishes" if src == "wish" else "")
                if table:
                    row = con.execute(f"SELECT id FROM {table} WHERE uid=?", (vals.get("ref_uid") or "",)).fetchone()
                    sets.append("ref_id=?")
                    params.append(row["id"] if row else None)
        sets.append("updated_at=?")
        params.append(now_ms)
        params.append(uid)
        con.execute(f"UPDATE {tbl} SET {', '.join(sets)} WHERE uid=?", params)
        if tbl == "cities" and tags is not None:
            row = con.execute("SELECT id FROM cities WHERE uid=?", (uid,)).fetchone()
            if row:
                cid = row["id"]
                con.execute("DELETE FROM city_tags WHERE city_id=?", (cid,))
                for t in tags:
                    name = str(t).strip()
                    if not name:
                        continue
                    con.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (name,))
                    tid = con.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()["id"]
                    con.execute("INSERT OR IGNORE INTO city_tags(city_id,tag_id) VALUES(?,?)", (cid, tid))

    def resolve_conflict(self, cid: int, choice: str, fields: dict | None = None) -> dict:
        now_ms = _now_ms()
        with self.conn() as con:
            row = con.execute("SELECT * FROM sync_conflicts WHERE id=?", (cid,)).fetchone()
            if not row:
                raise ValueError("这条冲突已经处理过了")
            tbl, uid = row["tbl"], row["uid"]
            try:
                local = json.loads(row["local_json"] or "{}")
                remote = json.loads(row["remote_json"] or "{}")
            except Exception:
                local, remote = {}, {}
            exists = con.execute(f"SELECT id FROM {tbl} WHERE uid=?", (uid,)).fetchone()
            if not exists:
                con.execute("DELETE FROM sync_conflicts WHERE id=?", (cid,))
                return {"remaining": self.conflict_count()}
            if choice == "local":
                con.execute(f"UPDATE {tbl} SET updated_at=? WHERE uid=?", (now_ms, uid))
            elif choice == "remote":
                self._apply_conflict_values(con, tbl, uid, remote, now_ms,
                                            tags=remote.get("tags") if tbl == "cities" else None)
            elif choice == "merge":
                merged = dict(local)
                for k, v in (fields or {}).items():
                    if k in CONFLICT_COLS.get(tbl, []):
                        merged[k] = v
                self._apply_conflict_values(con, tbl, uid, merged, now_ms,
                                            tags=merged.get("tags") if tbl == "cities" else None)
            else:
                raise ValueError("未知的处理方式")
            con.execute("DELETE FROM sync_conflicts WHERE id=?", (cid,))
        return {"remaining": self.conflict_count()}

    # ── v1.6 daily Q&A archive ───────────────────────────────
    def daily_history(self, limit: int = 300) -> list:
        with self.conn() as con:
            rows = con.execute(
                "SELECT date,qid,author,text,created_at FROM daily_answers ORDER BY date DESC, qid DESC, id").fetchall()
        grouped = {}
        order = []
        for r in rows:
            key = (r["date"], int(r["qid"] or 0))
            if key not in grouped:
                grouped[key] = {"date": r["date"], "qid": int(r["qid"] or 0), "answers": []}
                order.append(key)
            grouped[key]["answers"].append({"author": r["author"] or "", "text": r["text"] or "",
                                            "createdAt": r["created_at"] or ""})
        out = [grouped[k] for k in order][:limit]
        for item in out:
            item["both"] = len({a["author"] for a in item["answers"] if (a["text"] or "").strip()}) >= 2
        return out

    # ── wishes ───────────────────────────────────────────────
    def save_wish(self, payload: dict) -> int:
        kind = payload.get("kind") or "todo"
        title = (payload.get("title") or "").strip()
        if not title:
            raise ValueError("请填写愿望内容")
        wid = payload.get("id")
        with self.conn() as con:
            if wid:
                con.execute("UPDATE wishes SET title=? WHERE id=?", (title, wid))
            else:
                cur = con.execute(
                    "INSERT INTO wishes(kind,title,province,lng,lat,done,created_at) VALUES(?,?,?,?,?,0,?)",
                    (kind, title, payload.get("province") or "", payload.get("lng"), payload.get("lat"), now_iso()))
                wid = cur.lastrowid
        return int(wid)

    @staticmethod
    def _linked_moment(con, source, uid, local_id):
        """Find the moment generated by a plan / wish (by global uid first, legacy ref_id fallback)."""
        if uid:
            row = con.execute("SELECT id FROM moments WHERE source=? AND ref_uid=?", (source, uid)).fetchone()
            if row:
                return row
        return con.execute(
            "SELECT id FROM moments WHERE source=? AND COALESCE(ref_uid,'')='' AND ref_id=?",
            (source, local_id)).fetchone()

    @staticmethod
    def _delete_linked_moment(con, source, uid, local_id):
        if uid:
            con.execute("DELETE FROM moments WHERE source=? AND ref_uid=?", (source, uid))
        con.execute("DELETE FROM moments WHERE source=? AND COALESCE(ref_uid,'')='' AND ref_id=?", (source, local_id))

    def set_wish_done(self, wid: int, done: bool, note: str = "", city_id=None, photo_id=None):
        with self.conn() as con:
            w = con.execute("SELECT * FROM wishes WHERE id=?", (wid,)).fetchone()
            if not w:
                raise ValueError("愿望不存在")
            wuid = w["uid"] or ""
            if not done:
                con.execute("UPDATE wishes SET done=0, done_date='' WHERE id=?", (wid,))
                self._delete_linked_moment(con, "wish", wuid, wid)
                return None
            today = today_str()
            con.execute("UPDATE wishes SET done=1, done_date=? WHERE id=?", (today, wid))
            if w["kind"] != "todo":
                return None
            title = f"心愿达成 · {w['title']}"
            text = (note or "").strip() or f"今天，我们完成了「{w['title']}」。"
            cid = int(city_id) if city_id else None
            pid = int(photo_id) if photo_id else None
            if cid is not None and not con.execute("SELECT 1 FROM cities WHERE id=?", (cid,)).fetchone():
                cid = None
            if pid is not None and not con.execute("SELECT 1 FROM photos WHERE id=?", (pid,)).fetchone():
                pid = None
            row = self._linked_moment(con, "wish", wuid, wid)
            if row:
                con.execute("UPDATE moments SET date=?, title=?, text=?, city_id=?, photo_id=?, ref_id=?, ref_uid=? WHERE id=?",
                            (today, title, text, cid, pid, wid, wuid, row["id"]))
                mid = row["id"]
            else:
                cur = con.execute(
                    "INSERT INTO moments(date,title,text,city_id,photo_id,source,ref_id,ref_uid,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (today, title, text, cid, pid, "wish", wid, wuid, now_iso()))
                mid = cur.lastrowid
            return int(mid)

    def delete_wish(self, wid: int):
        with self.conn() as con:
            w = con.execute("SELECT uid FROM wishes WHERE id=?", (wid,)).fetchone()
            self._delete_linked_moment(con, "wish", (w["uid"] if w else "") or "", wid)
            con.execute("DELETE FROM wishes WHERE id=?", (wid,))

    # ── daily question ───────────────────────────────────────
    def save_daily_answer(self, author: str, text: str, date_str: str = "", qid=None) -> dict:
        author = (author or "").strip()
        text = (text or "").strip()
        if not author:
            raise ValueError("请先选择你是谁")
        if not text:
            raise ValueError("答案不能为空呀")
        text = text[:300]
        d = (date_str or "").strip() or today_str()
        try:
            dd = date.fromisoformat(d)
        except ValueError:
            raise ValueError("日期格式错误")
        # v1.8: answers queued offline keep the question (date + qid) the user actually saw
        if qid is None or str(qid).strip() == "":
            qid = self._daily_qid(d=dd)
        else:
            try:
                qid = int(qid)
            except (TypeError, ValueError):
                qid = self._daily_qid(d=dd)
        with self.conn() as con:
            con.execute(
                "INSERT INTO daily_answers(date,qid,author,text,created_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(date,qid,author) DO UPDATE SET text=excluded.text, created_at=excluded.created_at",
                (d, qid, author, text, now_iso()))
        return {"date": d, "qid": qid}

    def skip_daily_question(self):
        today = today_str()
        s = self.settings_map()
        qid = self._daily_qid(s=s)
        with self.conn() as con:
            cnt = con.execute("SELECT COUNT(DISTINCT author) c FROM daily_answers WHERE date=? AND qid=?", (today, qid)).fetchone()["c"]
            if cnt >= 2:
                raise ValueError("今天两个人都答完啦，明天再换题吧")
            if cnt < 2:
                con.execute("DELETE FROM daily_answers WHERE date=? AND qid=?", (today, qid))
            n = 0
            if s.get("daily_skip_date", "") == today:
                try:
                    n = int(s.get("daily_skip_n") or 0)
                except (TypeError, ValueError):
                    n = 0
            n += 1
            self._set_setting("daily_skip_date", today, con)
            self._set_setting("daily_skip_n", n, con)
        return self._daily_qid()

    # ── v1.9 two-person interaction: asks / blind box / wish claim / note reply ──
    def _pair_names(self):
        s = self.settings_map()
        return (s.get("recipient") or "").strip(), (s.get("sender") or "").strip()

    def _box_rounds(self, con, limit: int = 40) -> list:
        rows = con.execute(
            "SELECT id,uid,qid,date,created_at FROM box_rounds ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            out.append({"id": r["id"], "uid": r["uid"] or "", "qid": int(r["qid"] or 0),
                        "date": r["date"] or "", "createdAt": r["created_at"] or "", "answers": []})
        by_uid = {d["uid"]: d for d in out if d["uid"]}
        if by_uid:
            uids = list(by_uid.keys())
            marks = ",".join("?" * len(uids))
            for a in con.execute(
                    f"SELECT round_uid,author,text,created_at FROM box_answers WHERE round_uid IN ({marks}) ORDER BY id", uids):
                d = by_uid.get(a["round_uid"])
                if d is not None:
                    d["answers"].append({"author": a["author"] or "", "text": a["text"] or "",
                                         "createdAt": a["created_at"] or ""})
        return out

    # ── 互相出题 ──
    def save_ask(self, payload: dict) -> int:
        asker = (payload.get("asker") or "").strip()[:40]
        text = (payload.get("text") or "").strip()
        if not asker:
            raise ValueError("请先选择是谁出的题")
        if not text:
            raise ValueError("问题不能为空呀")
        text = text[:120]
        uid = "ak-" + uuid.uuid4().hex
        with self.conn() as con:
            cur = con.execute(
                "INSERT INTO asks(asker,text,answer,answer_by,answered_at,created_at,uid) VALUES(?,?,?,?,?,?,?)",
                (asker, text, "", "", "", now_iso(), uid))
            return int(cur.lastrowid)

    def answer_ask(self, aid: int, author: str, text: str) -> int:
        author = (author or "").strip()[:40]
        text = (text or "").strip()
        if not author:
            raise ValueError("请先选择是谁来回答")
        if not text:
            raise ValueError("答案不能为空呀")
        text = text[:300]
        with self.conn() as con:
            row = con.execute("SELECT * FROM asks WHERE id=?", (aid,)).fetchone()
            if not row:
                raise ValueError("这道题不见了，可能已经被删掉")
            r, s = self._pair_names()
            if author == (row["asker"] or "") and r and s and r != s:
                raise ValueError("不能回答自己出的题，等 TA 来吧")
            if (row["answer_by"] or "") and row["answer_by"] != author:
                raise ValueError(f"这道题已经由 {row['answer_by']} 回答过啦")
            con.execute("UPDATE asks SET answer=?, answer_by=?, answered_at=? WHERE id=?",
                        (text, author, now_iso(), aid))
        return int(aid)

    def delete_ask(self, aid: int):
        with self.conn() as con:
            con.execute("DELETE FROM asks WHERE id=?", (aid,))

    # ── 问答盲盒 ──
    def draw_box(self) -> dict:
        n = len(questions_mod.DAILY_QUESTIONS)
        if n <= 0:
            raise ValueError("题库是空的")
        with self.conn() as con:
            used = [int(r["qid"] or 0) for r in con.execute(
                "SELECT qid FROM box_rounds ORDER BY id DESC LIMIT 24").fetchall()]
            used = [q for q in used if 0 <= q < n]
            pool = [q for q in range(n) if q not in used] or list(range(n))
            qid = random.choice(pool)
            uid = "bx-" + uuid.uuid4().hex
            cur = con.execute("INSERT INTO box_rounds(qid,date,created_at,uid) VALUES(?,?,?,?)",
                              (qid, today_str(), now_iso(), uid))
            rid = int(cur.lastrowid)
        return {"id": rid, "uid": uid, "qid": qid}

    def answer_box(self, rid, author: str, text: str) -> dict:
        author = (author or "").strip()[:40]
        text = (text or "").strip()
        if not author:
            raise ValueError("请先选择你是谁")
        if not text:
            raise ValueError("答案不能为空呀")
        text = text[:300]
        with self.conn() as con:
            row = None
            if isinstance(rid, str) and not str(rid).isdigit():
                row = con.execute("SELECT id,uid FROM box_rounds WHERE uid=?", (rid,)).fetchone()
            else:
                try:
                    row = con.execute("SELECT id,uid FROM box_rounds WHERE id=?", (int(rid),)).fetchone()
                except (TypeError, ValueError):
                    row = None
            if not row:
                raise ValueError("这个盲盒不见了，重新抽一题吧")
            ruid = row["uid"] or ""
            if not ruid:
                ruid = "bx-" + uuid.uuid4().hex
                con.execute("UPDATE box_rounds SET uid=? WHERE id=?", (ruid, row["id"]))
            # deterministic uid: the same person answering the same round on two devices converges
            auid = "ba-" + hashlib.sha1(f"{ruid}|{author}".encode("utf-8")).hexdigest()[:16]
            con.execute(
                "INSERT INTO box_answers(round_uid,author,text,created_at,uid) VALUES(?,?,?,?,?) "
                "ON CONFLICT(uid) DO UPDATE SET text=excluded.text, created_at=excluded.created_at",
                (ruid, author, text, now_iso(), auid))
        return {"round": rid, "author": author}

    def delete_box_round(self, rid: int):
        with self.conn() as con:
            row = con.execute("SELECT uid FROM box_rounds WHERE id=?", (rid,)).fetchone()
            if not row:
                return
            con.execute("DELETE FROM box_answers WHERE round_uid=?", (row["uid"] or "",))
            con.execute("DELETE FROM box_rounds WHERE id=?", (rid,))

    # ── 心愿认领 ──
    def claim_wish(self, wid: int, by: str) -> dict:
        by = (by or "").strip()[:40]
        with self.conn() as con:
            w = con.execute("SELECT id,claimed_by FROM wishes WHERE id=?", (wid,)).fetchone()
            if not w:
                raise ValueError("这个愿望不见了")
            if not by:
                con.execute("UPDATE wishes SET claimed_by='', claimed_at='' WHERE id=?", (wid,))
            elif (w["claimed_by"] or "") != by:
                con.execute("UPDATE wishes SET claimed_by=?, claimed_at=? WHERE id=?", (by, now_iso(), wid))
        return {"id": int(wid), "claimedBy": by}

    # ── 悄悄话回信 ──
    def save_note_reply(self, nid: int, author: str, text: str) -> int:
        author = (author or "").strip()[:40]
        text = (text or "").strip()
        if not author:
            raise ValueError("请先选择是谁来回信")
        if not text:
            raise ValueError("回信不能为空呀")
        text = text[:300]
        with self.conn() as con:
            row = con.execute("SELECT id,author,reply_by FROM notes WHERE id=?", (nid,)).fetchone()
            if not row:
                raise ValueError("这条悄悄话不见了，可能已经被删掉")
            r, s = self._pair_names()
            if author == (row["author"] or "") and r and s and r != s:
                raise ValueError("不能给自己的悄悄话回信，等 TA 来吧")
            if (row["reply_by"] or "") and row["reply_by"] != author:
                raise ValueError(f"这条悄悄话已经由 {row['reply_by']} 回过信啦")
            con.execute("UPDATE notes SET reply=?, reply_by=?, reply_at=? WHERE id=?",
                        (text, author, now_iso(), nid))
        return int(nid)

    # ── moments (回忆碎片) ───────────────────────────────────
    def save_moment(self, payload: dict) -> int:
        title = (payload.get("title") or "").strip()[:80]
        text = (payload.get("text") or "").strip()
        if not text and not title:
            raise ValueError("回忆内容不能为空")
        d = (payload.get("date") or "").strip() or today_str()
        try:
            date.fromisoformat(d)
        except ValueError:
            raise ValueError("日期格式错误")
        source = (payload.get("source") or "manual").strip() or "manual"
        cid = payload.get("city_id") if payload.get("city_id") is not None else payload.get("cityId")
        pid = payload.get("photo_id") if payload.get("photo_id") is not None else payload.get("photoId")
        ref = payload.get("ref_id") if payload.get("ref_id") is not None else payload.get("refId")
        client_id = str(payload.get("client_id") or payload.get("clientId") or "").strip()[:64]
        with self.conn() as con:
            if client_id:
                dup = con.execute("SELECT id FROM moments WHERE client_id=? ORDER BY id LIMIT 1", (client_id,)).fetchone()
                if dup:
                    return int(dup["id"])
            if source == "daily" and ref is not None:
                try:
                    existing = con.execute(
                        "SELECT id FROM moments WHERE source='daily' AND date=? AND ref_id=?",
                        (d, int(ref))).fetchone()
                except (TypeError, ValueError):
                    existing = None
                if existing:
                    return int(existing["id"])
            if cid not in (None, "", 0):
                cid = int(cid)
                if not con.execute("SELECT 1 FROM cities WHERE id=?", (cid,)).fetchone():
                    cid = None
            else:
                cid = None
            if pid not in (None, "", 0):
                pid = int(pid)
                if not con.execute("SELECT 1 FROM photos WHERE id=?", (pid,)).fetchone():
                    pid = None
            else:
                pid = None
            cur = con.execute(
                "INSERT INTO moments(date,title,text,city_id,photo_id,source,ref_id,created_at,client_id) VALUES(?,?,?,?,?,?,?,?,?)",
                (d, title or "回忆碎片", text, cid, pid, source, int(ref) if ref is not None else None, now_iso(), client_id))
            return int(cur.lastrowid)

    def delete_moment(self, mid: int, to_trash: bool = True):
        with self.conn() as con:
            row = con.execute("SELECT * FROM moments WHERE id=?", (mid,)).fetchone()
            if not row:
                return
            # linked moments (plan / wish / daily) belong to their source row and are removed with it
            if to_trash and (row["source"] or "manual") == "manual":
                payload = {"moment": {k: row[k] for k in ("date", "title", "text", "source", "city_id", "photo_id")}}
                sub = " · ".join(x for x in (row["date"] or "", (row["text"] or "")[:40]) if x)
                self._trash_add(con, "moment", row["title"] or "回忆碎片", sub, payload, None)
            con.execute("DELETE FROM moments WHERE id=?", (mid,))

    # ── notes ────────────────────────────────────────────────
    def save_note(self, payload: dict) -> int:
        text = (payload.get("text") or "").strip()
        if not text:
            raise ValueError("情话不能为空呀")
        author = (payload.get("author") or "").strip()
        d = (payload.get("date") or "").strip() or today_str()
        city_id = payload.get("city_id") or None
        nid = payload.get("id")
        client_id = str(payload.get("client_id") or payload.get("clientId") or "").strip()[:64]
        with self.conn() as con:
            if client_id and not nid:
                dup = con.execute("SELECT id FROM notes WHERE client_id=? ORDER BY id LIMIT 1", (client_id,)).fetchone()
                if dup:
                    return int(dup["id"])
            if nid:
                con.execute("UPDATE notes SET author=?,text=?,date=?,city_id=? WHERE id=?", (author, text, d, city_id, nid))
            else:
                cur = con.execute("INSERT INTO notes(author,text,date,city_id,created_at,client_id) VALUES(?,?,?,?,?,?)",
                                  (author, text, d, city_id, now_iso(), client_id))
                nid = cur.lastrowid
        return int(nid)

    def delete_note(self, nid: int):
        with self.conn() as con:
            con.execute("DELETE FROM notes WHERE id=?", (nid,))

    # ── pet ──────────────────────────────────────────────────
    def pet_action(self, action: str) -> dict:
        s = self.settings_map()
        happy = int(s.get("pet_happiness") or 0)
        pats = int(s.get("pet_pats") or 0)
        msg = ""
        with self.conn() as con:
            if action == "feed":
                already = s.get("pet_last_fed") == today_str()
                if already:
                    msg = "今天已经喂过啦，明天再来吧～"
                else:
                    happy = min(100, happy + 12)
                    self._set_setting("pet_last_fed", today_str(), con)
                    self._set_setting("pet_happiness", happy, con)
                    msg = "啊呜～好好吃！团子开心地转了个圈"
            elif action == "pat":
                pats += 1
                happy = min(100, happy + 2)
                self._set_setting("pet_pats", pats, con)
                self._set_setting("pet_happiness", happy, con)
                msg = ["喵～再摸摸我嘛", "今天也要开开心心哦", "想和你一起出去玩", "你们要一直在一起呀"][pats % 4]
            else:
                msg = "团子歪了歪头"
        pet = self.pet_state()
        pet["message"] = msg
        return pet


    # ── plans (共享日历 / 约会计划) ───────────────────────────
    def save_plan(self, payload: dict) -> int:
        title = (payload.get("title") or "").strip()[:80]
        d = (payload.get("date") or "").strip()
        if not title or not d:
            raise ValueError("请填写计划名称和日期")
        try:
            date.fromisoformat(d)
        except ValueError:
            raise ValueError("日期格式错误")
        time_s = (payload.get("time") or "").strip()[:5]
        place = (payload.get("place") or "").strip()[:80]
        note = (payload.get("note") or "").strip()[:500]
        cid = payload.get("cityId") if payload.get("cityId") is not None else payload.get("city_id")
        pid = payload.get("id")
        with self.conn() as con:
            if cid not in (None, "", 0):
                cid = int(cid)
                if not con.execute("SELECT 1 FROM cities WHERE id=?", (cid,)).fetchone():
                    cid = None
            else:
                cid = None
            if pid:
                con.execute("UPDATE plans SET title=?,date=?,time=?,place=?,city_id=?,note=? WHERE id=?",
                            (title, d, time_s, place, cid, note, int(pid)))
                return int(pid)
            cur = con.execute(
                "INSERT INTO plans(title,date,time,place,city_id,note,done,created_at) VALUES(?,?,?,?,?,?,0,?)",
                (title, d, time_s, place, cid, note, now_iso()))
            return int(cur.lastrowid)

    def set_plan_done(self, pid: int, done: bool, note: str = ""):
        with self.conn() as con:
            p = con.execute("SELECT * FROM plans WHERE id=?", (pid,)).fetchone()
            if not p:
                raise ValueError("计划不存在")
            puid = p["uid"] or ""
            if not done:
                con.execute("UPDATE plans SET done=0, done_date='' WHERE id=?", (pid,))
                self._delete_linked_moment(con, "plan", puid, pid)
                return None
            today = today_str()
            con.execute("UPDATE plans SET done=1, done_date=? WHERE id=?", (today, pid))
            title = p["title"]
            text = (note or "").strip() or (p["note"] or "").strip() or f"今天，我们完成了计划「{title}」。"
            row = self._linked_moment(con, "plan", puid, pid)
            if row:
                con.execute("UPDATE moments SET date=?, title=?, text=?, city_id=?, ref_id=?, ref_uid=? WHERE id=?",
                            (today, title, text, p["city_id"], pid, puid, row["id"]))
                mid = row["id"]
            else:
                cur = con.execute(
                    "INSERT INTO moments(date,title,text,city_id,source,ref_id,ref_uid,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (today, title, text, p["city_id"], "plan", pid, puid, now_iso()))
                mid = cur.lastrowid
            return int(mid)

    def delete_plan(self, pid: int):
        with self.conn() as con:
            p = con.execute("SELECT uid FROM plans WHERE id=?", (pid,)).fetchone()
            self._delete_linked_moment(con, "plan", (p["uid"] if p else "") or "", pid)
            con.execute("DELETE FROM plans WHERE id=?", (pid,))

    # ── wrapped (年度回顾) ───────────────────────────────────
    def wrapped(self, year=None) -> dict:
        st = self.get_state()
        today = date.today()
        try:
            year = int(year or today.year)
        except (TypeError, ValueError):
            year = today.year
        ys = str(year)
        start_s = st["settings"].get("startDate", "")
        try:
            sd = date.fromisoformat(start_s)
            y_start = date(year, 1, 1)
            y_end = min(date(year, 12, 31), today)
            first = max(sd, y_start)
            days_year = max(0, (y_end - first).days + 1) if first <= y_end else 0
        except Exception:
            days_year = 0
        cities = [c for c in st["cities"] if (c.get("date") or "").startswith(ys)]
        ordered = sorted(cities, key=lambda c: c.get("date") or "")
        km = 0.0
        for i in range(1, len(ordered)):
            if ordered[i].get("lng") is not None and ordered[i - 1].get("lng") is not None:
                km += haversine_km((ordered[i - 1]["lng"], ordered[i - 1]["lat"]), (ordered[i]["lng"], ordered[i]["lat"]))
        photos = sum(len(c.get("photos") or []) for c in cities)
        moments = [m for m in st["moments"] if (m.get("date") or "").startswith(ys)]
        notes = [n for n in st["notes"] if (n.get("date") or "").startswith(ys)]
        wishes_done = [w for w in st["wishes"] if w.get("done") and (w.get("done_date") or "").startswith(ys)]
        with self.conn() as con:
            rows = con.execute(
                "SELECT date, COUNT(DISTINCT author) c FROM daily_answers WHERE date LIKE ? GROUP BY date",
                (ys + "-%",)).fetchall()
            ans_rows = con.execute("SELECT text FROM daily_answers WHERE date LIKE ?", (ys + "-%",)).fetchall()
        daily_days = sum(1 for r in rows if r["c"] >= 2)
        both_dates = sorted(r["date"] for r in rows if r["c"] >= 2)
        # v1.8 annual report metrics: longest Q&A streak, words written, monthly footprint
        longest, run, prev_d, run_start, best_range = 0, 0, None, None, None
        for ds in both_dates:
            try:
                dd = date.fromisoformat(ds)
            except ValueError:
                continue
            if prev_d is not None and (dd - prev_d).days == 1:
                run += 1
            else:
                run, run_start = 1, dd
            if run > longest:
                longest, best_range = run, (run_start.isoformat(), ds)
            prev_d = dd
        word_count = 0
        for c in cities:
            word_count += len("".join(str(c.get("story") or "").split()))
            for m in (c.get("memories") or []):
                word_count += len("".join(str(m.get("text") or "").split()))
        for m in moments:
            word_count += len("".join((str(m.get("title") or "") + str(m.get("text") or "")).split()))
        for n in notes:
            word_count += len("".join(str(n.get("text") or "").split()))
        for w in wishes_done:
            word_count += len("".join(str(w.get("title") or "").split()))
        for r in ans_rows:
            word_count += len("".join(str(r["text"] or "").split()))
        by_month = [0] * 12
        def _bump(ds, n=1):
            ds = str(ds or "")
            if len(ds) >= 7 and ds[5:7].isdigit():
                mi = int(ds[5:7]) - 1
                if 0 <= mi < 12:
                    by_month[mi] += n
        for c in cities:
            _bump(c.get("date"))
        for m in moments:
            _bump(m.get("date"))
        for n in notes:
            _bump(n.get("date"))
        for w in wishes_done:
            _bump(w.get("done_date"))
        for ds in both_dates:
            _bump(ds)
        best_month = None
        for i, cnt in enumerate(by_month):
            if cnt > 0 and (best_month is None or cnt > best_month["count"]):
                best_month = {"month": i + 1, "count": cnt}
        record_dates = {str(x)[:10] for x in
                        [c.get("date") for c in cities] + [m.get("date") for m in moments]
                        + [n.get("date") for n in notes] + [w.get("done_date") for w in wishes_done]
                        + [r["date"] for r in rows] if len(str(x or "")) >= 10}
        tags = Counter(t for c in cities for t in (c.get("tags") or []))
        best = None
        for c in cities:
            if best is None or (c.get("rating") or 0) > (best.get("rating") or 0):
                best = c
        countries = sorted({country_of(c.get("province")) for c in cities if country_of(c.get("province"))})
        provinces = sorted({c.get("province") for c in cities if c.get("province")})
        year_set = {(c.get("date") or "")[:4] for c in st["cities"]} | {(m.get("date") or "")[:4] for m in st["moments"]} | {(n.get("date") or "")[:4] for n in st["notes"]} | {str(today.year)}
        years = sorted([y for y in year_set if y.isdigit() and len(y) == 4], reverse=True)
        return {
            "year": year, "years": years, "daysTogether": days_year,
            "cityCount": len(cities),
            "cities": [{"name": c["name"], "date": c["date"], "province": c.get("province", "")} for c in ordered],
            "countryCount": len(countries), "countries": countries, "provinceCount": len(provinces),
            "photoCount": photos, "momentCount": len(moments), "wishDoneCount": len(wishes_done),
            "wishesDone": [w["title"] for w in wishes_done], "noteCount": len(notes), "dailyDays": daily_days,
            "km": round(km), "topTags": [t for t, _ in tags.most_common(6)],
            "bestCity": ({"name": best["name"], "date": best["date"], "rating": best["rating"], "story": best.get("story") or ""} if best else None),
            "topMoments": [{"title": m.get("title") or "回忆碎片", "text": m.get("text") or "", "date": m.get("date") or ""} for m in moments[:3]],
            "wordCount": word_count, "longestStreak": longest,
            "longestStreakRange": list(best_range) if best_range else [],
            "recordDays": len(record_dates), "byMonth": by_month, "bestMonth": best_month,
            "firstCity": ordered[0]["name"] if ordered else "", "lastCity": ordered[-1]["name"] if ordered else "",
        }

    # ── search ───────────────────────────────────────────────
    @staticmethod
    def _like(q: str) -> str:
        return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

    def search(self, q, limit: int = 40) -> list:
        q = (q or "").strip()
        if not q:
            return []
        like = self._like(q)
        out = []
        with self.conn() as con:
            for r in con.execute(
                "SELECT c.id,c.name,c.province,c.date,c.story FROM cities c WHERE c.name LIKE ? ESCAPE '\\' "
                "OR c.province LIKE ? ESCAPE '\\' OR c.story LIKE ? ESCAPE '\\' "
                "OR EXISTS (SELECT 1 FROM memories m WHERE m.city_id=c.id AND m.text LIKE ? ESCAPE '\\') "
                "OR EXISTS (SELECT 1 FROM tags t JOIN city_tags ct ON ct.tag_id=t.id WHERE ct.city_id=c.id AND t.name LIKE ? ESCAPE '\\') "
                "ORDER BY c.date DESC LIMIT ?", (like, like, like, like, like, limit)):
                out.append({"type": "city", "id": r["id"], "title": r["name"],
                            "sub": f"{r['province'] or ''} · {r['date'] or ''}", "date": r["date"] or "",
                            "text": (r["story"] or "")[:80]})
            for r in con.execute(
                "SELECT m.id,m.title,m.text,m.date,c.name AS city_name FROM moments m LEFT JOIN cities c ON c.id=m.city_id "
                "WHERE m.title LIKE ? ESCAPE '\\' OR m.text LIKE ? ESCAPE '\\' ORDER BY m.date DESC LIMIT ?", (like, like, limit)):
                out.append({"type": "moment", "id": r["id"], "title": r["title"] or "回忆碎片",
                            "sub": f"{r['city_name'] or '回忆'} · {r['date'] or ''}", "date": r["date"] or "",
                            "text": (r["text"] or "")[:80]})
            for r in con.execute(
                "SELECT id,author,text,date FROM notes WHERE text LIKE ? ESCAPE '\\' OR author LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?",
                (like, like, limit)):
                out.append({"type": "note", "id": r["id"], "title": "情话 · " + (r["author"] or "匿名"),
                            "sub": r["date"] or "", "date": r["date"] or "", "text": (r["text"] or "")[:80]})
            for r in con.execute("SELECT id,title,done,done_date FROM wishes WHERE title LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?", (like, limit)):
                out.append({"type": "wish", "id": r["id"], "title": r["title"],
                            "sub": "已实现" if r["done"] else "愿望单", "date": r["done_date"] or "", "text": ""})
            for r in con.execute(
                "SELECT id,title,date,place,note FROM plans WHERE title LIKE ? ESCAPE '\\' OR place LIKE ? ESCAPE '\\' "
                "OR note LIKE ? ESCAPE '\\' ORDER BY date DESC LIMIT ?", (like, like, like, limit)):
                out.append({"type": "plan", "id": r["id"], "title": r["title"],
                            "sub": f"{r['date'] or ''} {r['place'] or ''}".strip(), "date": r["date"] or "",
                            "text": (r["note"] or "")[:80]})
        out.sort(key=lambda x: (x.get("date") or "", {"city": 2, "moment": 1}.get(x["type"], 0)), reverse=True)
        return out[:limit]

    # ── backup ───────────────────────────────────────────────
    def _backup_manifest(self) -> dict:
        with self.conn() as con:
            def cnt(table):
                try:
                    return con.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
                except Exception:
                    return 0
            return {
                "app": APP_TITLE,
                "version": VERSION,
                "created_at": now_iso(),
                "cities": cnt("cities"), "photos": cnt("photos"), "moments": cnt("moments"),
                "notes": cnt("notes"), "wishes": cnt("wishes"), "anniversaries": cnt("anniversaries"), "plans": cnt("plans"),
                "asks": cnt("asks"), "boxRounds": cnt("box_rounds"),
            }

    def _write_backup_zip(self, out: Path):
        out.parent.mkdir(parents=True, exist_ok=True)
        snap = self.data_dir / "backups" / f".snap_{uuid.uuid4().hex}.db"
        tmp_out = out.with_name(out.name + ".part")
        src = sqlite3.connect(str(self.db_path))
        dst = sqlite3.connect(str(snap))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        try:
            manifest = self._backup_manifest()
            with zipfile.ZipFile(tmp_out, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(snap, "our.db")
                zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                for sub in ("photos", "thumbs"):
                    folder = self.data_dir / sub
                    for f in sorted(folder.iterdir()):
                        if f.is_file():
                            zf.write(f, f"{sub}/{f.name}")
            os.replace(tmp_out, out)
        finally:
            try:
                snap.unlink()
            except OSError:
                pass
            try:
                if tmp_out.exists():
                    tmp_out.unlink()
            except OSError:
                pass

    def export_backup(self) -> dict:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"恋爱日志备份_{stamp}.zip"
        out = self.data_dir / "backups" / filename
        self._write_backup_zip(out)
        return {"filename": filename, "path": str(out), "size": out.stat().st_size}

    def backup_zip_bytes(self) -> bytes:
        """Build a full backup zip in memory (used for cloud backups)."""
        tmpdir = Path(tempfile.mkdtemp(prefix="olu_bk_"))
        try:
            out = tmpdir / "backup.zip"
            self._write_backup_zip(out)
            return out.read_bytes()
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def last_backup_info(self) -> dict:
        newest, newest_path = 0.0, ""
        for folder in (self.data_dir / "backups", self.data_dir / "backups" / "auto"):
            if not folder.exists():
                continue
            for f in folder.glob("*.zip"):
                try:
                    mt = f.stat().st_mtime
                except OSError:
                    continue
                if mt > newest:
                    newest, newest_path = mt, f.name
        return {
            "lastBackupAt": datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M:%S") if newest else "",
            "lastBackupName": newest_path,
            "autoKeep": BACKUP_KEEP,
        }

    def import_backup(self, data: bytes) -> dict:
        if len(data) > 500 * 1024 * 1024:
            raise ValueError("备份文件过大")
        max_total = 2 * 1024 * 1024 * 1024
        max_files = 30000
        tmp = Path(tempfile.mkdtemp(prefix="olu_import_"))
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()
                names = zf.namelist()
                if "our.db" not in names:
                    raise ValueError("备份文件无效：缺少 our.db")
                if len(infos) > max_files:
                    raise ValueError("备份文件包含过多文件，已拒绝导入")
                total = 0
                for info in infos:
                    n = info.filename
                    if n.startswith("/") or "\\" in n or ".." in Path(n).parts:
                        raise ValueError("备份文件包含非法路径")
                    total += max(0, info.file_size)
                    if total > max_total:
                        raise ValueError("备份解压后体积过大（上限 2GB），已拒绝导入")
                    if info.file_size > 600 * 1024 * 1024:
                        raise ValueError("备份内单个文件过大，已拒绝导入")
                zf.extractall(tmp)
            test = sqlite3.connect(str(tmp / "our.db"))
            try:
                ok = test.execute("SELECT COUNT(*) FROM settings").fetchone()[0]
            finally:
                test.close()
            if not ok:
                raise ValueError("备份数据库内容异常")
            old_dev_id = self._get_setting("sync_device_id", "")
            old_dev_name = self._get_setting("sync_device_name", "")
            self.export_backup()
            # restore through SQLite backup API so WAL / open connections stay consistent
            src = sqlite3.connect(str(tmp / "our.db"))
            dst = sqlite3.connect(str(self.db_path))
            try:
                src.backup(dst)
                dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                dst.close()
                src.close()
            # old backups may not contain the newer tables (moments / daily_answers)
            self._init_db()
            self._migrate_password()
            # keep this device's own sync identity: importing the partner's backup must
            # not clone their device id (two devices would overwrite the same snapshot)
            if old_dev_id:
                self._set_setting("sync_device_id", old_dev_id)
            if old_dev_name:
                self._set_setting("sync_device_name", old_dev_name)
            self._ensure_sync_identity()
            for sub in ("photos", "thumbs"):
                folder = self.data_dir / sub
                src_dir = tmp / sub
                keep = set()
                if src_dir.exists():
                    for f in src_dir.iterdir():
                        if f.is_file():
                            shutil.copy2(f, folder / f.name)
                            keep.add(f.name)
                # only remove local files that are not part of the imported backup
                for f in folder.iterdir():
                    if f.is_file() and f.name not in keep:
                        try:
                            f.unlink(missing_ok=True)
                        except OSError:
                            pass
            # recycle bin files are not part of backups: drop stale local trash folders
            trash_dir = self.data_dir / "trash"
            if trash_dir.is_dir():
                for t in trash_dir.iterdir():
                    try:
                        if t.is_dir():
                            for f in t.iterdir():
                                if f.is_file():
                                    f.unlink(missing_ok=True)
                            t.rmdir()
                    except OSError:
                        pass
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return self.get_state()
