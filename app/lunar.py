# -*- coding: utf-8 -*-
"""Chinese lunar calendar helpers (1900-2100) for lunar anniversaries / birthdays.

The data table is the classic 201-entry bit-packed lunar table: for each lunar year
(bits of ``info``):
  * bits 0x8000..0x10 -> months 1..12 (1 = 30 days, 0 = 29 days)
  * bits 0xf0000      -> leap month (0 = none, otherwise 1..12)
  * bit  0x10000      -> leap month has 30 days (1) or 29 days (0)
Base date: 1900-01-31 is lunar 1900-01-01.
"""
from __future__ import annotations

from datetime import date, timedelta

LUNAR_INFO = [
    0x04BD8, 0x04AE0, 0x0A570, 0x054D5, 0x0D260, 0x0D950, 0x16554, 0x056A0, 0x09AD0, 0x055D2,  # 1900-1909
    0x04AE0, 0x0A5B6, 0x0A4D0, 0x0D250, 0x1D255, 0x0B540, 0x0D6A0, 0x0ADA2, 0x095B0, 0x14977,  # 1910-1919
    0x04970, 0x0A4B0, 0x0B4B5, 0x06A50, 0x06D40, 0x1AB54, 0x02B60, 0x09570, 0x052F2, 0x04970,  # 1920-1929
    0x06566, 0x0D4A0, 0x0EA50, 0x06E95, 0x05AD0, 0x02B60, 0x186E3, 0x092E0, 0x1C8D7, 0x0C950,  # 1930-1939
    0x0D4A0, 0x1D8A6, 0x0B550, 0x056A0, 0x1A5B4, 0x025D0, 0x092D0, 0x0D2B2, 0x0A950, 0x0B557,  # 1940-1949
    0x06CA0, 0x0B550, 0x15355, 0x04DA0, 0x0A5B0, 0x14573, 0x052B0, 0x0A9A8, 0x0E950, 0x06AA0,  # 1950-1959
    0x0AEA6, 0x0AB50, 0x04B60, 0x0AAE4, 0x0A570, 0x05260, 0x0F263, 0x0D950, 0x05B57, 0x056A0,  # 1960-1969
    0x096D0, 0x04DD5, 0x04AD0, 0x0A4D0, 0x0D4D4, 0x0D250, 0x0D558, 0x0B540, 0x0B6A0, 0x195A6,  # 1970-1979
    0x095B0, 0x049B0, 0x0A974, 0x0A4B0, 0x0B27A, 0x06A50, 0x06D40, 0x0AF46, 0x0AB60, 0x09570,  # 1980-1989
    0x04AF5, 0x04970, 0x064B0, 0x074A3, 0x0EA50, 0x06B58, 0x055C0, 0x0AB60, 0x096D5, 0x092E0,  # 1990-1999
    0x0C960, 0x0D954, 0x0D4A0, 0x0DA50, 0x07552, 0x056A0, 0x0ABB7, 0x025D0, 0x092D0, 0x0CAB5,  # 2000-2009
    0x0A950, 0x0B4A0, 0x0BAA4, 0x0AD50, 0x055D9, 0x04BA0, 0x0A5B0, 0x15176, 0x052B0, 0x0A930,  # 2010-2019
    0x07954, 0x06AA0, 0x0AD50, 0x05B52, 0x04B60, 0x0A6E6, 0x0A4E0, 0x0D260, 0x0EA65, 0x0D530,  # 2020-2029
    0x05AA0, 0x076A3, 0x096D0, 0x04AFB, 0x04AD0, 0x0A4D0, 0x1D0B6, 0x0D250, 0x0D520, 0x0DD45,  # 2030-2039
    0x0B5A0, 0x056D0, 0x055B2, 0x049B0, 0x0A577, 0x0A4B0, 0x0AA50, 0x1B255, 0x06D20, 0x0ADA0,  # 2040-2049
    0x14B63, 0x09370, 0x049F8, 0x04970, 0x064B0, 0x168A6, 0x0EA50, 0x06B20, 0x1A6C4, 0x0AAE0,  # 2050-2059
    0x092E0, 0x0D2E3, 0x0C960, 0x0D557, 0x0D4A0, 0x0DA50, 0x05D55, 0x056A0, 0x0A6D0, 0x055D4,  # 2060-2069
    0x052D0, 0x0A9B8, 0x0A950, 0x0B4A0, 0x0B6A6, 0x0AD50, 0x055A0, 0x0ABA4, 0x0A5B0, 0x052B0,  # 2070-2079
    0x0B273, 0x06930, 0x07337, 0x06AA0, 0x0AD50, 0x14B55, 0x04B60, 0x0A570, 0x054E4, 0x0D160,  # 2080-2089
    0x0E968, 0x0D520, 0x0DAA0, 0x16AA6, 0x056D0, 0x04AE0, 0x0A9D4, 0x0A2D0, 0x0D150, 0x0F252,  # 2090-2099
    0x0D520,  # 2100
]
MIN_YEAR = 1900
MAX_YEAR = 2100
_BASE = date(1900, 1, 31)  # lunar 1900-01-01

