# -*- coding: utf-8 -*-
"""Entry point for 恋爱日志 v1.9.0."""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

from server import AppServer
from store import APP_TITLE, VERSION, Store, resolve_data_dir
import launcher
import widget


def resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def web_dir() -> Path:
    return resource_dir() / "web"


def selftest(port: int) -> int:
    import http.cookiejar
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    with opener.open(base + "/api/ping", timeout=10) as r:
        ping = json.loads(r.read().decode("utf-8"))
    with opener.open(base + "/api/bootstrap", timeout=10) as r:
        boot = json.loads(r.read().decode("utf-8"))
    state = None
    pw = "0427" if boot.get("passwordEnabled") else ""
    req = urllib.request.Request(base + "/api/unlock", data=json.dumps({"password": pw}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with opener.open(req, timeout=10) as r:
            res = json.loads(r.read().decode("utf-8"))
        if res.get("valid"):
            state = res.get("state")
    except Exception:
        state = None
    with opener.open(base + "/", timeout=10) as r:
        html = r.read().decode("utf-8", "ignore")
    with opener.open(base + "/api/ping", timeout=10) as r:
        ping2 = json.loads(r.read().decode("utf-8"))
    assert ping.get("ok") and ping.get("version") == VERSION, ping
    assert "dataDir" not in ping, "ping must not leak dataDir before unlock"
    assert boot.get("ok") and "passwordEnabled" in boot, boot
    assert "恋爱日志" in html, "index.html not served"
    assert state and "cities" in state, "unlock failed in selftest"
    print(json.dumps({
        "ok": True, "version": VERSION, "cities": len((state or {}).get("cities", [])),
        "dataDir": (state or {}).get("dataDir", ""), "html_bytes": len(html),
    }, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve-only", action="store_true", help="only run the local HTTP server")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--data", default="")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--shell", default="auto", choices=["auto", "edge", "chrome", "webview", "browser"],
                    help="which window host to use (default: auto)")
    ap.add_argument("--lan", action="store_true", help="also listen on the local network for phones")
    args = ap.parse_args()

    if args.data:
        os.environ["OUR_UNIVERSE_DATA"] = args.data
    store = Store()
    srv = AppServer(store, web_dir(), port=args.port)
    port = srv.start()
    if args.lan:
        srv.enable_lan()

    if args.selftest:
        try:
            return selftest(port)
        finally:
            srv.stop()

    if args.serve_only:
        print(f"http://127.0.0.1:{port}/", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            srv.stop()
        return 0

    # Only one copy of the app may run at a time; a second launch just brings
    # the existing window to the front.
    if not launcher.acquire_single_instance():
        launcher.focus_existing_window()
        srv.stop()
        return 0

    url = f"http://127.0.0.1:{port}/"
    srv.on_quit = launcher.request_quit
    srv.window_api = launcher.window_action
    stop_notify = threading.Event()
    try:
        import notifier
        notifier.start(store, port, stop_notify, icon_path=str(web_dir() / "assets" / "icon.png"),
                       on_open=lambda: launcher.window_action("show"), on_quit=launcher.request_quit)
    except Exception:
        pass
    # v1.4 desktop floating widget (always-on-top day counter / countdown)
    try:
        widget.configure(store, store.data_dir, on_open=lambda: launcher.window_action("show"))
        srv.widget_api = widget.apply
        srv.widget_refresh_api = widget.refresh
        if store.settings_map().get("widget_enabled", "0") == "1":
            widget.apply(True)
    except Exception:
        pass
    try:
        return launcher.open_app_window(url, store.data_dir, debug=args.debug, prefer=args.shell,
                                        icon_path=str(web_dir() / "assets" / "app.ico"))
    finally:
        stop_notify.set()
        try:
            widget.stop()
        except Exception:
            pass
        try:
            notifier.stop()
        except Exception:
            pass
        srv.stop()


if __name__ == "__main__":
    sys.exit(main() or 0)
