# -*- coding: utf-8 -*-
"""Tiny in-process WebDAV server used by the tests (no external dependencies).

Supports Basic auth, MKCOL, PUT, GET, HEAD, DELETE and PROPFIND (Depth 0/1) under a
``/dav`` prefix, which is enough for the app's WebDAV sync backend.
"""
from __future__ import annotations

import base64
import email.utils
import shutil
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape


class FakeWebDAV:
    def __init__(self, root, user="davuser", password="davpass", prefix="/dav"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.user = user
        self.password = password
        self.prefix = prefix.rstrip("/")
        self.httpd = None
        self.thread = None
        self.requests = []

    def start(self):
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _auth_ok(self):
                want = "Basic " + base64.b64encode(f"{parent.user}:{parent.password}".encode("utf-8")).decode("ascii")
                if (self.headers.get("Authorization") or "").strip() == want:
                    return True
                self._send(401, b"unauthorized", "text/plain; charset=utf-8",
                           extra={"WWW-Authenticate": 'Basic realm="fake-dav"'})
                return False

            def _send(self, code, body=b"", ctype="application/octet-stream", extra=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD" and body:
                    self.wfile.write(body)

            def _local(self):
                parsed = urllib.parse.urlparse(self.path)
                p = urllib.parse.unquote(parsed.path)
                if not p.startswith(parent.prefix):
                    return None
                rel = p[len(parent.prefix):].strip("/")
                if ".." in rel.split("/"):
                    return None
                target = parent.root / rel if rel else parent.root
                try:
                    target.resolve().relative_to(parent.root.resolve())
                except Exception:
                    return None
                return target

            def _href(self, target):
                rel = target.relative_to(parent.root).as_posix() if target != parent.root else ""
                href = parent.prefix + "/" + (urllib.parse.quote(rel) if rel else "")
                if target.is_dir() and not href.endswith("/"):
                    href += "/"
                return href

            def _read_body(self):
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = 0
                return self.rfile.read(n) if n else b""

            def _prop_entry(self, target):
                st = target.stat()
                lm = email.utils.formatdate(st.st_mtime, usegmt=True)
                if target.is_dir():
                    rtype = "<d:resourcetype><d:collection/></d:resourcetype>"
                    size = ""
                else:
                    rtype = "<d:resourcetype/>"
                    size = f"<d:getcontentlength>{st.st_size}</d:getcontentlength>"
                return (
                    "<d:response>"
                    f"<d:href>{escape(self._href(target))}</d:href>"
                    "<d:propstat><d:prop>"
                    f"{rtype}{size}<d:getlastmodified>{lm}</d:getlastmodified>"
                    "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
                    "</d:response>"
                )

            def do_MKCOL(self):
                parent.requests.append(("MKCOL", self.path))
                if not self._auth_ok():
                    return
                t = self._local()
                if t is None:
                    self._send(403); return
                if t.exists():
                    self._send(405); return
                if not t.parent.is_dir():
                    self._send(409); return
                t.mkdir()
                self._send(201)

            def do_PUT(self):
                parent.requests.append(("PUT", self.path))
                if not self._auth_ok():
                    return
                t = self._local()
                body = self._read_body()
                if t is None or t.is_dir():
                    self._send(403); return
                if not t.parent.is_dir():
                    self._send(409); return
                t.write_bytes(body)
                self._send(201)

            def do_GET(self):
                parent.requests.append(("GET", self.path))
                if not self._auth_ok():
                    return
                t = self._local()
                if t is None or not t.is_file():
                    self._send(404, b"not found", "text/plain"); return
                self._send(200, t.read_bytes())

            def do_HEAD(self):
                if not self._auth_ok():
                    return
                t = self._local()
                if t is None or not t.exists():
                    self._send(404); return
                st = t.stat()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(st.st_size if t.is_file() else 0))
                self.end_headers()

            def do_DELETE(self):
                parent.requests.append(("DELETE", self.path))
                if not self._auth_ok():
                    return
                t = self._local()
                if t is None or not t.exists():
                    self._send(404); return
                try:
                    if t.is_dir():
                        t.rmdir()
                    else:
                        t.unlink()
                except OSError:
                    self._send(409); return
                self._send(204)

            def do_PROPFIND(self):
                parent.requests.append(("PROPFIND", self.path))
                self._read_body()
                if not self._auth_ok():
                    return
                t = self._local()
                if t is None or not t.exists():
                    self._send(404, b"not found", "text/plain"); return
                depth = (self.headers.get("Depth") or "1").strip()
                entries = [self._prop_entry(t)]
                if t.is_dir() and depth != "0":
                    for child in sorted(t.iterdir(), key=lambda x: x.name):
                        entries.append(self._prop_entry(child))
                xml = ('<?xml version="1.0" encoding="utf-8"?>'
                       '<d:multistatus xmlns:d="DAV:">' + "".join(entries) + "</d:multistatus>").encode("utf-8")
                self._send(207, xml, "application/xml; charset=utf-8")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    @property
    def port(self):
        return self.httpd.server_address[1]

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}{self.prefix}/"

    def stop(self):
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None

    def cleanup(self):
        self.stop()
        shutil.rmtree(self.root, ignore_errors=True)
