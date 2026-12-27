# -*- coding: utf-8 -*-
"""Local HTTP server: static frontend + JSON API + media files."""
from __future__ import annotations

import hmac
import io
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from store import MAX_UPLOAD_BYTES, Store, VERSION

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".woff2": "font/woff2",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
}

COOKIE_NAME = "olu_session"
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_PHOTO_BYTES = MAX_UPLOAD_BYTES + 64 * 1024
MAX_IMPORT_BYTES = 501 * 1024 * 1024
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}
PUBLIC_GET = {"/api/ping", "/api/bootstrap", "/api/window"}
PUBLIC_POST = {"/api/unlock", "/api/clientlog", "/api/window"}
LAN_PORT_BASE = 8797


def lan_ips() -> list:
    """Private IPv4 addresses this computer can be reached at from a phone on the same Wi-Fi."""
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip:
                ips.add(ip)
        finally:
            s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    out = []
    for ip in ips:
        try:
            a = ipaddress.ip_address(ip)
            if a.is_private and not a.is_loopback and not a.is_link_local:
                out.append(ip)
        except ValueError:
            pass
    def _rank(ip):
        return (0 if ip.startswith("192.168.") else 1 if ip.startswith("10.") else 2, ip)
    out.sort(key=_rank)
    return out


def is_private_host(host: str) -> bool:
    h = (host or "").strip()
    if not h:
        return False
    try:
        a = ipaddress.ip_address(h.strip("[]"))
        return a.is_private or a.is_loopback
    except ValueError:
        return h.lower().endswith(".local")


