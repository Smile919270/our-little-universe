# -*- coding: utf-8 -*-
"""Windows tray icon, toast notifications and auto-start for 恋爱日志."""
from __future__ import annotations

import sys
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

MILESTONES = [
    (50, "相守 50 天"), (100, "相守 100 天"), (200, "相守 200 天"), (300, "相守 300 天"),
    (365, "相守一周年"), (520, "相守 520 天"), (600, "相守 600 天"), (800, "相守 800 天"),
    (1000, "相守 1000 天"), (1314, "相守 1314 天"), (1500, "相守 1500 天"), (2000, "相守 2000 天"),
    (2500, "相守 2500 天"), (3000, "相守 3000 天"), (3650, "相守十周年"),
]

_icon = None
_icon_lock = threading.Lock()


def _asset(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "web" / "assets" / name


def send_toast(title: str, msg: str, launch: str = "") -> bool:
    try:
        from winotify import Notification, audio

        icon = _asset("app.ico")
        toast = Notification(
            app_id="恋爱日志",
            title=title,
            msg=(msg or "")[:220],
            icon=str(icon) if icon.exists() else "",
            duration="short",
            launch=launch or "",
        )
        try:
            toast.set_audio(audio.Default, loop=False)
        except Exception:
            pass
        toast.show()
        return True
    except Exception:
        return False


def send_test_toast() -> bool:
    return send_toast("恋爱日志", "这是一条测试通知，说明系统通知已经正常工作啦。")


def apply_auto_start(enabled: bool) -> bool:
    """Add/remove 恋爱日志 from the current user's Windows Run key."""
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_SET_VALUE)
        try:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}"'
                else:
                    cmd = f'"{sys.executable}" "{Path(__file__).resolve().parent / "main.py"}"'
                winreg.SetValueEx(key, "恋爱日志", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, "恋爱日志")
                except FileNotFoundError:
                    pass
        finally:
            winreg.CloseKey(key)
        return True
    except Exception:
        return False


def _next_occ_days(item, today: date):
    """Days until the next occurrence of an anniversary dict (solar or lunar)."""
    try:
        import lunar as lunar_mod
        if isinstance(item, dict):
            d = lunar_mod.next_occurrence(item, today)
        else:
            d = lunar_mod.next_occurrence({"date": str(item or ""), "yearly": 1}, today)
    except Exception:
        return None
    if d is None:
        return None
    return (d - today).days


def reminder_texts(store) -> list[str]:
    st = store.get_state()
    today = date.today()
    today_s = today.isoformat()
    out = []
    try:
        sd = date.fromisoformat(st["settings"].get("startDate", ""))
        days = (today - sd).days + 1
    except Exception:
        days = 0
    for a in st.get("anniversaries", []):
        occ = _next_occ_days(a, today)
        if occ is not None and 0 <= occ <= 3:
            out.append(f"{a.get('title', '纪念日')}{'就是今天' if occ == 0 else f'还有 {occ} 天'}")
    for need, label in MILESTONES:
        if days == need:
            out.append(f"{label}就是今天")
        elif 0 < need - days <= 3:
            out.append(f"{label}还有 {need - days} 天")
    tomorrow_s = (today + timedelta(days=1)).isoformat()
    for p in st.get("plans", []):
        if p.get("done"):
            continue
        pd = p.get("date") or ""
        when = "今天" if pd == today_s else ("明天" if pd == tomorrow_s else "")
        if not when:
            continue
        t = (p.get("time") or "").strip()
        place = (p.get("place") or "").strip()
        extra = " ".join(x for x in (t, ("· " + place) if place else "") if x)
        out.append(f"{when}的计划：{p.get('title', '')}{('（' + extra + '）') if extra else ''}")
    return out


def on_this_day(store, today: date | None = None) -> list[str]:
    """Memories from previous years on today's month-day (「那年今日」push)."""
    today = today or date.today()
    md = today.strftime("%m-%d")
    out = []
    try:
        st = store.get_state()
    except Exception:
        return out
    for c in st.get("cities", []):
        d = c.get("date") or ""
        if len(d) >= 10 and d[5:10] == md:
            try:
                y = int(d[:4])
            except ValueError:
                continue
            if y < today.year:
                out.append(f"{today.year - y} 年前的今天，你们在{c.get('name', '')}")
    for m in st.get("moments", []):
        d = m.get("date") or ""
        if len(d) >= 10 and d[5:10] == md:
            try:
                y = int(d[:4])
            except ValueError:
                continue
            if y < today.year:
                title = (m.get("title") or "").strip()
                text = (m.get("text") or "").strip().replace("\n", " ")[:40]
                out.append(f"{today.year - y} 年前的今天：{title or text}")
    seen, uniq = set(), []
    for x in out:
        if x and x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq[:4]