MONTH_NAMES = ["", "正月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "冬月", "腊月"]
DAY_NAMES = [
    "", "初一", "初二", "初三", "初四", "初五", "初六", "初七", "初八", "初九", "初十",
    "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十",
    "廿一", "廿二", "廿三", "廿四", "廿五", "廿六", "廿七", "廿八", "廿九", "三十",
]


def _info(y: int) -> int:
    if y < MIN_YEAR or y > MAX_YEAR:
        raise ValueError("农历只支持 1900 - 2100 年")
    return LUNAR_INFO[y - MIN_YEAR]


def leap_month(y: int) -> int:
    """Leap month of lunar year ``y`` (0 = none)."""
    return _info(y) & 0xF


def leap_days(y: int) -> int:
    if leap_month(y):
        return 30 if (_info(y) & 0x10000) else 29
    return 0


def month_days(y: int, m: int) -> int:
    """Days of the regular lunar month ``m`` (1..12) in lunar year ``y``."""
    return 30 if (_info(y) & (0x10000 >> m)) else 29


def year_days(y: int) -> int:
    total = 348  # 12 * 29
    bit = 0x8000
    while bit > 0x8:
        if _info(y) & bit:
            total += 1
        bit >>= 1
    return total + leap_days(y)


def solar_to_lunar(d) -> tuple:
    """``date`` -> ``(lunar_year, month, day, is_leap)``."""
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    if d < _BASE or d > date(2100, 12, 31):
        raise ValueError("日期超出农历支持范围（1900-2100）")
    offset = (d - _BASE).days
    y = MIN_YEAR
    while y <= MAX_YEAR:
        yd = year_days(y)
        if offset < yd:
            break
        offset -= yd
        y += 1
    else:
        raise ValueError("日期超出农历支持范围")
    leap = leap_month(y)
    for m in range(1, 13):
        days = month_days(y, m)
        if offset < days:
            return (y, m, offset + 1, False)
        offset -= days
        if leap == m:
            days = leap_days(y)
            if offset < days:
                return (y, m, offset + 1, True)
            offset -= days
    raise ValueError("农历换算失败")


def lunar_to_solar(y: int, m: int, d: int, is_leap: bool = False) -> date:
    """Lunar ``(y, m, d)`` -> solar ``date``. ``d`` is clamped to the month length."""
    if m < 1 or m > 12:
        raise ValueError("农历月份需要在 1 - 12 之间")
    if d < 1:
        d = 1
    offset = 0
    for yy in range(MIN_YEAR, y):
        offset += year_days(yy)
    leap = leap_month(y)
    for mm in range(1, m):
        offset += month_days(y, mm)
        if leap == mm:
            offset += leap_days(y)
    if is_leap and leap == m:
        offset += month_days(y, m)
        days = leap_days(y)
    else:
        days = month_days(y, m)
    if d > days:
        d = days
    offset += d - 1
    return _BASE + timedelta(days=offset)


def lunar_text(m: int, d: int) -> str:
    """``(8, 15)`` -> ``'农历八月十五'``."""
    try:
        m = int(m)
        d = int(d)
    except (TypeError, ValueError):
        return "农历"
    if not (1 <= m <= 12) or not (1 <= d <= 30):
        return "农历"
    return f"农历{MONTH_NAMES[m]}{DAY_NAMES[d]}"


def next_lunar_solar(month: int, day: int, today: date, from_year: int | None = None) -> date | None:
    """Next solar date (>= today) of the regular lunar month/day.

    Leap months are ignored for birthdays (celebrated in the regular month); when the
    month has only 29 days and ``day`` is 30, the last day of that month is used.
    """
    try:
        month = int(month)
        day = int(day)
    except (TypeError, ValueError):
        return None
    if not (1 <= month <= 12) or not (1 <= day <= 30):
        return None
    try:
        ly = solar_to_lunar(today)[0]
    except Exception:
        ly = today.year
    start = from_year if from_year else ly
    for y in (start, start + 1, start + 2, start + 3):
        if y > MAX_YEAR:
            break
        try:
            cand = lunar_to_solar(y, month, day)
        except Exception:
            continue
        if cand >= today:
            return cand
    return None


def next_occurrence(item: dict, today: date) -> date | None:
    """Next occurrence date of an anniversary dict (solar or lunar), or None."""
    if not isinstance(item, dict):
        return None
    yearly = bool(int(item.get("yearly") or 0)) if not isinstance(item.get("yearly"), bool) else item["yearly"]
    if int(item.get("lunar") or 0) == 1:
        return next_lunar_solar(item.get("lunar_month"), item.get("lunar_day"), today)
    raw = (item.get("date") or "")[:10]
    try:
        d0 = date.fromisoformat(raw)
    except Exception:
        return None
    if not yearly:
        return d0
    for y in (today.year, today.year + 1, today.year + 2):
        try:
            cand = d0.replace(year=y)
        except ValueError:
            cand = date(y, 2, 28)
        if cand >= today:
            return cand
    return None