def qr_png(url: str) -> bytes:
    """QR code PNG for the phone access address (v1.6)."""
    import qrcode
    qr = qrcode.QRCode(border=2, box_size=8, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color=(59, 27, 42), back_color=(255, 255, 255)).get_image().convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class AppServer:
    def __init__(self, store: Store, web_dir: Path, port: int = 0):
        self.store = store
        self.web_dir = Path(web_dir).resolve()
        self.auth_token = secrets.token_urlsafe(24)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), self._make_handler())
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = None
        self.on_quit = None  # optional callback: close the app window (设置 → 退出软件)
        self.window_api = None  # optional callable(action) -> dict (desktop window controls)
        self.lan_httpd = None
        self.lan_port = 0
        self.sync_engine = None
        self.widget_api = None  # optional callable(enabled: bool) -> bool (desktop floating widget)
        self.widget_refresh_api = None  # optional callable() -> None (repaint after widget style changes)
        self._unlock_lock = threading.Lock()
        self._unlock_state: dict = {}

    # ── unlock throttling (brute-force protection, matters once LAN is on) ──
    def unlock_blocked(self, key: str) -> int:
        with self._unlock_lock:
            st = self._unlock_state.get(key)
            if not st:
                return 0
            left = st.get("until", 0) - time.time()
            return int(left) + 1 if left > 0 else 0

    def unlock_fail_count(self, key: str) -> int:
        with self._unlock_lock:
            st = self._unlock_state.get(key)
            return int(st.get("fails", 0)) if st else 0

    def unlock_failed(self, key: str):
        with self._unlock_lock:
            st = self._unlock_state.setdefault(key, {"fails": 0, "until": 0})
            if st.get("until", 0) and time.time() >= st["until"]:
                st["until"] = 0
            st["fails"] = int(st.get("fails", 0)) + 1
            n = st["fails"]
            if n >= 5:
                wait = min(300, 30 * (2 ** min(n - 5, 4)))
                st["until"] = time.time() + wait

    def unlock_ok(self, key: str):
        with self._unlock_lock:
            self._unlock_state.pop(key, None)

    def start(self):
        try:
            from sync import SyncEngine
            self.sync_engine = SyncEngine(self.store)
            self.sync_engine.on_change = self._on_remote_change
            self.sync_engine.start()
        except Exception:
            self.sync_engine = None
        self.store.state_extra = lambda: {"lan": self.lan_info()}
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        try:
            if self.store.settings_map().get("lan_enabled", "0") == "1":
                self.enable_lan()
        except Exception:
            pass
        return self.port

    def stop(self):
        try:
            if self.sync_engine:
                self.sync_engine.stop()
        except Exception:
            pass
        self.disable_lan()
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass

    # ── LAN (phone on the same Wi-Fi) ────────────────────────
    def enable_lan(self) -> dict:
        if self.lan_httpd is not None:
            return self.lan_info()
        handler = self._make_handler()
        httpd = None
        for port in range(LAN_PORT_BASE, LAN_PORT_BASE + 12):
            try:
                httpd = ThreadingHTTPServer(("0.0.0.0", port), handler)
                break
            except OSError:
                httpd = None
        if httpd is None:
            return {"enabled": False, "port": 0, "urls": [], "error": "局域网端口被占用"}
        httpd.daemon_threads = True
        self.lan_httpd = httpd
        self.lan_port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return self.lan_info()

    def disable_lan(self):
        httpd, self.lan_httpd = self.lan_httpd, None
        self.lan_port = 0
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass

    def lan_info(self) -> dict:
        enabled = self.lan_httpd is not None
        port = self.lan_port if enabled else 0
        urls = [f"http://{ip}:{port}/" for ip in lan_ips()] if enabled else []
        return {"enabled": enabled, "port": port, "urls": urls}

    # ── v1.4 partner activity notification ───────────────────
    def remote_change_text(self, summary: dict) -> str:
        """Human readable sentence for changes merged from the other device."""
        sm = summary or {}
        parts = []
        if sm.get("added"):
            parts.append(f"新增 {sm['added']} 条")
        if sm.get("updated"):
            parts.append(f"更新 {sm['updated']} 条")
        if sm.get("deleted"):
            parts.append(f"删除 {sm['deleted']} 条")
        who = (sm.get("peerName") or "").strip() or "TA"
        text = f"{who} 更新了你们的恋爱日志：" + "，".join(parts)
        if sm.get("conflicts"):
            text += f"；有 {sm['conflicts']} 条内容两边都改过，已保留本机版本，请到 设置 → 双人同步 里处理"
        return text

    def _on_remote_change(self, summary=None):
        """Called by the sync engine after changes from the partner were merged in."""
        try:
            if self.store.settings_map().get("notify_enabled", "1") != "1":
                return
            import notifier
            notifier.send_toast("恋爱日志 · 对方更新", self.remote_change_text(summary or {}))
        except Exception:
            pass

    def _make_handler(self):
        store = self.store
        web_dir = self.web_dir
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                if os.environ.get("OLU_LOG"):
                    super().log_message(fmt, *args)

            # ── helpers ──
            def _security_headers(self):
                return {
                    "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer",
                    "X-Frame-Options": "DENY",
                    "Content-Security-Policy": (
                        "default-src 'self'; img-src 'self' data: blob:; "
                        "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                        "connect-src 'self'; font-src 'self'; object-src 'none'; "
                        "base-uri 'none'; frame-ancestors 'none'"
                    ),
                }

            def send_json(self, obj, status=200, extra=None):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for k, v in self._security_headers().items():
                    self.send_header(k, v)
                if extra:
                    for k, v in extra.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def send_bytes(self, body: bytes, ctype: str, status=200, cache="no-store", extra=None):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache)
                for k, v in self._security_headers().items():
                    self.send_header(k, v)
                if extra:
                    for k, v in extra.items():
                        self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def is_lan_request(self) -> bool:
                return self.server is not server.httpd

            def host_ok(self) -> bool:
                raw = (self.headers.get("Host") or "").strip()
                if not raw:
                    return True
                host = raw.rsplit(":", 1)[0] if not raw.startswith("[") else raw.split("]")[0] + "]"
                if host in ALLOWED_HOSTS:
                    return True
                if self.is_lan_request() and is_private_host(host):
                    return True
                return False

            def is_authed(self) -> bool:
                token = ""
                raw = self.headers.get("Cookie") or ""
                for part in raw.split(";"):
                    k, _, v = part.strip().partition("=")
                    if k == COOKIE_NAME:
                        token = v.strip()
                        break
                if not token:
                    token = (self.headers.get("X-Auth-Token") or "").strip()
                return bool(token) and hmac.compare_digest(token, server.auth_token)

            def require_auth(self) -> bool:
                if self.is_authed():
                    return True
                self.send_json({"ok": False, "error": "请先解锁"}, 401)
                return False

            def content_length(self) -> int:
                try:
                    return int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    return 0

            def read_body(self, max_bytes: int = MAX_JSON_BYTES) -> bytes:
                n = self.content_length()
                if n < 0 or n > max_bytes:
                    raise ValueError("请求体过大")
                return self.rfile.read(n) if n else b""

            def read_json(self, max_bytes: int = MAX_JSON_BYTES) -> dict:
                raw = self.read_body(max_bytes=max_bytes)
                if not raw:
                    return {}
                try:
                    data = json.loads(raw.decode("utf-8"))
                except Exception:
                    raise ValueError("请求格式错误")
                return data if isinstance(data, dict) else {}

            def send_file(self, path: Path, cache="no-store"):
                if not path.is_file():
                    self.send_json({"ok": False, "error": "文件不存在"}, 404)
                    return
                ctype = MIME.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
                self.send_bytes(path.read_bytes(), ctype, cache=cache)

            # ── GET ──
            def do_GET(self):
                try:
                    if not self.host_ok():
                        self.send_json({"ok": False, "error": "非法的访问来源"}, 403)
                        return
                    parsed = urllib.parse.urlparse(self.path)
                    p = urllib.parse.unquote(parsed.path)
                    qs = urllib.parse.parse_qs(parsed.query)
                    if p.startswith("/api/") and p not in PUBLIC_GET and not self.require_auth():
                        return
                    if p == "/api/bootstrap":
                        s = store.settings_map()
                        pw_on = s.get("password_enabled", "1") == "1"
                        self.send_json({
                            "ok": True, "version": VERSION,
                            "passwordEnabled": pw_on,
                            "lanBlocked": self.is_lan_request() and not pw_on,
                            "recipient": s.get("recipient", ""), "sender": s.get("sender", ""),
                            "theme": s.get("theme", "rose"),
                            "remindersEnabled": s.get("reminders_enabled", "1") == "1",
                        })
                        return
                    if p == "/api/sync/status":
                        s = store.settings_map()
                        try:
                            summary = json.loads(s.get("sync_last_summary") or "{}")
                        except Exception:
                            summary = {}
                        si = store.sync_info()
                        self.send_json({"ok": True, "enabled": s.get("sync_enabled", "0") == "1",
                                        "lastAt": s.get("sync_last_at", "") or "", "summary": summary,
                                        "mode": si.get("mode", "folder"), "e2ee": si.get("e2ee", {}),
                                        "webdav": si.get("webdav", {})})
                        return
                    if p == "/api/state":
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/search":
                        q = (qs.get("q") or [""])[0]
                        self.send_json({"ok": True, "results": store.search(q)})
                        return
                    if p == "/api/trash/list":
                        self.send_json({"ok": True, "items": store.list_trash(), "count": store.trash_count()})
                        return
                    if p == "/api/sync/conflicts":
                        self.send_json({"ok": True, "items": store.list_conflicts(), "count": store.conflict_count()})
                        return
                    if p == "/api/sync/diagnostics":
                        eng = server.sync_engine
                        if not eng:
                            self.send_json({"ok": False, "error": "同步服务未启动"}, 400)
                            return
                        self.send_json({"ok": True, "diagnostics": eng.diagnostics()})
                        return
                    if p == "/api/cloud-backup/list":
                        eng = server.sync_engine
                        if not eng:
                            self.send_json({"ok": False, "error": "同步服务未启动"}, 400)
                            return
                        try:
                            items = eng.cloud_backup_list()
                        except (ValueError, ConnectionError) as e:
                            self.send_json({"ok": False, "error": str(e)}, 400)
                            return
                        self.send_json({"ok": True, "items": items})
                        return
                    if p == "/api/daily/history":
                        self.send_json({"ok": True, "items": store.daily_history()})
                        return
                    if p == "/api/lan/qr":
                        info = server.lan_info()
                        urls = info.get("urls") or []
                        if not info.get("enabled") or not urls:
                            self.send_json({"ok": False, "error": "手机访问还没有开启"}, 400)
                            return
                        try:
                            png = qr_png(urls[0])
                        except Exception as e:
                            self.send_json({"ok": False, "error": f"生成二维码失败：{e}"}, 500)
                            return
                        self.send_bytes(png, "image/png")
                        return
                    if p == "/api/wrapped":
                        year = (qs.get("year") or [""])[0]
                        self.send_json({"ok": True, "wrapped": store.wrapped(year or None)})
                        return
                    if p == "/api/ping":
                        info = {"ok": True, "version": VERSION}
                        if self.is_authed():
                            info["dataDir"] = str(store.data_dir)
                        self.send_json(info)
                        return
                    if p == "/api/window":
                        cb = server.window_api
                        info = cb("info") if cb else {"managed": False, "maximized": False}
                        self.send_json({"ok": True, "managed": bool(info.get("managed")),
                                        "maximized": bool(info.get("maximized"))})
                        return
                    if p == "/api/backup/download":
                        name = (qs.get("name") or [""])[0]
                        if not re.match(r"^[\w\u4e00-\u9fa5.\-]+\.zip$", name):
                            self.send_json({"ok": False, "error": "文件名非法"}, 400)
                            return
                        f = store.data_dir / "backups" / name
                        if not f.is_file():
                            self.send_json({"ok": False, "error": "备份不存在"}, 404)
                            return
                        self.send_bytes(f.read_bytes(), "application/zip", extra={
                            "Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(name)})
                        return
                    if p.startswith("/media/"):
                        if not self.require_auth():
                            return
                        if not (p.startswith("/media/photos/") or p.startswith("/media/thumbs/") or p.startswith("/media/posters/")):
                            self.send_json({"ok": False, "error": "文件不存在"}, 404)
                            return
                        folder = p.split("/")[2]
                        fn = p.split("/", 3)[3]
                        if "/" in fn or "\\" in fn or ".." in fn:
                            self.send_json({"ok": False, "error": "非法路径"}, 400)
                            return
                        self.send_file(store.data_dir / folder / fn, cache="no-store" if folder == "posters" else "public, max-age=3600")
                        return
                    if p.startswith("/api/"):
                        self.send_json({"ok": False, "error": "未知接口"}, 404)
                        return
                    # static
                    rel = "index.html" if p == "/" else p.lstrip("/")
                    target = (web_dir / rel).resolve()
                    try:
                        target.relative_to(web_dir)
                    except ValueError:
                        self.send_json({"ok": False, "error": "非法路径"}, 400)
                        return
                    if target.is_dir():
                        target = target / "index.html"
                    if not target.exists():
                        target = web_dir / "index.html"
                    self.send_file(target)
                except Exception as e:
                    self.send_json({"ok": False, "error": str(e)}, 500)

            def do_HEAD(self):
                self.do_GET()

            # ── POST ──
            def do_POST(self):
                try:
                    if not self.host_ok():
                        self.send_json({"ok": False, "error": "非法的访问来源"}, 403)
                        return
                    parsed = urllib.parse.urlparse(self.path)
                    p = urllib.parse.unquote(parsed.path)
                    qs = urllib.parse.parse_qs(parsed.query)
                    if p not in PUBLIC_POST and not self.require_auth():
                        return
                    if p == "/api/photo/upload":
                        if self.content_length() > MAX_PHOTO_BYTES:
                            raise ValueError("照片太大了（上限 40MB）")
                        cid = int((qs.get("city") or ["0"])[0])
                        caption = (qs.get("caption") or [""])[0]
                        client_id = (qs.get("client") or [""])[0]
                        orig_name = (qs.get("name") or [""])[0]
                        data = self.read_body(max_bytes=MAX_PHOTO_BYTES)
                        photo = store.add_photo(cid, data, orig_name=orig_name, caption=caption, client_id=client_id)
                        self.send_json({"ok": True, "photo": photo, "state": store.get_state()})
                        return
                    if p == "/api/import":
                        if self.content_length() > MAX_IMPORT_BYTES:
                            raise ValueError("备份文件过大")
                        data = self.read_body(max_bytes=MAX_IMPORT_BYTES)
                        state = store.import_backup(data)
                        self.send_json({"ok": True, "state": state})
                        return
                    payload = self.read_json(64 * 1024 if p == "/api/clientlog" else MAX_JSON_BYTES)
                    if p == "/api/clientlog":
                        try:
                            log_path = store.data_dir / "client.log"
                            if log_path.exists() and log_path.stat().st_size > 1024 * 1024:
                                try:
                                    os.replace(log_path, store.data_dir / "client.log.1")
                                except OSError:
                                    pass
                            line = json.dumps(payload, ensure_ascii=False)[:2000]
                            with open(log_path, "a", encoding="utf-8") as fh:
                                fh.write(line + "\n")
                        except Exception:
                            pass
                        self.send_json({"ok": True})
                        return
                    if p == "/api/unlock":
                        key = (self.client_address[0] if self.client_address else "") or "local"
                        wait = server.unlock_blocked(key)
                        if wait > 0:
                            self.send_json({"ok": False, "valid": False, "retryAfter": wait,
                                            "error": f"密码连续输错太多次，请 {wait} 秒后再试"}, 429)
                            return
                        pw_on = store.settings_map().get("password_enabled", "1") == "1"
                        if self.is_lan_request() and not pw_on:
                            self.send_json({"ok": True, "valid": False, "error": "手机访问前请先在电脑上开启密码锁"})
                            return
                        valid = store.verify_password(payload.get("password", ""))
                        if valid and self.is_lan_request() and pw_on and store.is_default_password():
                            self.send_json({"ok": True, "valid": False,
                                            "error": "手机访问前请先在电脑上修改初始密码（0427）"})
                            return
                        if valid:
                            server.unlock_ok(key)
                            cookie = f"{COOKIE_NAME}={server.auth_token}; HttpOnly; SameSite=Strict; Path=/"
                            self.send_json({"ok": True, "valid": True, "state": store.get_state()},
                                           extra={"Set-Cookie": cookie})
                        else:
                            server.unlock_failed(key)
                            fails = server.unlock_fail_count(key)
                            extra_err = ""
                            if 3 <= fails < 5:
                                extra_err = f"（再错 {5 - fails} 次将暂时锁定）"
                            self.send_json({"ok": True, "valid": False,
                                            "error": (f"密码不对，再想想我们的纪念日～{extra_err}" if extra_err else "")})
                        return
                    if p == "/api/settings":
                        st = store.update_settings(payload)
                        if "autoStart" in payload:
                            try:
                                import notifier
                                notifier.apply_auto_start(bool(payload["autoStart"]))
                            except Exception:
                                pass
                        if "lanEnabled" in payload:
                            try:
                                if payload["lanEnabled"]:
                                    server.enable_lan()
                                else:
                                    server.disable_lan()
                            except Exception:
                                pass
                            st = store.get_state()
                        if "widgetEnabled" in payload:
                            try:
                                if server.widget_api:
                                    server.widget_api(bool(payload["widgetEnabled"]))
                            except Exception:
                                pass
                        if any(k in payload for k in ("widgetTheme", "widgetOpacity", "widgetShowDays",
                                                      "widgetShowCouple", "widgetShowNote", "widgetShowDaily",
                                                      "widgetShape")):
                            try:
                                if server.widget_refresh_api:
                                    server.widget_refresh_api()
                            except Exception:
                                pass
                        self.send_json({"ok": True, "state": st})
                        return
                    if p == "/api/trash/restore":
                        res = store.restore_trash(int(payload.get("id")))
                        self.send_json({"ok": True, "restored": res, "state": store.get_state()})
                        return
                    if p == "/api/trash/delete":
                        store.delete_trash(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/trash/empty":
                        n = store.empty_trash()
                        self.send_json({"ok": True, "removed": n, "state": store.get_state()})
                        return
                    if p == "/api/photos/strip-exif":
                        res = store.strip_photo_metadata()
                        self.send_json({"ok": True, "checked": res["checked"], "cleaned": res["cleaned"], "state": store.get_state()})
                        return
                    if p == "/api/sync/now":
                        eng = server.sync_engine
                        if not eng:
                            self.send_json({"ok": False, "error": "同步服务未启动"}, 400)
                            return
                        res = eng.sync_now("manual")
                        if not res.get("ok"):
                            self.send_json(res, 400)
                            return
                        self.send_json({"ok": True, "result": res, "state": store.get_state()})
                        return
                    if p == "/api/sync/browse":
                        try:
                            from sync import pick_folder
                            path = pick_folder()
                        except Exception:
                            path = ""
                        self.send_json({"ok": True, "path": path})
                        return
                    if p == "/api/sync/e2ee":
                        eng = server.sync_engine
                        if not eng:
                            self.send_json({"ok": False, "error": "同步服务未启动"}, 400)
                            return
                        action = str(payload.get("action") or "").strip()
                        passphrase = str(payload.get("passphrase") or "")
                        if action == "enable":
                            res = eng.enable_encryption(passphrase)
                        elif action == "unlock":
                            res = eng.unlock_encryption(passphrase)
                        elif action == "disable":
                            res = eng.disable_encryption(passphrase)
                        else:
                            raise ValueError("未知操作")
                        self.send_json({"ok": True, **res, "state": store.get_state()})
                        return
                    if p == "/api/sync/webdav/test":
                        eng = server.sync_engine
                        if not eng:
                            self.send_json({"ok": False, "error": "同步服务未启动"}, 400)
                            return
                        res = eng.webdav_test()
                        self.send_json({"ok": True, **res})
                        return
                    if p == "/api/sync/conflict/resolve":
                        res = store.resolve_conflict(int(payload.get("id") or 0), str(payload.get("choice") or ""),
                                                     payload.get("fields") if isinstance(payload.get("fields"), dict) else {})
                        self.send_json({"ok": True, **res, "state": store.get_state()})
                        return
                    if p == "/api/cloud-backup/now":
                        eng = server.sync_engine
                        if not eng:
                            self.send_json({"ok": False, "error": "同步服务未启动"}, 400)
                            return
                        try:
                            res = eng.cloud_backup_now("manual")
                        except (ValueError, ConnectionError) as e:
                            self.send_json({"ok": False, "error": str(e)}, 400)
                            return
                        self.send_json({"ok": True, "result": res, "state": store.get_state()})
                        return
                    if p == "/api/cloud-backup/restore":
                        eng = server.sync_engine
                        if not eng:
                            self.send_json({"ok": False, "error": "同步服务未启动"}, 400)
                            return
                        try:
                            res = eng.cloud_backup_restore(str(payload.get("name") or ""))
                        except (ValueError, ConnectionError) as e:
                            self.send_json({"ok": False, "error": str(e)}, 400)
                            return
                        self.send_json({"ok": True, "state": res["state"]})
                        return
                    if p == "/api/book/export":
                        import book as book_mod
                        info = book_mod.export_book(store, payload.get("year"), theme=payload.get("theme") or "rose",
                                                    include_qa=payload.get("includeQa", True) is not False,
                                                    layout=payload.get("layout") or "classic",
                                                    cover_title=payload.get("coverTitle") or "",
                                                    dedication=payload.get("dedication") or "")
                        self.send_json({"ok": True, **info})
                        return
                    if p == "/api/book/pdf":
                        import book as book_mod
                        info = book_mod.export_book_pdf(store, payload.get("year"), theme=payload.get("theme") or "rose",
                                                        include_qa=payload.get("includeQa", True) is not False,
                                                        layout=payload.get("layout") or "classic",
                                                        cover_title=payload.get("coverTitle") or "",
                                                        dedication=payload.get("dedication") or "")
                        self.send_json({"ok": True, **info})
                        return
                    if p == "/api/book/open":
                        rel = str(payload.get("path") or "")
                        books_dir = (store.data_dir / "books").resolve()
                        try:
                            target = Path(rel).resolve()
                            target.relative_to(books_dir)
                        except Exception:
                            raise ValueError("只能打开 books 文件夹里的回忆书")
                        if target.suffix.lower() not in (".html", ".pdf") or not target.is_file():
                            raise ValueError("回忆书文件不存在")
                        try:
                            os.startfile(str(target))  # type: ignore[attr-defined]
                        except Exception as e:
                            raise ValueError(f"无法打开文件：{e}")
                        self.send_json({"ok": True})
                        return
                    if p == "/api/city/save":
                        cid = store.save_city(payload)
                        self.send_json({"ok": True, "id": cid, "state": store.get_state()})
                        return
                    if p == "/api/city/delete":
                        store.delete_city(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/city/rating":
                        store.set_rating(int(payload.get("id")), int(payload.get("rating")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/city/cover":
                        store.set_cover(int(payload.get("cityId")), int(payload.get("photoId")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/photo/update":
                        store.update_photo(int(payload.get("id")), payload.get("caption", ""))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/photo/delete":
                        store.delete_photo(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/anniversary/save":
                        aid = store.save_anniversary(payload)
                        self.send_json({"ok": True, "id": aid, "state": store.get_state()})
                        return
                    if p == "/api/anniversary/delete":
                        store.delete_anniversary(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/wish/save":
                        wid = store.save_wish(payload)
                        self.send_json({"ok": True, "id": wid, "state": store.get_state()})
                        return
                    if p == "/api/wish/done":
                        mid = store.set_wish_done(
                            int(payload.get("id")), bool(payload.get("done")),
                            note=payload.get("note") or "",
                            city_id=payload.get("cityId"), photo_id=payload.get("photoId"))
                        self.send_json({"ok": True, "momentId": mid, "state": store.get_state()})
                        return
                    if p == "/api/wish/delete":
                        store.delete_wish(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/note/save":
                        nid = store.save_note(payload)
                        self.send_json({"ok": True, "id": nid, "state": store.get_state()})
                        return
                    if p == "/api/note/delete":
                        store.delete_note(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/note/reply":
                        store.save_note_reply(int(payload.get("id")), payload.get("author", ""), payload.get("text", ""))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/wish/claim":
                        store.claim_wish(int(payload.get("id")), payload.get("by", ""))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/ask/save":
                        aid = store.save_ask(payload)
                        self.send_json({"ok": True, "id": aid, "state": store.get_state()})
                        return
                    if p == "/api/ask/answer":
                        store.answer_ask(int(payload.get("id")), payload.get("author", ""), payload.get("text", ""))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/ask/delete":
                        store.delete_ask(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/box/draw":
                        round_ = store.draw_box()
                        self.send_json({"ok": True, "round": round_, "state": store.get_state()})
                        return
                    if p == "/api/box/answer":
                        store.answer_box(payload.get("round"), payload.get("author", ""), payload.get("text", ""))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/box/delete":
                        store.delete_box_round(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/pet":
                        pet = store.pet_action(payload.get("action", ""))
                        self.send_json({"ok": True, "pet": pet})
                        return
                    if p == "/api/notify/test":
                        try:
                            import notifier
                            sent = notifier.send_test_toast()
                        except Exception:
                            sent = False
                        self.send_json({"ok": True, "sent": sent})
                        return
                    if p == "/api/daily/answer":
                        store.save_daily_answer(payload.get("author", ""), payload.get("text", ""),
                                                payload.get("date") or "", qid=payload.get("qid"))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/daily/skip":
                        store.skip_daily_question()
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/plan/save":
                        pid = store.save_plan(payload)
                        self.send_json({"ok": True, "id": pid, "state": store.get_state()})
                        return
                    if p == "/api/plan/done":
                        mid = store.set_plan_done(int(payload.get("id")), bool(payload.get("done")), note=payload.get("note") or "")
                        self.send_json({"ok": True, "momentId": mid, "state": store.get_state()})
                        return
                    if p == "/api/plan/delete":
                        store.delete_plan(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/moment/save":
                        mid = store.save_moment(payload)
                        self.send_json({"ok": True, "id": mid, "state": store.get_state()})
                        return
                    if p == "/api/moment/delete":
                        store.delete_moment(int(payload.get("id")))
                        self.send_json({"ok": True, "state": store.get_state()})
                        return
                    if p == "/api/backup/export":
                        info = store.export_backup()
                        self.send_json({"ok": True, **info})
                        return
                    if p == "/api/poster":
                        import poster as poster_mod
                        out = store.data_dir / "posters" / "poster.png"
                        poster_mod.make_poster(store, web_dir / "assets" / "world.json", out,
                                               template=str(payload.get("template") or "classic"),
                                               year=payload.get("year"))
                        self.send_json({"ok": True, "url": f"/media/posters/poster.png?t={int(time.time())}", "path": str(out)})
                        return
                    if p == "/api/quit":
                        self.send_json({"ok": True})
                        cb = server.on_quit
                        if cb:
                            threading.Timer(0.25, cb).start()
                        return
                    if p == "/api/window":
                        cb = server.window_api
                        res = cb(str(payload.get("action", ""))) if cb else {"ok": False, "managed": False}
                        if not res.get("ok") and res.get("error"):
                            self.send_json(res, 400)
                        else:
                            self.send_json({"ok": True, "managed": bool(res.get("managed")),
                                            "maximized": bool(res.get("maximized"))})
                        return
                    if p == "/api/open-folder":
                        target = payload.get("target", "data")
                        folder = {
                            "data": store.data_dir,
                            "backups": store.data_dir / "backups",
                            "photos": store.data_dir / "photos",
                            "posters": store.data_dir / "posters",
                            "books": store.data_dir / "books",
                        }.get(target, store.data_dir)
                        try:
                            os.startfile(str(folder))  # type: ignore[attr-defined]
                            self.send_json({"ok": True})
                        except Exception as e:
                            self.send_json({"ok": False, "error": str(e)})
                        return
                    self.send_json({"ok": False, "error": "未知接口"}, 404)
                except ValueError as e:
                    self.send_json({"ok": False, "error": str(e)}, 400)
                except Exception as e:
                    self.send_json({"ok": False, "error": f"服务器错误：{e}"}, 500)

        return Handler