def plan_due_now(plans, now: datetime):
    """Today's unfinished plans whose reminder window (30 min before ~ 60 min after) is open."""
    today_s = now.date().isoformat()
    out = []
    for p in plans:
        if p.get("done") or (p.get("date") or "") != today_s:
            continue
        t = (p.get("time") or "").strip()
        if len(t) < 4 or ":" not in t:
            continue
        try:
            hh, mm = [int(x) for x in t[:5].split(":")[:2]]
        except Exception:
            continue
        start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if start - timedelta(minutes=30) <= now <= start + timedelta(minutes=60):
            out.append((p, start))
    return out


def _scheduler_loop(store, port: int, stop_event: threading.Event):
    while not stop_event.wait(15):
        try:
            s = store.settings_map()
            if s.get("notify_enabled", "1") != "1":
                continue
            today = date.today().isoformat()
            if s.get("notify_reminder_date", "") != today:
                items = reminder_texts(store)
                if items:
                    send_toast("恋爱日志 · 温馨提醒", "；".join(items))
                    store._set_setting("notify_reminder_date", today)
            # timed reminder for plans that have a time (30 minutes before)
            try:
                now = datetime.now()
                raw_seen = s.get("notify_plan_seen") or ""
                seen = set(x for x in raw_seen.split(",") if x.startswith(today + ":"))
                due = plan_due_now(store.get_state().get("plans", []), now)
                changed = False
                for p, _start in due:
                    key = f"{today}:{p.get('uid') or p.get('id')}"
                    if key in seen:
                        continue
                    place = (p.get("place") or "").strip()
                    t = (p.get("time") or "").strip()
                    send_toast("恋爱日志 · 计划提醒",
                               f"「{p.get('title', '')}」{(' ' + t) if t else ''}{(' · ' + place) if place else ''}，别忘了哦～")
                    seen.add(key)
                    changed = True
                if changed:
                    store._set_setting("notify_plan_seen", ",".join(sorted(seen)[-80:]))
            except Exception:
                pass
            # v1.4: 「那年今日」push once a day (from 08:00) when there are memories from this day
            try:
                if s.get("notify_otd_seen", "") != today and datetime.now().hour >= 8:
                    items = on_this_day(store)
                    if items:
                        send_toast("恋爱日志 · 那年今日", "；".join(items[:2]))
                    store._set_setting("notify_otd_seen", today)
            except Exception:
                pass
            nt = (s.get("notify_time") or "20:00")[:5]
            if s.get("notify_daily_date", "") != today and datetime.now().strftime("%H:%M") >= nt:
                st = store.get_state()
                answers = st.get("daily", {}).get("answers", [])
                authors = {a.get("author") for a in answers}
                if len(authors) < 2:
                    msg = "TA 已经回答啦，就等你来揭晓～" if answers else "今天的问题已经准备好啦，来写下你的答案吧"
                    send_toast("恋爱日志 · 每日一问", msg)
                store._set_setting("notify_daily_date", today)
        except Exception:
            pass


def start(store, port: int, stop_event: threading.Event, icon_path: str = "",
          on_open=None, on_quit=None):
    global _icon
    t = threading.Thread(target=_scheduler_loop, args=(store, port, stop_event), daemon=True)
    t.start()
    try:
        import pystray
        from PIL import Image

        if not icon_path or not Path(icon_path).exists():
            return
        image = Image.open(icon_path).convert("RGBA")

        def _open(icon, item):
            if on_open:
                try:
                    on_open()
                except Exception:
                    pass

        def _test(icon, item):
            send_test_toast()

        def _quit(icon, item):
            stop_event.set()
            try:
                icon.stop()
            except Exception:
                pass
            if on_quit:
                try:
                    on_quit()
                except Exception:
                    pass

        menu = pystray.Menu(
            pystray.MenuItem("打开恋爱日志", _open, default=True),
            pystray.MenuItem("发送测试通知", _test),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", _quit),
        )
        with _icon_lock:
            _icon = pystray.Icon("OurLittleUniverse", image, "恋爱日志", menu)
            _icon.run_detached()
    except Exception:
        _icon = None


def stop():
    global _icon
    with _icon_lock:
        if _icon is not None:
            try:
                _icon.stop()
            except Exception:
                pass
            _icon = None
