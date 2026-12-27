# -*- coding: utf-8 -*-
"""Two-device sync through a shared location: a cloud-drive folder, or a WebDAV server.

Layout inside the shared location::

    devices/<device_id>.json        full snapshot of one device (rows + tombstones + settings)
    devices/<device_id>.meta.json   tiny file so peers can be listed cheaply
    blobs/<sha1>                    content-addressed photo / thumbnail files

When end-to-end encryption is enabled (``sync_e2ee.json`` present, see ``e2ee.py``)
every file above is stored with an extra ``.enc`` suffix and encrypted with AES-256-GCM:

    devices/<device_id>.json.enc
    devices/<device_id>.meta.json.enc
    blobs/<sha1>.enc

Merge rules
-----------
* every synced row has a stable ``uid`` and a millisecond ``updated_at`` (maintained by
  SQLite triggers in ``store.py``); the newest write wins;
* deletions are recorded in ``sync_tombstones`` so a delete on one device also deletes
  the row on the other device (unless the other device edited it later);
* foreign keys travel as ``*_uid`` and are mapped back to local integer ids on import;
* photos are copied through the content-addressed ``blobs`` folder.
"""
from __future__ import annotations

import base64
import email.utils
import hashlib
import json
import os
import re
import shutil
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import e2ee
from store import BACKUP_KEEP, CONFLICT_COLS, SYNC_SETTING_KEYS, SYNC_TABLES, VERSION, now_iso

SNAPSHOT_VERSION = 1
AUTO_INTERVAL = 20.0
WEBDAV_INTERVAL = 30.0
DAV_NS = "DAV:"

TABLE_COLS = {
    "cities": ["uid", "name", "province", "lng", "lat", "date", "story", "rating", "created_at", "updated_at"],
    "photos": ["uid", "filename", "thumb", "caption", "taken_date", "sort", "is_cover", "created_at", "updated_at"],
    "memories": ["uid", "date", "text", "sort", "updated_at"],
    "anniversaries": ["uid", "title", "date", "yearly", "lunar", "lunar_month", "lunar_day", "created_at", "updated_at"],
    "wishes": ["uid", "kind", "title", "province", "lng", "lat", "done", "done_date", "claimed_by", "claimed_at", "created_at", "updated_at"],
    "notes": ["uid", "author", "text", "date", "reply", "reply_by", "reply_at", "created_at", "updated_at"],
    "moments": ["uid", "date", "title", "text", "source", "ref_id", "ref_uid", "created_at", "updated_at"],
    "daily_answers": ["uid", "date", "qid", "author", "text", "created_at", "updated_at"],
    "plans": ["uid", "title", "date", "time", "place", "note", "done", "done_date", "created_at", "updated_at"],
    "asks": ["uid", "asker", "text", "answer", "answer_by", "answered_at", "created_at", "updated_at"],
    "box_rounds": ["uid", "qid", "date", "created_at", "updated_at"],
    "box_answers": ["uid", "round_uid", "author", "text", "created_at", "updated_at"],
}


def _ms() -> int:
    return int(time.time() * 1000)


def pick_folder() -> str:
    """Native folder picker (Windows PowerShell). Returns '' when cancelled/unavailable."""
    try:
        import subprocess
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$f.Description = 'Choose a folder for syncing Our Story'; "
            "$f.ShowNewFolderButton = $true; "
            "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($f.SelectedPath) }"
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                           capture_output=True, text=True, timeout=180, creationflags=flags)
        return (r.stdout or "").strip()
    except Exception:
        return ""


# ── storage backends ─────────────────────────────────────────
class FolderBackend:
    """A local (cloud-drive synced) folder."""
    kind = "folder"

    def __init__(self, root):
        self.root = Path(root)

    def location(self) -> str:
        return str(self.root)

    def ensure_dirs(self):
        (self.root / "devices").mkdir(parents=True, exist_ok=True)
        (self.root / "blobs").mkdir(parents=True, exist_ok=True)

    def ensure_subdir(self, rel: str):
        (self.root / rel).mkdir(parents=True, exist_ok=True)

    def list_entries(self, rel_dir: str) -> dict:
        d = self.root / rel_dir
        out = {}
        if not d.is_dir():
            return out
        for f in d.iterdir():
            if not f.is_file():
                continue
            try:
                out[f.name] = f.stat().st_mtime
            except OSError:
                out[f.name] = 0.0
        return out

    def list_files(self, rel_dir: str) -> list:
        return list(self.list_entries(rel_dir).keys())

    def exists(self, rel: str) -> bool:
        return (self.root / rel).is_file()

    def read_bytes(self, rel: str) -> bytes:
        p = self.root / rel
        if not p.is_file():
            raise FileNotFoundError(rel)
        return p.read_bytes()

    def write_bytes(self, rel: str, data: bytes):
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, target)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def delete(self, rel: str):
        try:
            (self.root / rel).unlink(missing_ok=True)
        except OSError:
            pass


class WebDAVBackend:
    """A WebDAV server (Nutstore / Nextcloud / ownCloud / Synology / ...)."""
    kind = "webdav"

    def __init__(self, url: str, user: str, password: str, remote_dir: str = "恋爱日志", timeout: int = 25,
                 insecure: bool = False):
        base = (url or "").strip()
        if not re.match(r"^https?://", base, re.I):
            raise ValueError("WebDAV 地址需要以 https:// 或 http:// 开头，例如 https://dav.jianguoyun.com/dav/")
        self.base = base.rstrip("/") + "/"
        self.user = (user or "").strip()
        self.password = password or ""
        if not self.user:
            raise ValueError("请先填写 WebDAV 账号")
        if not self.password:
            raise ValueError("请先填写 WebDAV 应用密码")
        segs = [s for s in (remote_dir or "恋爱日志").replace("\\", "/").strip("/").split("/") if s]
        self.remote_dir = "/".join(segs) or "恋爱日志"
        self.timeout = timeout
        token = base64.b64encode(f"{self.user}:{self.password}".encode("utf-8")).decode("ascii")
        self._auth = "Basic " + token
        self._ensured = set()
        # optional: allow self-signed / untrusted certificates (self-hosted NAS etc.)
        self.insecure = bool(insecure)
        self._ssl_ctx = ssl._create_unverified_context() if (self.insecure and base.lower().startswith("https://")) else None

    def location(self) -> str:
        host = urllib.parse.urlparse(self.base).netloc
        return f"webdav://{host}/{self.remote_dir}"

    # ── low level ──
    def _quote_path(self, rel: str) -> str:
        parts = []
        for seg in [self.remote_dir] + [s for s in (rel or "").split("/") if s]:
            parts.extend(urllib.parse.quote(p, safe="") for p in seg.split("/") if p)
        return self.base + "/".join(parts)

    def _url(self, rel: str = "", is_dir: bool = False) -> str:
        u = self._quote_path(rel)
        if is_dir and not u.endswith("/"):
            u += "/"
        return u

    def _req(self, method: str, url: str, data: bytes = None, headers: dict = None) -> tuple:
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", self._auth)
        req.add_header("User-Agent", "OurStory-Sync/1.5")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            kw = {"timeout": self.timeout}
            if self._ssl_ctx is not None:
                kw["context"] = self._ssl_ctx
            with urllib.request.urlopen(req, **kw) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read()
            except Exception:
                pass
            return e.code, body
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            raise ConnectionError(f"无法连接 WebDAV 服务器：{reason}")
        except Exception as e:
            raise ConnectionError(f"无法连接 WebDAV 服务器：{e}")

    @staticmethod
    def _friendly(code: int) -> str:
        if code == 401:
            return "WebDAV 账号或应用密码不正确（401），请检查账号和第三方应用密码"
        if code == 403:
            return "WebDAV 服务器拒绝访问（403），请检查账号权限"
        if code == 404:
            return "WebDAV 路径不存在（404），请检查服务器地址"
        if code == 507:
            return "WebDAV 网盘空间不足（507）"
        if code >= 500:
            return f"WebDAV 服务器暂时不可用（{code}）"
        return f"WebDAV 请求失败（{code}）"

    def _mkcol(self, rel: str):
        code, _ = self._req("MKCOL", self._url(rel, is_dir=True))
        return code

    def _ensure_remote_root(self):
        acc = []
        for seg in self.remote_dir.split("/"):
            acc.append(seg)
            key = "root:" + "/".join(acc)
            if key in self._ensured:
                continue
            u = self.base + "/".join(urllib.parse.quote(p, safe="") for p in "/".join(acc).split("/")) + "/"
            code, _ = self._req("MKCOL", u)
            if code in (200, 201, 204, 301, 302, 405):
                self._ensured.add(key)
            elif code in (401, 403):
                raise ValueError(self._friendly(code))
            else:
                raise ValueError(f"无法创建 WebDAV 远程目录「{self.remote_dir}」：{self._friendly(code)}")

    def ensure_dirs(self):
        self._ensure_remote_root()
        for sub in ("devices", "blobs"):
            key = "sub:" + sub
            if key in self._ensured:
                continue
            code = self._mkcol(sub)
            if code in (200, 201, 204, 301, 302, 405):
                self._ensured.add(key)
            elif code in (401, 403):
                raise ValueError(self._friendly(code))
            elif code == 409:
                raise ValueError("WebDAV 远程目录无法创建（409），请检查路径是否可写")
            else:
                raise ValueError(self._friendly(code))

    def ensure_subdir(self, rel: str):
        rel = (rel or "").strip("/")
        if not rel:
            return
        self._ensure_remote_root()
        key = "sub:" + rel
        if key in self._ensured:
            return
        code = self._mkcol(rel)
        if code in (200, 201, 204, 301, 302, 405):
            self._ensured.add(key)
        elif code in (401, 403, 409):
            raise ValueError(self._friendly(code))
        else:
            raise ValueError(self._friendly(code))

    def list_entries(self, rel_dir: str) -> dict:
        out = {}
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<d:propfind xmlns:d="DAV:"><d:prop>'
            "<d:resourcetype/><d:getcontentlength/><d:getlastmodified/>"
            "</d:prop></d:propfind>"
        ).encode("utf-8")
        code, data = self._req("PROPFIND", self._url(rel_dir, is_dir=True), data=body,
                               headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"})
        if code == 404:
            return out
        if code in (401, 403):
            raise ValueError(self._friendly(code))
        if code not in (200, 207):
            raise ValueError(self._friendly(code))
        try:
            root = ET.fromstring(data)
        except Exception:
            return out
        ns = {"d": DAV_NS}
        for resp in root.findall("d:response", ns):
            href = (resp.findtext("d:href", default="", namespaces=ns) or "").strip()
            if not href:
                continue
            path = urllib.parse.unquote(href)
            name = path.rstrip("/").split("/")[-1]
            if not name:
                continue
            prop = resp.find("d:propstat/d:prop", ns)
            if prop is None:
                continue
            if prop.find("d:resourcetype/d:collection", ns) is not None:
                continue
            mt = 0.0
            lm = prop.findtext("d:getlastmodified", default="", namespaces=ns)
            if lm:
                try:
                    mt = email.utils.parsedate_to_datetime(lm).timestamp()
                except Exception:
                    mt = 0.0
            out[name] = mt
        return out

    def list_files(self, rel_dir: str) -> list:
        return list(self.list_entries(rel_dir).keys())

    def exists(self, rel: str) -> bool:
        code, _ = self._req("HEAD", self._url(rel))
        if code in (200, 204, 207):
            return True
        if code == 404:
            return False
        if code in (401, 403):
            raise ValueError(self._friendly(code))
        if code == 405:  # some servers do not allow HEAD
            code2, _ = self._req("PROPFIND", self._url(rel), data=b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>',
                                 headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"})
            return code2 in (200, 207)
        return False

    def read_bytes(self, rel: str) -> bytes:
        code, data = self._req("GET", self._url(rel))
        if code == 200:
            return data
        if code == 404:
            raise FileNotFoundError(rel)
        if code in (401, 403):
            raise ValueError(self._friendly(code))
        raise ValueError(self._friendly(code))

    def write_bytes(self, rel: str, data: bytes):
        url = self._url(rel)
        code, _ = self._req("PUT", url, data=data, headers={"Content-Type": "application/octet-stream"})
        if code == 409:
            self._ensured.clear()
            self.ensure_dirs()
            parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
            if parent and parent not in ("devices", "blobs"):
                try:
                    self.ensure_subdir(parent)
                except Exception:
                    pass
            code, _ = self._req("PUT", url, data=data, headers={"Content-Type": "application/octet-stream"})
        if code in (200, 201, 204, 207):
            return
        if code in (401, 403, 404, 507) or code >= 500:
            raise ValueError(self._friendly(code))
        raise ValueError(self._friendly(code))

    def delete(self, rel: str):
        code, _ = self._req("DELETE", self._url(rel))
        if code in (200, 202, 204, 404):
            return
        if code in (401, 403):
            raise ValueError(self._friendly(code))


def _snapshot_name(device_id: str, enc: bool) -> str:
    return f"{device_id}.json" + (".enc" if enc else "")


def _meta_name(device_id: str, enc: bool) -> str:
    return f"{device_id}.meta.json" + (".enc" if enc else "")


class SyncEngine:
    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._sha_cache: dict = {}
        self._last_stamp = None
        self._last_gc = 0.0
        self._ensured: set = set()
        self._logs: list = []
        self._last_ok = 0
        self.on_change = None  # optional callback invoked after remote changes were applied

    # ── logging (v1.6 diagnostics) ───────────────────────────
    def _log(self, kind: str, msg: str):
        entry = {"t": now_iso(), "kind": kind, "msg": str(msg)[:300]}
        try:
            self._logs.append(entry)
            if len(self._logs) > 200:
                del self._logs[:-200]
        except Exception:
            pass
        try:
            path = self.store.data_dir / "sync.log"
            if path.exists() and path.stat().st_size > 200 * 1024:
                try:
                    os.replace(path, self.store.data_dir / "sync.log.1")
                except OSError:
                    pass
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def recent_logs(self, n: int = 20) -> list:
        if self._logs:
            return self._logs[-n:]
        try:
            path = self.store.data_dir / "sync.log"
            if path.is_file():
                lines = path.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-n:]
                out = []
                for ln in lines:
                    try:
                        out.append(json.loads(ln))
                    except Exception:
                        pass
                return out
        except Exception:
            pass
        return []

    # ── helpers ──────────────────────────────────────────────
    @staticmethod
    def _mode(s: dict) -> str:
        return "webdav" if (s.get("sync_mode") or "folder") == "webdav" else "folder"

    def _make_backend(self, s: dict):
        if self._mode(s) == "webdav":
            url = (s.get("webdav_url") or "").strip()
            if not url:
                raise ValueError("请先填写 WebDAV 服务器地址")
            return WebDAVBackend(url, s.get("webdav_user") or "", s.get("webdav_pass") or "",
                                 s.get("webdav_dir") or "恋爱日志",
                                 insecure=(s.get("webdav_insecure") == "1"))
        d = (s.get("sync_dir") or "").strip()
        if not d:
            raise ValueError("请先设置同步文件夹")
        base = Path(d)
        if not base.is_dir():
            raise ValueError("同步文件夹不存在（云盘可能尚未同步完成，或路径已改变）")
        return FolderBackend(base)

    def _ensure_remote_dirs(self, backend):
        key = (backend.kind, backend.location())
        if key in self._ensured:
            return
        backend.ensure_dirs()
        self._ensured.add(key)

    def _remove_photo_files(self, filename: str, thumb: str):
        for folder, fn in (("photos", filename), ("thumbs", thumb)):
            if not fn:
                continue
            try:
                (self.store.data_dir / folder / fn).unlink(missing_ok=True)
            except OSError:
                pass

    def _mark_known(self, encrypted: bool):
        val = "1" if encrypted else "0"
        try:
            if (self.store.settings_map().get("sync_e2ee_known") or "0") != val:
                self.store._set_setting("sync_e2ee_known", val)
        except Exception:
            pass

    def _read_config(self, backend):
        try:
            raw = backend.read_bytes(e2ee.CONFIG_NAME)
        except FileNotFoundError:
            return None
        return e2ee.config_from_bytes(raw)

    def _resolve_key(self, backend, s: dict):
        """None for a plaintext location, the AES key for an encrypted one."""
        cfg = self._read_config(backend)
        if cfg is None:
            self._mark_known(False)
            return None
        self._mark_known(True)
        pass_ = (s.get("sync_e2ee_pass") or "").strip()
        if not pass_:
            raise PermissionError("同步位置已开启端到端加密，请先输入同步口令")
        key = e2ee.key_from_config(cfg, pass_)
        if not key:
            raise PermissionError("同步口令不正确，请重新输入")
        return key

    # ── GC ───────────────────────────────────────────────────
    def _gc(self, backend, key):
        """At most every 6h: remove local orphan photo files and unreferenced shared blobs."""
        now = time.time()
        if now - self._last_gc < 6 * 3600:
            return
        self._last_gc = now
        try:
            con = self.store.conn()
            try:
                keep_p = {r["filename"] for r in con.execute("SELECT filename FROM photos")}
                keep_t = {r["thumb"] for r in con.execute("SELECT thumb FROM photos")}
            finally:
                con.close()
            for folder, keep in (("photos", keep_p), ("thumbs", keep_t)):
                d = self.store.data_dir / folder
                if not d.is_dir():
                    continue
                for f in d.iterdir():
                    if not f.is_file() or f.name in keep:
                        continue
                    try:
                        if now - f.stat().st_mtime > 86400:
                            f.unlink()
                    except OSError:
                        pass
            entries = backend.list_entries("blobs")
            if not entries:
                return
            refs = set()
            for nm in backend.list_files("devices"):
                if nm.endswith(".meta.json") or nm.endswith(".meta.json.enc"):
                    continue
                is_enc = nm.endswith(".json.enc")
                if not (nm.endswith(".json") or is_enc):
                    continue
                if is_enc and not key:
                    return  # cannot read peers' encrypted snapshots: do not delete anything
                try:
                    raw = backend.read_bytes(f"devices/{nm}")
                    if is_enc:
                        raw = e2ee.decrypt_bytes(key, raw)
                    snap = json.loads(raw.decode("utf-8"))
                except Exception:
                    return  # snapshot is being written right now: try again later
                for p in (snap.get("tables") or {}).get("photos") or []:
                    if p.get("file_sha"):
                        refs.add(p["file_sha"])
                    if p.get("thumb_sha"):
                        refs.add(p["thumb_sha"])
            for name, mtime in entries.items():
                if ".tmp" in name:
                    continue
                base = name[:-4] if name.endswith(".enc") else name
                if base in refs:
                    continue
                if mtime and now - mtime > 30 * 86400:
                    try:
                        backend.delete(f"blobs/{name}")
                    except Exception:
                        pass
        except Exception:
            pass

    # ── lifecycle ────────────────────────────────────────────
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        first = True
        while True:
            try:
                s = self.store.settings_map()
            except Exception:
                s = {}
            wait = 3.0 if first else (WEBDAV_INTERVAL if self._mode(s) == "webdav" else AUTO_INTERVAL)
            if self._stop.wait(wait):
                return
            first = False
            try:
                s = self.store.settings_map()
            except Exception:
                continue
            # daily cloud backup (independent from the auto-sync switch)
            try:
                if s.get("cloud_backup_enabled") == "1" and not self._lock.locked() and self._cloud_configured(s):
                    today_s = date.today().isoformat()
                    if not (s.get("cloud_backup_last_at") or "").startswith(today_s):
                        self.cloud_backup_now("auto")
            except Exception as e:
                self._log("cloud", f"自动云端备份失败：{e}")
            try:
                if s.get("sync_enabled") != "1":
                    continue
                if self._mode(s) == "webdav":
                    if not (s.get("webdav_url") and s.get("webdav_user") and s.get("webdav_pass")):
                        continue
                else:
                    d = (s.get("sync_dir") or "").strip()
                    if not d or not Path(d).is_dir():
                        continue
                if self._lock.locked():
                    continue
                self.sync_now("auto")
            except Exception as e:
                self._log("error", f"自动同步异常：{e}")

    # ── export ───────────────────────────────────────────────
    def _file_sha(self, path: Path) -> str:
        try:
            st = path.stat()
        except OSError:
            return ""
        key = str(path)
        hit = self._sha_cache.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        sha = h.hexdigest()
        self._sha_cache[key] = (st.st_mtime_ns, st.st_size, sha)
        return sha

    @staticmethod
    def _stamp(con):
        parts = []
        for tbl in SYNC_TABLES:
            r = con.execute(f"SELECT COUNT(*) c, COALESCE(MAX(updated_at),0) m FROM {tbl}").fetchone()
            parts.append((tbl, r["c"], r["m"]))
        t = con.execute("SELECT COUNT(*) c, COALESCE(MAX(deleted_at),0) m FROM sync_tombstones").fetchone()
        parts.append(("tombstones", t["c"], t["m"]))
        s = con.execute("SELECT COUNT(*) c, COALESCE(MAX(updated_at),0) m FROM settings_sync").fetchone()
        parts.append(("settings", s["c"], s["m"]))
        return tuple(parts)

    def _collect(self, con) -> dict:
        tables = {}
        by_uid = {}
        for tbl, cols in TABLE_COLS.items():
            rows = []
            idx = {}
            for r in con.execute(f"SELECT {','.join(cols)} FROM {tbl} ORDER BY id"):
                d = {c: r[c] for c in cols}
                rows.append(d)
                idx[d["uid"]] = d
            tables[tbl] = rows
            by_uid[tbl] = idx
        city_uid = {r["id"]: r["uid"] for r in con.execute("SELECT id,uid FROM cities")}
        photo_uid = {r["id"]: r["uid"] for r in con.execute("SELECT id,uid FROM photos")}
        for r in con.execute("SELECT uid,city_id FROM photos"):
            row = by_uid["photos"].get(r["uid"])
            if row is not None:
                row["city_uid"] = city_uid.get(r["city_id"], "")
        for tbl in ("memories", "notes", "plans"):
            for r in con.execute(f"SELECT uid,city_id FROM {tbl}"):
                row = by_uid[tbl].get(r["uid"])
                if row is not None:
                    row["city_uid"] = city_uid.get(r["city_id"], "") if r["city_id"] else ""
        for r in con.execute("SELECT uid,city_id,photo_id FROM moments"):
            row = by_uid["moments"].get(r["uid"])
            if row is not None:
                row["city_uid"] = city_uid.get(r["city_id"], "") if r["city_id"] else ""
                row["photo_uid"] = photo_uid.get(r["photo_id"], "") if r["photo_id"] else ""
        tags_by_city: dict = {}
        for r in con.execute("SELECT ct.city_id, t.name FROM city_tags ct JOIN tags t ON t.id=ct.tag_id ORDER BY t.id"):
            tags_by_city.setdefault(r["city_id"], []).append(r["name"])
        for r in con.execute("SELECT id,uid FROM cities"):
            row = by_uid["cities"].get(r["uid"])
            if row is not None:
                row["tags"] = tags_by_city.get(r["id"], [])
        smap = {r["key"]: r["value"] for r in con.execute("SELECT key,value FROM settings")}
        ssync = {r["key"]: int(r["updated_at"] or 0) for r in con.execute("SELECT key,updated_at FROM settings_sync")}
        settings = [{"key": k, "value": smap.get(k, ""), "updated_at": ssync.get(k, 0)}
                    for k in SYNC_SETTING_KEYS if k in smap]
        tombs = [dict(r) for r in con.execute("SELECT tbl,uid,deleted_at FROM sync_tombstones")]
        return {"tables": tables, "settings": settings, "tombstones": tombs}

    def _export_locked(self, backend, my_id: str, name: str, key, force: bool = False) -> dict:
        target_name = _snapshot_name(my_id, bool(key))
        con = self.store.conn()
        try:
            stamp = self._stamp(con)
            if not force and self._last_stamp == stamp and backend.exists(f"devices/{target_name}"):
                return {"rows": 0, "photos": 0, "skipped": True}
            snap = self._collect(con)
        finally:
            con.close()
        for p in snap["tables"]["photos"]:
            for folder, col, sha_col in (("photos", "filename", "file_sha"), ("thumbs", "thumb", "thumb_sha")):
                fn = p.get(col) or ""
                src = self.store.data_dir / folder / fn
                sha = self._file_sha(src) if fn else ""
                p[sha_col] = sha
                if not sha:
                    continue
                rel = f"blobs/{sha}" + (".enc" if key else "")
                try:
                    if not backend.exists(rel):
                        raw = src.read_bytes()
                        backend.write_bytes(rel, e2ee.encrypt_bytes(key, raw) if key else raw)
                except Exception:
                    pass
        snap.update({
            "app": "恋爱日志", "snapshot": SNAPSHOT_VERSION, "version": VERSION,
            "device": my_id, "deviceName": name, "exportedAt": _ms(),
        })
        raw = json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if key:
            raw = e2ee.encrypt_bytes(key, raw)
        backend.write_bytes(f"devices/{target_name}", raw)
        meta = {"device": my_id, "deviceName": name, "exportedAt": snap["exportedAt"], "version": VERSION}
        mraw = json.dumps(meta, ensure_ascii=False).encode("utf-8")
        if key:
            mraw = e2ee.encrypt_bytes(key, mraw)
        backend.write_bytes(f"devices/{_meta_name(my_id, bool(key))}", mraw)
        self._last_stamp = stamp
        return {"rows": sum(len(v) for v in snap["tables"].values()), "photos": len(snap["tables"]["photos"])}

    # ── import / merge ───────────────────────────────────────
    def _fetch_blob(self, backend, key, sha: str, dst: Path) -> bool:
        if not sha:
            return False
        rel = f"blobs/{sha}" + (".enc" if key else "")
        try:
            raw = backend.read_bytes(rel)
        except FileNotFoundError:
            return False
        if key:
            try:
                raw = e2ee.decrypt_bytes(key, raw)
            except Exception:
                return False
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(f"{dst.name}.{os.getpid()}.part")
            tmp.write_bytes(raw)
            os.replace(tmp, dst)
            return True
        except OSError:
            return False

    # ── v1.6 conflict detection helpers ──────────────────────
    @staticmethod
    def _norm_val(v):
        if v is None:
            return ""
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, float):
            return round(v, 6)
        if isinstance(v, str):
            return v.strip()
        return v

    def _local_conflict_snapshot(self, con, tbl, local_id: int) -> dict:
        cols = CONFLICT_COLS.get(tbl, [])
        row = con.execute(f"SELECT {','.join(cols)} FROM {tbl} WHERE id=?", (local_id,)).fetchone()
        snap = {c: row[c] for c in cols} if row else {}
        if tbl == "cities":
            snap["tags"] = [r["name"] for r in con.execute(
                "SELECT t.name FROM tags t JOIN city_tags ct ON ct.tag_id=t.id WHERE ct.city_id=? ORDER BY t.id", (local_id,))]
        elif tbl in ("memories", "notes", "plans"):
            r = con.execute(f"SELECT city_id FROM {tbl} WHERE id=?", (local_id,)).fetchone()
            cuid = ""
            if r and r["city_id"]:
                c = con.execute("SELECT uid FROM cities WHERE id=?", (r["city_id"],)).fetchone()
                cuid = c["uid"] if c else ""
            snap["city_uid"] = cuid
        elif tbl == "moments":
            r = con.execute("SELECT city_id,photo_id FROM moments WHERE id=?", (local_id,)).fetchone()
            cuid, puid = "", ""
            if r:
                if r["city_id"]:
                    c = con.execute("SELECT uid FROM cities WHERE id=?", (r["city_id"],)).fetchone()
                    cuid = c["uid"] if c else ""
                if r["photo_id"]:
                    ph = con.execute("SELECT uid FROM photos WHERE id=?", (r["photo_id"],)).fetchone()
                    puid = ph["uid"] if ph else ""
            snap["city_uid"] = cuid
            snap["photo_uid"] = puid
        elif tbl == "daily_answers":
            r = con.execute("SELECT date,author FROM daily_answers WHERE id=?", (local_id,)).fetchone()
            if r:
                snap["date"] = r["date"]
                snap["author"] = r["author"]
        return snap

    @classmethod
    def _rows_equal(cls, tbl, local_snap: dict, remote_row: dict) -> bool:
        int_cols = {"yearly", "lunar", "lunar_month", "lunar_day", "done", "rating"}
        for c in CONFLICT_COLS.get(tbl, []):
            if c in int_cols:
                lv = int(local_snap.get(c) or 0)
                rv = int(remote_row.get(c) or 0)
            else:
                lv = cls._norm_val(local_snap.get(c))
                rv = cls._norm_val(remote_row.get(c))
            if lv != rv:
                return False
        if tbl == "cities":
            lt = sorted(str(x).strip() for x in (local_snap.get("tags") or []) if str(x).strip())
            rt = sorted(str(x).strip() for x in (remote_row.get("tags") or []) if str(x).strip())
            if lt != rt:
                return False
        return True

    def _record_conflict(self, con, tbl: str, uid: str, local_snap: dict, remote_row: dict, local_ts: int, remote_ts: int):
        title = self.store._conflict_title(tbl, remote_row) or self.store._conflict_title(tbl, local_snap)
        con.execute(
            "INSERT INTO sync_conflicts(tbl,uid,title,local_json,remote_json,local_ts,remote_ts,created_at) "
            "VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(tbl,uid) DO UPDATE SET title=excluded.title, local_json=excluded.local_json, "
            "remote_json=excluded.remote_json, local_ts=excluded.local_ts, remote_ts=excluded.remote_ts, "
            "created_at=excluded.created_at",
            (tbl, uid, title, json.dumps(local_snap, ensure_ascii=False), json.dumps(remote_row, ensure_ascii=False),
             int(local_ts), int(remote_ts), now_iso()))
        con.execute("DELETE FROM sync_conflicts WHERE id NOT IN "
                    "(SELECT id FROM sync_conflicts ORDER BY id DESC LIMIT 50)")

    # ── v1.7 three-way auto merge (base snapshot from the last successful sync) ──
    def _base_get(self, con, tbl: str, uid: str):
        try:
            row = con.execute("SELECT base_json FROM sync_base WHERE tbl=? AND uid=?", (tbl, uid)).fetchone()
        except Exception:
            return None
        if not row:
            return None
        try:
            d = json.loads(row["base_json"] or "{}")
        except Exception:
            return None
        return d if isinstance(d, dict) and d else None

    @classmethod
    def _three_way_merge(cls, tbl: str, base: dict, local: dict, remote: dict):
        """Merge when the two devices changed *different* fields since the last sync.

        Returns the merged snapshot, or None when the same field was changed on both
        sides to different values (a real conflict that the user has to resolve).
        """
        if not isinstance(base, dict) or not base:
            return None
        int_cols = {"yearly", "lunar", "lunar_month", "lunar_day", "done", "rating"}
        merged = dict(local)
        for c in CONFLICT_COLS.get(tbl, []):
            if c in int_cols:
                bv, lv, rv = int(base.get(c) or 0), int(local.get(c) or 0), int(remote.get(c) or 0)
            else:
                bv, lv, rv = cls._norm_val(base.get(c)), cls._norm_val(local.get(c)), cls._norm_val(remote.get(c))
            cl, cr = lv != bv, rv != bv
            if cl and cr:
                if lv != rv:
                    return None
            elif cr and not cl:
                merged[c] = remote.get(c)
        if tbl == "cities":
            def tagset(x):
                return sorted(str(v).strip() for v in (x or []) if str(v).strip())
            bt, lt, rt = tagset(base.get("tags")), tagset(local.get("tags")), tagset(remote.get("tags"))
            cl, cr = lt != bt, rt != bt
            if cl and cr:
                if lt != rt:
                    return None
            elif cr and not cl:
                merged["tags"] = list(remote.get("tags") or [])
        return merged

    def _apply(self, con, snap: dict, backend, key) -> dict:
        stats = {"added": 0, "updated": 0, "deleted": 0, "skipped": 0, "conflicts": 0, "merged": 0}
        tables = snap.get("tables") or {}
        if not isinstance(tables, dict):
            return stats
        locals_map = {}
        for tbl in TABLE_COLS:
            locals_map[tbl] = {
                r["uid"]: {"id": r["id"], "updated_at": int(r["updated_at"] or 0)}
                for r in con.execute(f"SELECT id,uid,updated_at FROM {tbl}")
            }
        tombs = {(r["tbl"], r["uid"]): int(r["deleted_at"] or 0)
                 for r in con.execute("SELECT tbl,uid,deleted_at FROM sync_tombstones")}

        # 1) remote deletions first
        for t in snap.get("tombstones") or []:
            if not isinstance(t, dict):
                continue
            tbl, uid, ts = t.get("tbl"), t.get("uid") or "", int(t.get("deleted_at") or 0)
            if tbl not in TABLE_COLS or not uid or ts <= 0:
                continue
            if tbl == "photos":
                row = con.execute("SELECT id,updated_at,filename,thumb FROM photos WHERE uid=?", (uid,)).fetchone()
            else:
                row = con.execute(f"SELECT id,updated_at FROM {tbl} WHERE uid=?", (uid,)).fetchone()
            if row and int(row["updated_at"] or 0) <= ts:
                con.execute(f"DELETE FROM {tbl} WHERE id=?", (row["id"],))
                con.execute("UPDATE sync_tombstones SET deleted_at=? WHERE tbl=? AND uid=?", (ts, tbl, uid))
                locals_map[tbl].pop(uid, None)
                if tbl == "photos":
                    self._remove_photo_files(row["filename"], row["thumb"])
                stats["deleted"] += 1
            con.execute(
                "INSERT INTO sync_tombstones(tbl,uid,deleted_at) VALUES(?,?,?) "
                "ON CONFLICT(tbl,uid) DO UPDATE SET deleted_at=MAX(deleted_at, excluded.deleted_at)",
                (tbl, uid, ts))
            tombs[(tbl, uid)] = max(tombs.get((tbl, uid), 0), ts)

        def apply_row(tbl, row, fk=None, after=None):
            if not isinstance(row, dict):
                return None
            uid = row.get("uid") or ""
            if not uid:
                return None
            ts = int(row.get("updated_at") or 0)
            if ts <= 0:
                ts = _ms()
            if tombs.get((tbl, uid), 0) >= ts:
                return None
            cols = TABLE_COLS[tbl]
            int_cols = {"yearly", "lunar", "lunar_month", "lunar_day", "done", "rating", "sort", "is_cover",
                        "qid", "ref_id", "photo_id", "city_id"}
            vals = []
            for c in cols:
                v = row.get(c)
                if c in int_cols and v is None:
                    v = 0
                vals.append(v)
            fk = dict(fk or {})
            # columns that are also regular table columns (e.g. moments.ref_id) are
            # overridden by the locally mapped value instead of being duplicated
            for k in list(fk.keys()):
                if k in cols:
                    vals[cols.index(k)] = fk.pop(k)
            local = locals_map[tbl].get(uid)
            if local is not None:
                if ts <= local["updated_at"]:
                    return None
                if tbl in CONFLICT_COLS:
                    local_snap = self._local_conflict_snapshot(con, tbl, local["id"])
                    if self._rows_equal(tbl, local_snap, row):
                        # same content on both sides: just converge the timestamp
                        con.execute(f"UPDATE {tbl} SET updated_at=? WHERE id=?", (ts, local["id"]))
                        local["updated_at"] = ts
                        return None
                    if self._last_ok > 0 and local["updated_at"] > self._last_ok:
                        # both devices edited this row since the last successful sync
                        base = self._base_get(con, tbl, uid)
                        merged = self._three_way_merge(tbl, base, local_snap, row) if base else None
                        if merged is not None:
                            # v1.7: disjoint fields -> merge automatically, keep both changes
                            mcols = CONFLICT_COLS.get(tbl, [])
                            mvals = []
                            for c in mcols:
                                v = merged.get(c)
                                if c in int_cols and v is None:
                                    v = 0
                                mvals.append(v)
                            mfk = {}
                            for k, v in fk.items():
                                ref_field = {"city_id": "city_uid", "photo_id": "photo_uid", "ref_id": "ref_uid"}.get(k, "")
                                if ref_field and ref_field in local_snap and ref_field in row:
                                    lref = self._norm_val(local_snap.get(ref_field))
                                    rref = self._norm_val(row.get(ref_field))
                                    bref = self._norm_val((base or {}).get(ref_field))
                                    if rref != bref and lref == bref:
                                        mfk[k] = v
                                elif not ref_field:
                                    mfk[k] = v
                            new_ts = max(_ms(), ts + 1, local["updated_at"] + 1)
                            msets = ", ".join(f"{c}=?" for c in mcols) + "".join(f", {k}=?" for k in mfk) + ", updated_at=?"
                            con.execute(f"UPDATE {tbl} SET {msets} WHERE id=?",
                                        mvals + list(mfk.values()) + [new_ts, local["id"]])
                            local["updated_at"] = new_ts
                            stats["merged"] += 1
                            if after:
                                after(local["id"], merged)
                            return local["id"]
                        # real conflict on the same field: keep local and let the user decide
                        self._record_conflict(con, tbl, uid, local_snap, row, local["updated_at"], ts)
                        stats["conflicts"] += 1
                        return None
                sets = ", ".join(f"{c}=?" for c in cols) + "".join(f", {k}=?" for k in fk)
                con.execute(f"UPDATE {tbl} SET {sets} WHERE id=?",
                            vals + list(fk.values()) + [local["id"]])
                local["updated_at"] = ts
                stats["updated"] += 1
                rid = local["id"]
            else:
                allcols = cols + list(fk.keys())
                cur = con.execute(
                    f"INSERT INTO {tbl}({','.join(allcols)}) VALUES({','.join('?' * len(allcols))})",
                    vals + list(fk.values()))
                rid = cur.lastrowid
                locals_map[tbl][uid] = {"id": rid, "updated_at": ts}
                stats["added"] += 1
            if after:
                after(rid, row)
            return rid

        def city_id_of(cuid):
            info = locals_map["cities"].get(cuid or "")
            return info["id"] if info else None

        def photo_id_of(puid):
            info = locals_map["photos"].get(puid or "")
            return info["id"] if info else None

        def after_city(cid, row):
            con.execute("DELETE FROM city_tags WHERE city_id=?", (cid,))
            for t in row.get("tags") or []:
                name = str(t).strip()
                if not name:
                    continue
                con.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (name,))
                tid = con.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()["id"]
                con.execute("INSERT OR IGNORE INTO city_tags(city_id,tag_id) VALUES(?,?)", (cid, tid))

        # 2) cities (with tags)
        for row in tables.get("cities") or []:
            apply_row("cities", row, {}, after_city)

        # 3) photos (need blobs on disk)
        for row in tables.get("photos") or []:
            if not isinstance(row, dict):
                continue
            cid = city_id_of(row.get("city_uid"))
            if not cid:
                stats["skipped"] += 1
                continue
            uid = row.get("uid") or ""
            local = locals_map["photos"].get(uid)
            if local is not None and int(row.get("updated_at") or 0) <= local["updated_at"]:
                continue
            fn = row.get("filename") or ""
            th = row.get("thumb") or ""
            if not fn or not th:
                stats["skipped"] += 1
                continue
            p1 = self.store.data_dir / "photos" / fn
            p2 = self.store.data_dir / "thumbs" / th
            if not p1.exists() or not p2.exists():
                ok1 = p1.exists() or self._fetch_blob(backend, key, row.get("file_sha") or "", p1)
                ok2 = p2.exists() or self._fetch_blob(backend, key, row.get("thumb_sha") or "", p2)
                if not (ok1 and ok2):
                    stats["skipped"] += 1
                    continue
            apply_row("photos", row, {"city_id": cid})

        # 4) memories
        for row in tables.get("memories") or []:
            if not isinstance(row, dict):
                continue
            cid = city_id_of(row.get("city_uid"))
            if not cid:
                stats["skipped"] += 1
                continue
            apply_row("memories", row, {"city_id": cid})

        # 5) anniversaries / wishes (no foreign keys)
        for tbl in ("anniversaries", "wishes"):
            for row in tables.get(tbl) or []:
                apply_row(tbl, row, {})

        # 6) notes
        for row in tables.get("notes") or []:
            if not isinstance(row, dict):
                continue
            apply_row("notes", row, {"city_id": city_id_of(row.get("city_uid"))})

        # 7) plans (must come before moments so that ref_uid can be mapped to local ids)
        for row in tables.get("plans") or []:
            if not isinstance(row, dict):
                continue
            apply_row("plans", row, {"city_id": city_id_of(row.get("city_uid"))})

        # 8) moments (source='plan' / 'wish' link back through ref_uid, never local ids)
        def ref_id_for(row):
            src = row.get("source") or "manual"
            ref_uid = row.get("ref_uid") or ""
            if src == "daily":
                return row.get("ref_id")
            if ref_uid:
                info = locals_map.get("plans" if src == "plan" else "wishes", {}).get(ref_uid) if src in ("plan", "wish") else None
                return info["id"] if info else None
            # legacy snapshot from v1.2: keep the raw ref_id (best effort)
            return row.get("ref_id")

        for row in tables.get("moments") or []:
            if not isinstance(row, dict):
                continue
            apply_row("moments", row, {
                "city_id": city_id_of(row.get("city_uid")),
                "photo_id": photo_id_of(row.get("photo_uid")),
                "ref_id": ref_id_for(row),
            })

        # 9) daily answers (also match by the natural key date+qid+author)
        for row in tables.get("daily_answers") or []:
            if not isinstance(row, dict):
                continue
            uid = row.get("uid") or ""
            if not uid:
                continue
            ts = int(row.get("updated_at") or 0) or _ms()
            if tombs.get(("daily_answers", uid), 0) >= ts:
                continue
            local = locals_map["daily_answers"].get(uid)
            if local is None:
                alt = con.execute("SELECT id,updated_at FROM daily_answers WHERE date=? AND qid=? AND author=?",
                                  (row.get("date"), row.get("qid"), row.get("author"))).fetchone()
                if alt:
                    if ts <= int(alt["updated_at"] or 0):
                        continue
                    con.execute("UPDATE daily_answers SET uid=?,text=?,created_at=?,updated_at=? WHERE id=?",
                                (uid, row.get("text") or "", row.get("created_at") or "", ts, alt["id"]))
                    locals_map["daily_answers"][uid] = {"id": alt["id"], "updated_at": ts}
                    stats["updated"] += 1
                    continue
                cur = con.execute(
                    "INSERT INTO daily_answers(uid,date,qid,author,text,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (uid, row.get("date") or "", int(row.get("qid") or 0), row.get("author") or "",
                     row.get("text") or "", row.get("created_at") or "", ts))
                locals_map["daily_answers"][uid] = {"id": cur.lastrowid, "updated_at": ts}
                stats["added"] += 1
                continue
            if ts <= local["updated_at"]:
                continue
            local_snap = self._local_conflict_snapshot(con, "daily_answers", local["id"])
            if not self._rows_equal("daily_answers", local_snap, row):
                if self._last_ok > 0 and local["updated_at"] > self._last_ok:
                    base = self._base_get(con, "daily_answers", uid)
                    merged = self._three_way_merge("daily_answers", base, local_snap, row) if base else None
                    if merged is not None:
                        new_ts = max(_ms(), ts + 1, local["updated_at"] + 1)
                        con.execute("UPDATE daily_answers SET text=?,updated_at=? WHERE id=?",
                                    (merged.get("text") or "", new_ts, local["id"]))
                        local["updated_at"] = new_ts
                        stats["merged"] += 1
                        continue
                    self._record_conflict(con, "daily_answers", uid, local_snap, row, local["updated_at"], ts)
                    stats["conflicts"] += 1
                    continue
            con.execute("UPDATE daily_answers SET text=?,created_at=?,updated_at=? WHERE id=?",
                        (row.get("text") or "", row.get("created_at") or "", ts, local["id"]))
            local["updated_at"] = ts
            stats["updated"] += 1

        # 9b) v1.9 two-person interaction: asks / blind box rounds + answers
        for row in tables.get("asks") or []:
            apply_row("asks", row, {})
        for row in tables.get("box_rounds") or []:
            apply_row("box_rounds", row, {})
        for row in tables.get("box_answers") or []:
            apply_row("box_answers", row, {})

        # 10) shared settings (LWW per key)
        for s in snap.get("settings") or []:
            if not isinstance(s, dict):
                continue
            k = s.get("key")
            if k not in SYNC_SETTING_KEYS:
                continue
            ts = int(s.get("updated_at") or 0)
            row = con.execute("SELECT updated_at FROM settings_sync WHERE key=?", (k,)).fetchone()
            local_ts = int(row["updated_at"] or 0) if row else 0
            if ts <= local_ts:
                continue
            con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (k, str(s.get("value") or "")))
            con.execute("INSERT INTO settings_sync(key,updated_at) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET updated_at=excluded.updated_at", (k, ts))
            stats["updated"] += 1

        return stats

    def _refresh_bases(self):
        """Remember the state both devices agreed on after a successful sync (v1.7)."""
        con = self.store.conn()
        try:
            pending = {(r["tbl"], r["uid"]) for r in con.execute("SELECT tbl, uid FROM sync_conflicts")}
            for tbl in CONFLICT_COLS:
                rows = con.execute(f"SELECT id, uid FROM {tbl}").fetchall()
                live = set()
                for r in rows:
                    uid = r["uid"] or ""
                    if not uid:
                        continue
                    live.add(uid)
                    if (tbl, uid) in pending:
                        continue
                    snap = self._local_conflict_snapshot(con, tbl, r["id"])
                    con.execute(
                        "INSERT INTO sync_base(tbl,uid,base_json,updated_at) VALUES(?,?,?,?) "
                        "ON CONFLICT(tbl,uid) DO UPDATE SET base_json=excluded.base_json, updated_at=excluded.updated_at",
                        (tbl, uid, json.dumps(snap, ensure_ascii=False), _ms()))
                for b in con.execute("SELECT uid FROM sync_base WHERE tbl=?", (tbl,)).fetchall():
                    if b["uid"] not in live:
                        con.execute("DELETE FROM sync_base WHERE tbl=? AND uid=?", (tbl, b["uid"]))
            con.commit()
        except Exception:
            try:
                con.rollback()
            except Exception:
                pass
        finally:
            con.close()

    def _import_locked(self, backend, my_id: str, key) -> dict:
        total = {"added": 0, "updated": 0, "deleted": 0, "skipped": 0, "conflicts": 0, "merged": 0, "peers": []}
        try:
            names = backend.list_files("devices")
        except FileNotFoundError:
            return total
        for nm in sorted(names):
            if ".tmp" in nm:
                continue
            if nm.endswith(".meta.json") or nm.endswith(".meta.json.enc"):
                continue
            is_enc = nm.endswith(".json.enc")
            if not (nm.endswith(".json") or is_enc):
                continue
            if is_enc and not key:
                continue
            if nm.endswith(".json") and key:
                continue  # encrypted location: ignore leftover plaintext snapshots
            did = nm[:-len(".json.enc")] if is_enc else nm[:-len(".json")]
            if did == my_id:
                continue
            try:
                raw = backend.read_bytes(f"devices/{nm}")
                if is_enc:
                    raw = e2ee.decrypt_bytes(key, raw)
                snap = json.loads(raw.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(snap, dict) or snap.get("app") != "恋爱日志":
                continue
            con = self.store.conn()
            try:
                st = self._apply(con, snap, backend, key)
                con.commit()
            except Exception:
                try:
                    con.rollback()
                except Exception:
                    pass
                continue
            finally:
                con.close()
            for k in ("added", "updated", "deleted", "skipped", "conflicts", "merged"):
                total[k] += st.get(k, 0)
            total["peers"].append({"device": did, "deviceName": snap.get("deviceName") or "",
                                   "exportedAt": int(snap.get("exportedAt") or 0)})
        return total

    # ── end-to-end encryption control ────────────────────────
    def _convert_plain_to_enc(self, backend, key):
        """Encrypt every plaintext snapshot / meta / blob in the location, then drop the plaintext."""
        for d in ("devices", "blobs"):
            for nm in backend.list_files(d):
                if ".tmp" in nm or nm.endswith(".enc"):
                    continue
                if d == "devices" and not (nm.endswith(".json") or nm.endswith(".meta.json")):
                    continue
                src, dst = f"{d}/{nm}", f"{d}/{nm}.enc"
                try:
                    raw = backend.read_bytes(src)
                    if not backend.exists(dst):
                        backend.write_bytes(dst, e2ee.encrypt_bytes(key, raw))
                    backend.delete(src)
                except Exception:
                    pass

    def _convert_enc_to_plain(self, backend, key):
        for d in ("devices", "blobs"):
            for nm in backend.list_files(d):
                if not nm.endswith(".enc") or ".tmp" in nm:
                    continue
                src, dst = f"{d}/{nm}", f"{d}/{nm[:-4]}"
                try:
                    raw = backend.read_bytes(src)
                    plain = e2ee.decrypt_bytes(key, raw)
                    if not backend.exists(dst):
                        backend.write_bytes(dst, plain)
                    backend.delete(src)
                except Exception:
                    pass

    def enable_encryption(self, passphrase: str) -> dict:
        passphrase = (passphrase or "").strip()
        if len(passphrase) < e2ee.MIN_PASS_LEN:
            raise ValueError(f"同步口令至少 {e2ee.MIN_PASS_LEN} 位，建议用一句只有你们知道的话")
        if not self._lock.acquire(timeout=5):
            raise ValueError("正在同步中，请稍候再试")
        try:
            s = self.store.settings_map()
            backend = self._make_backend(s)
            self._ensure_remote_dirs(backend)
            cfg = self._read_config(backend)
            if cfg is not None:
                key = e2ee.key_from_config(cfg, passphrase)
                if not key:
                    raise ValueError("这个同步位置已经设置过同步口令，请输入原来的口令")
            else:
                cfg, key = e2ee.make_config(passphrase)
            # convert first, write the config last: a crash in the middle leaves a
            # readable plaintext location instead of an unreadable one
            self._convert_plain_to_enc(backend, key)
            backend.write_bytes(e2ee.CONFIG_NAME, e2ee.config_to_bytes(cfg))
            self.store._set_setting("sync_e2ee_pass", passphrase)
            self._mark_known(True)
            self._last_stamp = None
            my_id = (s.get("sync_device_id") or "").strip() or uuid.uuid4().hex
            name = (s.get("sync_device_name") or "").strip() or "我的设备"
            self._export_locked(backend, my_id, name, key, force=True)
            return {"ok": True, "encrypted": True}
        finally:
            self._lock.release()

    def unlock_encryption(self, passphrase: str) -> dict:
        passphrase = (passphrase or "").strip()
        if not passphrase:
            raise ValueError("请输入同步口令")
        if not self._lock.acquire(timeout=5):
            raise ValueError("正在同步中，请稍候再试")
        try:
            s = self.store.settings_map()
            backend = self._make_backend(s)
            cfg = self._read_config(backend)
            if cfg is None:
                raise ValueError("这个同步位置还没有开启端到端加密")
            key = e2ee.key_from_config(cfg, passphrase)
            if not key:
                raise ValueError("同步口令不正确，请重新输入")
            self.store._set_setting("sync_e2ee_pass", passphrase)
            self._mark_known(True)
            self._last_stamp = None
            return {"ok": True, "encrypted": True}
        finally:
            self._lock.release()

    def disable_encryption(self, passphrase: str = "") -> dict:
        if not self._lock.acquire(timeout=5):
            raise ValueError("正在同步中，请稍候再试")
        try:
            s = self.store.settings_map()
            backend = self._make_backend(s)
            cfg = self._read_config(backend)
            if cfg is None:
                raise ValueError("这个同步位置还没有开启端到端加密")
            pass_ = (passphrase or s.get("sync_e2ee_pass") or "").strip()
            key = e2ee.key_from_config(cfg, pass_) if pass_ else None
            if not key:
                raise ValueError("同步口令不正确，无法关闭加密")
            self._convert_enc_to_plain(backend, key)
            backend.delete(e2ee.CONFIG_NAME)
            self.store._set_setting("sync_e2ee_pass", "")
            self._mark_known(False)
            self._last_stamp = None
            my_id = (s.get("sync_device_id") or "").strip() or uuid.uuid4().hex
            name = (s.get("sync_device_name") or "").strip() or "我的设备"
            self._export_locked(backend, my_id, name, None, force=True)
            return {"ok": True, "encrypted": False}
        finally:
            self._lock.release()

    def webdav_test(self) -> dict:
        """Try to reach the configured WebDAV server (create dirs + list devices)."""
        s = self.store.settings_map()
        backend = WebDAVBackend((s.get("webdav_url") or "").strip(), s.get("webdav_user") or "",
                                s.get("webdav_pass") or "", s.get("webdav_dir") or "恋爱日志", timeout=15,
                                insecure=(s.get("webdav_insecure") == "1"))
        try:
            backend.ensure_dirs()
            files = backend.list_files("devices")
            cfg = self._read_config(backend)
        except Exception as e:
            self._log("webdav", f"测试连接失败：{e}")
            raise
        if cfg is not None:
            self._mark_known(True)
        self._log("webdav", f"测试连接成功：{backend.location()}（{len(files)} 个设备快照）")
        return {"ok": True, "location": backend.location(), "files": len(files), "encrypted": cfg is not None}

    # ── public API ───────────────────────────────────────────
    def sync_now(self, trigger: str = "manual") -> dict:
        s = self.store.settings_map()
        try:
            backend = self._make_backend(s)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if not self._lock.acquire(timeout=1.5):
            return {"ok": False, "error": "正在同步中，请稍候再试"}
        t0 = time.time()
        self._last_ok = int(s.get("sync_last_ok_at") or 0)
        tag = "手动" if trigger != "auto" else "自动"
        try:
            try:
                key = self._resolve_key(backend, s)
            except PermissionError as e:
                self._log("error", f"同步未完成：{e}")
                return {"ok": False, "error": str(e), "needPassphrase": True}
            except ValueError as e:
                self._log("error", f"同步失败：{e}")
                return {"ok": False, "error": str(e)}
            try:
                self._ensure_remote_dirs(backend)
            except (ValueError, ConnectionError) as e:
                self._log("error", f"无法写入同步位置：{e}")
                return {"ok": False, "error": f"无法写入同步位置：{e}"}
            my_id = (s.get("sync_device_id") or "").strip() or uuid.uuid4().hex
            name = (s.get("sync_device_name") or "").strip() or "我的设备"
            try:
                self._export_locked(backend, my_id, name, key)
                res = self._import_locked(backend, my_id, key)
                changed = bool(res["added"] or res["updated"] or res["deleted"] or res.get("merged"))
                if changed:
                    self._export_locked(backend, my_id, name, key, force=True)
                self._refresh_bases()
            except PermissionError as e:
                self._log("error", f"同步未完成：{e}")
                return {"ok": False, "error": str(e), "needPassphrase": True}
            except (ValueError, ConnectionError) as e:
                self._log("error", f"同步失败：{e}")
                return {"ok": False, "error": str(e)}
            duration_ms = int((time.time() - t0) * 1000)
            conflicts = int(res.get("conflicts") or 0)
            merged = int(res.get("merged") or 0)
            summary = {"added": res["added"], "updated": res["updated"], "deleted": res["deleted"],
                       "skipped": res["skipped"], "conflicts": conflicts, "merged": merged,
                       "peers": len(res["peers"]),
                       "trigger": trigger, "encrypted": bool(key), "mode": backend.kind,
                       "durationMs": duration_ms,
                       "peerName": next((p.get("deviceName") or "" for p in res["peers"] if p.get("deviceName")), "")}
            self.store._set_setting("sync_last_at", now_iso())
            self.store._set_setting("sync_last_summary", json.dumps(summary, ensure_ascii=False))
            self.store._set_setting("sync_last_ok_at", str(_ms()))
            self._log("sync", f"{tag}同步完成：新增 {res['added']}，更新 {res['updated']}，删除 {res['deleted']}"
                              + (f"，自动合并 {merged} 条" if merged else "")
                              + (f"，冲突 {conflicts} 条待处理" if conflicts else "")
                              + f"（{duration_ms} ms，{'已加密' if key else '未加密'}，{backend.kind}）")
            if (changed or conflicts) and self.on_change:
                try:
                    self.on_change(summary)
                except TypeError:
                    try:
                        self.on_change()
                    except Exception:
                        pass
                except Exception:
                    pass
            self._gc(backend, key)
            return {"ok": True, **summary}
        finally:
            self._lock.release()

    # ── v1.6 cloud backup ────────────────────────────────────
    @staticmethod
    def _cloud_configured(s: dict) -> bool:
        if (s.get("sync_mode") or "folder") == "webdav":
            return bool((s.get("webdav_url") or "").strip() and (s.get("webdav_user") or "").strip()
                        and (s.get("webdav_pass") or "").strip())
        d = (s.get("sync_dir") or "").strip()
        return bool(d and Path(d).is_dir())

    def _cloud_backup_key(self, backend, s):
        try:
            return self._resolve_key(backend, s)
        except PermissionError as e:
            raise ValueError(str(e))

    def _list_remote_backups(self, backend) -> list:
        entries = backend.list_entries("backups")
        out = []
        for name, mtime in entries.items():
            if ".tmp" in name:
                continue
            if not (name.endswith(".zip") or name.endswith(".zip.enc")):
                continue
            base = name[:-4] if name.endswith(".enc") else name
            out.append({"name": name, "base": base, "encrypted": name.endswith(".enc"), "mtime": int(mtime or 0)})
        out.sort(key=lambda x: x["base"], reverse=True)
        return out

    def cloud_backup_now(self, trigger: str = "manual") -> dict:
        if not self._lock.acquire(timeout=3):
            raise ValueError("正在同步中，请稍候再试")
        try:
            s = self.store.settings_map()
            backend = self._make_backend(s)
            key = self._cloud_backup_key(backend, s)
            self._ensure_remote_dirs(backend)
            backend.ensure_dirs()
            backend.ensure_subdir("backups")
            name = f"恋爱日志自动备份_{date.today().isoformat()}.zip"
            raw = self.store.backup_zip_bytes()
            upload_name = name + (".enc" if key else "")
            backend.write_bytes(f"backups/{upload_name}", e2ee.encrypt_bytes(key, raw) if key else raw)
            other = name if key else name + ".enc"
            try:
                if backend.exists(f"backups/{other}"):
                    backend.delete(f"backups/{other}")
            except Exception:
                pass
            items = self._list_remote_backups(backend)
            bases = []
            for it in items:
                if it["base"] not in bases:
                    bases.append(it["base"])
            for old_base in bases[BACKUP_KEEP:]:
                for it in items:
                    if it["base"] == old_base:
                        try:
                            backend.delete(f"backups/{it['name']}")
                        except Exception:
                            pass
            self.store._set_setting("cloud_backup_last_at", now_iso())
            self.store._set_setting("cloud_backup_last_name", upload_name)
            self._log("cloud", f"云端备份完成：{upload_name}（{max(1, len(raw) // 1024)} KB，{'已加密' if key else '未加密'}）")
            return {"ok": True, "name": upload_name, "size": len(raw), "encrypted": bool(key),
                    "kept": min(len(bases), BACKUP_KEEP)}
        finally:
            self._lock.release()

    def cloud_backup_list(self) -> list:
        s = self.store.settings_map()
        backend = self._make_backend(s)
        return self._list_remote_backups(backend)

    def cloud_backup_restore(self, name: str) -> dict:
        name = (name or "").strip()
        if not re.match(r"^恋爱日志[\w\u4e00-\u9fa5.\-]+\.zip(\.enc)?$", name):
            raise ValueError("备份文件名不合法")
        if not self._lock.acquire(timeout=3):
            raise ValueError("正在同步中，请稍候再试")
        try:
            s = self.store.settings_map()
            backend = self._make_backend(s)
            key = self._cloud_backup_key(backend, s)
            try:
                raw = backend.read_bytes(f"backups/{name}")
            except FileNotFoundError:
                raise ValueError("云端备份不存在")
            if name.endswith(".enc"):
                if not key:
                    raise ValueError("这个云端备份是加密的，请先输入同步口令")
                try:
                    raw = e2ee.decrypt_bytes(key, raw)
                except Exception:
                    raise ValueError("云端备份解密失败（同步口令可能不正确）")
            state = self.store.import_backup(raw)
            self._last_stamp = None
            self._log("cloud", f"已从云端备份恢复：{name}")
            return {"ok": True, "state": state}
        finally:
            self._lock.release()

    # ── v1.6 diagnostics ─────────────────────────────────────
    def diagnostics(self) -> dict:
        s = self.store.settings_map()
        info = self.store.sync_info()
        out = {
            "mode": self._mode(s), "location": "", "enabled": s.get("sync_enabled") == "1",
            "encrypted": bool(info.get("e2ee", {}).get("encrypted")), "e2ee": info.get("e2ee", {}),
            "lastSyncAt": s.get("sync_last_at", ""), "lastOkAt": int(s.get("sync_last_ok_at") or 0),
            "summary": info.get("summary", {}), "peers": info.get("peers", []),
            "remote": {"devices": 0, "blobs": 0, "size": 0, "backups": 0},
            "conflicts": self.store.conflict_count(),
            "cloudBackup": info.get("cloudBackup", {}),
            "logs": self.recent_logs(20), "error": "",
        }
        try:
            backend = self._make_backend(s)
            out["location"] = backend.location()
            entries = backend.list_entries("devices")
            out["remote"]["devices"] = len([n for n in entries if n.endswith(".json") or n.endswith(".json.enc")])
            try:
                out["remote"]["blobs"] = len(backend.list_entries("blobs"))
            except Exception:
                pass
            if backend.kind == "folder":
                total = 0
                for folder in ("devices", "blobs", "backups"):
                    d = backend.root / folder
                    if d.is_dir():
                        for f in d.iterdir():
                            if f.is_file():
                                try:
                                    total += f.stat().st_size
                                except OSError:
                                    pass
                out["remote"]["size"] = total
            try:
                out["remote"]["backups"] = len(self._list_remote_backups(backend))
            except Exception:
                pass
            try:
                cfg = self._read_config(backend)
                out["encrypted"] = cfg is not None
                if cfg is not None:
                    out["e2ee"] = {**info.get("e2ee", {}), "encrypted": True}
            except Exception:
                pass
            if self._mode(s) == "webdav":
                try:
                    cfg = self._read_config(backend)
                    pass_ = (s.get("sync_e2ee_pass") or "").strip()
                    key = e2ee.key_from_config(cfg, pass_) if (cfg is not None and pass_) else None
                    peers = []
                    for nm in backend.list_files("devices"):
                        if not (nm.endswith(".meta.json") or nm.endswith(".meta.json.enc")):
                            continue
                        is_enc = nm.endswith(".enc")
                        if is_enc and not key:
                            continue
                        try:
                            raw = backend.read_bytes(f"devices/{nm}")
                            if is_enc:
                                raw = e2ee.decrypt_bytes(key, raw)
                            m = json.loads(raw.decode("utf-8"))
                        except Exception:
                            continue
                        if m.get("device") and m.get("device") != info.get("deviceId"):
                            peers.append({"device": m.get("device"), "deviceName": m.get("deviceName") or "",
                                          "exportedAt": int(m.get("exportedAt") or 0)})
                    peers.sort(key=lambda x: -x["exportedAt"])
                    out["peers"] = peers
                except Exception:
                    pass
        except Exception as e:
            out["error"] = str(e)
        return out
