# -*- coding: utf-8 -*-
"""Memory book exporter (v1.8): a self-contained, printable HTML / PDF album.

``build_book(store, year)`` returns a single HTML document with every photo embedded as
a base64 data URI, so the exported file can be copied to another computer or printed
without any network access. ``export_book_pdf`` renders that HTML with the headless
Edge / Chrome already used by the app window.  v1.8 adds three page layouts
(classic portrait / landscape magazine / two-column photo + text) plus a custom
cover title and dedication.
"""
from __future__ import annotations

import base64
import html
import io
import subprocess
import tempfile
import shutil
from datetime import date, datetime
from pathlib import Path

from PIL import Image, ImageOps

from store import VERSION, haversine_km

SOURCE_LABELS = {"manual": "回忆碎片", "wish": "心愿达成", "plan": "计划完成", "daily": "每日一问"}
HEART_FILL = "#D62F5C"
HEART_EMPTY = "#E9CDD3"

# v1.7 book themes: name + CSS overrides appended after the base stylesheet
BOOK_THEMES = {"rose": "经典玫瑰", "night": "星夜", "cream": "奶油晨光"}
# v1.8 book layouts: page size and city page composition
BOOK_LAYOUTS = {"classic": "经典竖版", "magazine": "横向杂志", "columns": "双栏图文"}
_THEME_CSS = {
    "night": """
body { background: #0F1424; color: #E8ECF8; }
.page { background: #161C30; box-shadow: 0 10px 30px rgba(0, 0, 0, .45); }
.cover, .ending { background: linear-gradient(160deg, #0B1020 0%, #16213E 46%, #2A3A6E 100%); }
.cover .names .amp, .cover .days b { color: #F3C96B; }
.cover .title, .ending .names-small { color: #FFE7D8; }
.cover .kicker, .cover .sub, .cover .foot, .ending .foot { color: #B9C3DE; }
.cover .rule { background: linear-gradient(90deg, rgba(243,201,107,0), #F3C96B, rgba(243,201,107,0)); }
.phead .t { color: #F2E9D8; } .phead .t small, .phead .n { color: #9AA6C8; }
.pfoot { color: #7F8CB0; border-top-color: #2A3350; }
.lead { color: #C9D2EA; } .lead b { color: #F3C96B; }
.stat { background: #1D2440; border-color: #2C3658; } .stat b { color: #F3C96B; } .stat span { color: #A9B4D4; }
.toc h3 { color: #F2E9D8; } .toc-item { border-bottom-color: #2C3658; } .toc-item .y { color: #F3C96B; }
.toc-item .d { color: #C9D2EA; } .toc-item .p { color: #8E9ABC; }
.toc-cities .tc { background: #1D2440; border-color: #2C3658; color: #C9D2EA; }
.chapter { background: linear-gradient(150deg, #1A2138 0%, #202A4A 55%, #28325A 100%); }
.chapter .yr { color: #F3C96B; } .chapter .yr-sub { color: #A9B4D4; } .chapter .ch-line { background: #F3C96B; }
.chapter .ch-desc { color: #D6DDF2; } .chapter .ch-desc b { color: #F3C96B; }
.chapter .ch-stat b { color: #F3C96B; } .chapter .ch-stat span { color: #A9B4D4; }
.city-head { border-bottom-color: #2C3658; } .city-head .idx { color: #3A4874; } .city-head .meta { color: #A9B4D4; }
.story { color: #D6DDF2; border-left-color: #F3C96B; } .story.empty { color: #8E9ABC; border-left-color: #2C3658; }
.section-t { color: #F3C96B; } .section-t::after { background: #2C3658; }
.mems li { color: #D6DDF2; border-bottom-color: #2A3350; } .mems li .d { color: #8E9ABC; }
.tag { color: #F3C96B; background: #232C4C; border-color: #3A4874; }
.note-card { background: #1D2440; border-color: #2C3658; } .note-card .who { color: #F3C96B; }
.note-card .txt { color: #D6DDF2; } .note-card .dt { color: #8E9ABC; }
.moment-card { border-bottom-color: #2C3658; } .moment-card .md { color: #F3C96B; }
.moment-card .mt { color: #F2E9D8; } .moment-card .mx { color: #C9D2EA; } .moment-card .ms { color: #8E9ABC; }
.wish-line { color: #D6DDF2; border-bottom-color: #2A3350; } .wish-line .wd { color: #8E9ABC; }
.hero .cap, .pola .cap { color: #B9C3DE; }
.qa-date { color: #F3C96B; } .qa-item { border-bottom-color: #2C3658; }
.qa-q { color: #F2E9D8; } .qa-a { background: #1D2440; border-color: #2C3658; }
.qa-a .who { color: #F3C96B; } .qa-a .txt { color: #D6DDF2; } .qa-empty { color: #8E9ABC; }
.hearts path, .wish-line svg path, .qa-a .hrt path, .cover .heart-big path, .ending .heart-big path { fill: #F3C96B; stroke: #F3C96B; }
""",
    "cream": """
body { background: #F3EBDD; color: #4A3524; }
.page { background: #FFFDF8; box-shadow: 0 10px 30px rgba(120, 86, 40, .16); }
.cover, .ending { background: linear-gradient(160deg, #5A3A22 0%, #8A5A32 46%, #C98A4B 100%); color: #FFF8EC; }
.cover .names .amp, .cover .days b { color: #FFD9A0; }
.cover .title, .ending .names-small { color: #FFF3E0; }
.cover .kicker, .cover .sub, .cover .foot, .ending .foot { color: #F3D9B8; }
.cover .rule { background: linear-gradient(90deg, rgba(255,217,160,0), #FFD9A0, rgba(255,217,160,0)); }
.phead .t { color: #4A3524; } .phead .t small, .phead .n { color: #A08260; }
.pfoot { color: #A08260; border-top-color: #EADCC4; }
.lead { color: #5C4530; } .lead b { color: #B5651D; }
.stat { background: #FBF1E2; border-color: #EFDFC6; } .stat b { color: #B5651D; } .stat span { color: #8C6F52; }
.toc h3 { color: #5C4530; } .toc-item { border-bottom-color: #EADCC4; } .toc-item .y { color: #B5651D; }
.toc-item .d { color: #5C4530; } .toc-item .p { color: #A08260; }
.toc-cities .tc { background: #FBF1E2; border-color: #EFDFC6; color: #5C4530; }
.chapter { background: linear-gradient(150deg, #FFF8EC 0%, #FBEFD9 55%, #F6E3C6 100%); }
.chapter .yr { color: #B5651D; } .chapter .yr-sub { color: #8C6F52; } .chapter .ch-line { background: #B5651D; }
.chapter .ch-desc { color: #4A3524; } .chapter .ch-desc b { color: #B5651D; }
.chapter .ch-stat b { color: #B5651D; } .chapter .ch-stat span { color: #8C6F52; }
.city-head { border-bottom-color: #EADCC4; } .city-head .idx { color: #E7D2B4; } .city-head .meta { color: #8C6F52; }
.story { color: #4A3524; border-left-color: #E0B07A; } .story.empty { color: #A08260; border-left-color: #EFDFC6; }
.section-t { color: #B5651D; } .section-t::after { background: #EADCC4; }
.mems li { color: #4A3524; border-bottom-color: #EADCC4; } .mems li .d { color: #A08260; }
.tag { color: #B5651D; background: #FBF1E2; border-color: #E8D2B2; }
.note-card { background: #FBF3E6; border-color: #EFDFC6; } .note-card .who { color: #B5651D; }
.note-card .txt { color: #4A3524; } .note-card .dt { color: #A08260; }
.moment-card { border-bottom-color: #EADCC4; } .moment-card .md { color: #B5651D; }
.moment-card .mt { color: #3F2C1C; } .moment-card .mx { color: #5C4530; } .moment-card .ms { color: #A08260; }
.wish-line { color: #4A3524; border-bottom-color: #EADCC4; } .wish-line .wd { color: #A08260; }
.hero .cap, .pola .cap { color: #8C6F52; }
.qa-date { color: #B5651D; } .qa-item { border-bottom-color: #EADCC4; }
.qa-q { color: #4A3524; } .qa-a { background: #FBF3E6; border-color: #EFDFC6; }
.qa-a .who { color: #B5651D; } .qa-a .txt { color: #4A3524; } .qa-empty { color: #A08260; }
.hearts path, .wish-line svg path, .qa-a .hrt path, .cover .heart-big path, .ending .heart-big path { fill: #FFD9A0; stroke: #FFD9A0; }
""",
}

_EXTRA_CSS = """
html { scroll-behavior: smooth; }
a.toc-item { text-decoration: none; color: inherit; }
.toc-item:hover .d { text-decoration: underline; }
.toc-cities { margin-top: 5mm; }
.toc-cities h4 { font-size: 9.5pt; color: #9A6B78; letter-spacing: .16em; margin: 0 0 2.5mm; font-weight: 400; }
.toc-cities .tc { display: inline-block; text-decoration: none; font-size: 8.6pt; color: #5A3340; background: #FFF1EA; border: .3mm solid #F5DCD4; border-radius: 8mm; padding: .8mm 2.8mm; margin: 0 1.4mm 1.6mm 0; }
.qa-item { padding: 3mm 0 3.4mm; border-bottom: .3mm dashed #EBCFC9; }
.qa-head { display: flex; align-items: baseline; gap: 3mm; margin-bottom: 1.6mm; }
.qa-date { font-size: 8.4pt; color: #B8254C; letter-spacing: .04em; flex: none; width: 22mm; }
.qa-q { font-size: 10.2pt; font-weight: 700; color: #3B1D2B; line-height: 1.65; }
.qa-ans { display: grid; grid-template-columns: 1fr 1fr; gap: 2.5mm; margin-top: 2mm; }
.qa-a { background: #FFF3EE; border: .3mm solid #F5DDD5; border-radius: 2.6mm; padding: 2.6mm 3.2mm; }
.qa-a .who { font-size: 8.2pt; color: #B8254C; letter-spacing: .08em; margin-bottom: .8mm; }
.qa-a .txt { font-size: 9.2pt; line-height: 1.8; color: #4A2635; white-space: pre-wrap; }
.qa-a.missing { background: transparent; border-style: dashed; }
.qa-a.missing .txt, .qa-empty { font-size: 8.8pt; color: #A8828D; font-style: italic; }
.qa-more { margin-top: 3mm; font-size: 8.4pt; color: #A8828D; text-align: right; }
"""

# v1.8 layout overrides: appended after the base CSS and the colour theme
_LAYOUT_CSS = {
    "magazine": """
@page { size: A4 landscape; margin: 0; }
.page { width: 297mm; height: 210mm; padding: 12mm 16mm 16mm; }
.phead { margin-bottom: 3mm; }
.pfoot { left: 16mm; right: 16mm; bottom: 6mm; padding-top: 2mm; }
.cover .inner, .ending .inner { padding: 0 30mm; }
.cover .heart-big { width: 19mm; height: 19mm; margin-bottom: 5mm; }
.cover .kicker { margin-bottom: 4mm; }
.cover .names { font-size: 38pt; margin-bottom: 4mm; }
.cover .title { font-size: 16pt; margin-bottom: 2mm; }
.cover .rule { margin: 5mm auto; }
.cover .foot, .ending .foot { bottom: 9mm; }
.ending .heart-big { width: 14mm; height: 14mm; margin-bottom: 4mm; }
.ending .big { font-size: 24pt; margin-bottom: 4mm; }
.ending .line { line-height: 1.85; }
.lead { font-size: 10pt; line-height: 1.85; margin-bottom: 5mm; }
.stat-grid { grid-template-columns: repeat(8, 1fr); gap: 3mm; margin-bottom: 6mm; }
.stat { padding: 3mm 1mm 2.4mm; border-radius: 3mm; }
.stat b { font-size: 17pt; } .stat span { font-size: 7.6pt; letter-spacing: 0; }
.toc h3 { margin-bottom: 2.5mm; }
.toc-item { padding: 2mm 0; }
.toc-item .y { font-size: 13pt; } .toc-item .d { font-size: 9.4pt; } .toc-item .p { font-size: 8.4pt; }
.toc-cities { margin-top: 3mm; }
.toc-cities h4 { margin-bottom: 1.6mm; }
.toc-cities .tc { font-size: 8pt; padding: .6mm 2.4mm; margin-bottom: 1.2mm; }
.chapter .yr { font-size: 82pt; } .chapter .yr-sub { margin: 3mm 0 7mm; } .chapter .ch-line { margin-bottom: 6mm; }
.chapter .ch-desc { font-size: 11.5pt; max-width: 200mm; } .chapter .ch-stats { margin-top: 8mm; }
.city-head { margin-bottom: 2.5mm; padding-bottom: 2mm; }
.city-head .nm { font-size: 21pt; } .city-head .idx { font-size: 26pt; }
.mag-body { display: grid; grid-template-columns: 1.04fr .96fr; gap: 7mm; height: 139mm; overflow: hidden; }
.mag-left, .mag-right { min-width: 0; overflow: hidden; }
.mag-left .hero { width: 100%; margin: 0 0 3mm; padding: 2.4mm 2.4mm 2mm; transform: none; }
.mag-left .hero img { max-height: 70mm; }
.mag-left .grid { gap: 3mm; margin-top: 0; }
.mag-left .pola { padding: 1.8mm 1.8mm 1.4mm; }
.mag-left .pola img { height: 29mm; }
.mag-left .grid.single { max-width: 72mm; margin-left: auto; margin-right: auto; }
.mag-left .grid.single .pola img { height: 40mm; }
.mag-right .story { font-size: 9.8pt; line-height: 1.8; margin-bottom: 2.5mm; padding-left: 4mm; }
.mag-right .section-t { margin: 1.6mm 0 1mm; font-size: 10pt; }
.mag-right .mems li { padding: 1.1mm 0; font-size: 9pt; }
.mag-right .mems li .d { width: 20mm; font-size: 8pt; }
.mag-right .tags { margin-top: 2.2mm; } .mag-right .tag { font-size: 8pt; padding: .5mm 2.4mm; margin-bottom: 1mm; }
.mag-empty { border: .4mm dashed rgba(140, 110, 120, .38); border-radius: 3mm; height: 64mm; display: flex; align-items: center; justify-content: center; text-align: center; padding: 0 12mm; font-size: 9.6pt; opacity: .72; line-height: 1.9; }
.qa-item { padding: 2mm 0 2.4mm; }
.qa-ans { gap: 2.2mm; } .qa-a { padding: 2mm 2.8mm; } .qa-a .txt { font-size: 8.8pt; line-height: 1.65; }
.qa-q { font-size: 9.6pt; }
.moment-card { padding: 2.2mm 0; } .note-card { margin-bottom: 2.4mm; padding: 3mm 4mm; }
.wish-line { padding: 1.8mm 0; }
""",
    "columns": """
.col-body { display: grid; grid-template-columns: 1fr 1fr; gap: 6mm; align-items: start; }
.col-photos, .col-text { min-width: 0; }
.col-photos .hero { width: 100%; margin: 0 0 4mm; padding: 2.4mm 2.4mm 2mm; transform: none; }
.col-photos .hero img { max-height: 58mm; }
.col-photos .grid { grid-template-columns: 1fr 1fr; gap: 3mm; margin-top: 0; }
.col-photos .grid.single { grid-template-columns: 1fr; max-width: 64mm; margin: 0 auto; }
.col-photos .pola { transform: none; padding: 1.8mm 1.8mm 1.4mm; }
.col-photos .pola img { height: 28mm; }
.col-photos .grid.single .pola img { height: 40mm; }
.col-text .story { font-size: 9.8pt; line-height: 1.9; margin-bottom: 3mm; padding-left: 4mm; }
.col-text .section-t { margin: 2mm 0 1mm; font-size: 10pt; }
.col-text .mems li { padding: 1.2mm 0; font-size: 9.2pt; }
.col-text .mems li .d { width: 19mm; font-size: 8pt; }
.col-text .tags { margin-top: 2.5mm; }
.col-empty { border: .4mm dashed rgba(140, 110, 120, .38); border-radius: 3mm; padding: 12mm 8mm; text-align: center; font-size: 9.6pt; opacity: .72; line-height: 1.9; }
.qa-item { padding: 2.4mm 0 2.8mm; }
.qa-a .txt { font-size: 9pt; line-height: 1.7; }
.moment-card { padding: 2.4mm 0; } .note-card { margin-bottom: 2.6mm; padding: 3mm 4mm; }
""",
}

_CSS = """
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  background: #EFE3DC;
  color: #3B1D2B;
  font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans SC", "Hiragino Sans GB", sans-serif;
  font-size: 10.5pt;
  line-height: 1.75;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}
.serif { font-family: "Songti SC", "STSong", "Noto Serif SC", "Source Han Serif SC", "SimSun", serif; }
.page {
  position: relative;
  width: 210mm;
  height: 297mm;
  margin: 8mm auto;
  padding: 14mm 15mm 20mm;
  background: #FFF9F4;
  overflow: hidden;
  page-break-after: always;
  break-after: page;
  box-shadow: 0 10px 30px rgba(90, 40, 55, .18);
}
.page:last-child { page-break-after: auto; break-after: auto; }
@media print {
  body { background: #fff; }
  .page { margin: 0; box-shadow: none; }
}
@page { size: A4; margin: 0; }
.cover, .ending {
  background: linear-gradient(160deg, #2C1420 0%, #5E1F37 46%, #A92A4E 100%);
  color: #FFF3EC;
  padding: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
}
.cover .blob, .ending .blob { position: absolute; border-radius: 50%; filter: blur(2px); opacity: .55; }
.cover .b1 { width: 120mm; height: 120mm; right: -42mm; top: -38mm; background: radial-gradient(circle at 35% 35%, rgba(255,196,170,.75), rgba(255,196,170,0) 68%); }
.cover .b2 { width: 150mm; height: 150mm; left: -60mm; bottom: -70mm; background: radial-gradient(circle at 60% 40%, rgba(255,150,180,.55), rgba(255,150,180,0) 70%); }
.cover .b3 { width: 70mm; height: 70mm; left: 12mm; top: 30mm; background: radial-gradient(circle at 50% 50%, rgba(240,195,107,.32), rgba(240,195,107,0) 70%); }
.cover .frame { position: absolute; inset: 9mm; border: 0.6mm solid rgba(255,236,220,.34); border-radius: 4mm; }
.cover .inner, .ending .inner { position: relative; z-index: 2; padding: 0 22mm; }
.cover .heart-big { width: 26mm; height: 26mm; margin: 0 auto 10mm; }
.cover .kicker { letter-spacing: .55em; font-size: 9.5pt; color: #F3C9B4; margin-bottom: 6mm; }
.cover .names { font-size: 34pt; line-height: 1.25; letter-spacing: .08em; margin: 0 0 6mm; font-weight: 700; }
.cover .names .amp { color: #F0C36B; font-weight: 400; margin: 0 3mm; }
.cover .title { font-size: 15pt; letter-spacing: .35em; color: #FFE7D8; margin-bottom: 3mm; }
.cover .dedication { font-size: 11.5pt; line-height: 1.95; color: #FFE7D8; max-width: 128mm; margin: 0 auto 1mm; white-space: pre-wrap; font-family: "Kaiti SC", "STKaiti", "KaiTi", "Songti SC", serif; }
.cover .sub { font-size: 10pt; color: #E9C3B2; letter-spacing: .12em; }
.cover .rule { width: 34mm; height: .5mm; background: linear-gradient(90deg, rgba(240,195,107,0), #F0C36B, rgba(240,195,107,0)); margin: 9mm auto; }
.cover .days { font-size: 11pt; color: #FFE0CF; }
.cover .days b { font-size: 22pt; color: #FFD9A1; font-family: "Songti SC", "STSong", serif; margin: 0 1.5mm; }
.cover .foot, .ending .foot { position: absolute; bottom: 16mm; left: 0; right: 0; font-size: 8.5pt; color: #E2B7A4; letter-spacing: .14em; z-index: 2; }
.ending .heart-big { width: 18mm; height: 18mm; margin: 0 auto 8mm; }
.ending .big { font-size: 26pt; letter-spacing: .3em; margin-bottom: 6mm; }
.ending .line { font-size: 10.5pt; color: #F3D3C3; line-height: 2; }
.ending .names-small { margin-top: 8mm; font-size: 12pt; color: #FFE0CF; letter-spacing: .12em; }

.phead { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 5mm; }
.phead .t { font-size: 18pt; font-weight: 700; letter-spacing: .06em; }
.phead .t small { font-size: 9.5pt; color: #9A6B78; font-weight: 400; letter-spacing: .12em; margin-left: 3mm; }
.phead .n { font-size: 8.5pt; color: #B08A95; letter-spacing: .2em; }
.pfoot { position: absolute; left: 15mm; right: 15mm; bottom: 7mm; display: flex; justify-content: space-between; font-size: 8pt; color: #B08A95; letter-spacing: .14em; border-top: .3mm solid #F2DDD8; padding-top: 2.5mm; }
.lead { font-size: 11pt; line-height: 2; color: #5A3340; margin: 0 0 8mm; }
.lead b { color: #B8254C; }
.stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 3.5mm; margin-bottom: 9mm; }
.stat { background: #FFF1EA; border: .3mm solid #F5DCD4; border-radius: 3.5mm; padding: 4mm 2mm 3.4mm; text-align: center; }
.stat b { display: block; font-size: 19pt; color: #B8254C; font-family: "Songti SC", "STSong", serif; line-height: 1.2; }
.stat span { font-size: 8.5pt; color: #8A5A68; letter-spacing: .08em; }
.toc { margin-top: 2mm; }
.toc h3 { font-size: 12pt; margin: 0 0 4mm; color: #5A3340; letter-spacing: .1em; }
.toc-item { display: flex; align-items: baseline; gap: 3mm; padding: 3.2mm 0; border-bottom: .3mm dashed #EBCFC9; }
.toc-item .y { font-size: 15pt; color: #B8254C; font-family: "Songti SC", "STSong", serif; font-weight: 700; width: 22mm; }
.toc-item .d { flex: 1; color: #5A3340; font-size: 10pt; }
.toc-item .p { color: #9A6B78; font-size: 9pt; }

.chapter { display: flex; flex-direction: column; justify-content: center; background: linear-gradient(150deg, #FFF6EF 0%, #FFE9E2 55%, #FFDCE3 100%); }
.chapter .yr { font-size: 78pt; line-height: 1; color: #D62F5C; font-family: "Songti SC", "STSong", "Noto Serif SC", serif; font-weight: 700; letter-spacing: .02em; opacity: .92; }
.chapter .yr-sub { font-size: 13pt; letter-spacing: .5em; color: #8A5A68; margin: 4mm 0 10mm 1.5mm; }
.chapter .ch-line { width: 24mm; height: .7mm; background: #D62F5C; margin-bottom: 8mm; }
.chapter .ch-desc { font-size: 12pt; line-height: 2.1; color: #4A2635; max-width: 128mm; }
.chapter .ch-desc b { color: #B8254C; }
.chapter .ch-stats { display: flex; gap: 8mm; margin-top: 12mm; }
.chapter .ch-stat b { display: block; font-size: 20pt; color: #B8254C; font-family: "Songti SC", "STSong", serif; line-height: 1.2; }
.chapter .ch-stat span { font-size: 8.5pt; color: #8A5A68; letter-spacing: .12em; }

.city-head { display: flex; align-items: flex-end; justify-content: space-between; border-bottom: .5mm solid #F0D3CE; padding-bottom: 3mm; margin-bottom: 4mm; }
.city-head .idx { font-size: 30pt; color: #EBC9CE; font-family: "Songti SC", "STSong", serif; line-height: 1; margin-right: 4mm; font-weight: 700; }
.city-head .nm { font-size: 24pt; font-weight: 700; letter-spacing: .08em; line-height: 1.15; }
.city-head .meta { font-size: 8.8pt; color: #8A5A68; letter-spacing: .06em; margin-top: 1.6mm; }
.city-head .hearts { white-space: nowrap; padding-bottom: 1.5mm; }
.city-head .hearts svg { width: 4.6mm; height: 4.6mm; margin-left: 1mm; vertical-align: middle; }
.story { font-size: 10.5pt; line-height: 2; color: #4A2635; margin: 0 0 4.5mm; padding: 0 0 0 5mm; border-left: .7mm solid #F0B8C2; white-space: pre-wrap; }
.story.empty { color: #A8828D; border-left-color: #F0DDD8; font-style: italic; }
.hero { margin: 0 auto 3mm; width: 112mm; background: #fff; padding: 3.2mm 3.2mm 2.8mm; border-radius: 1.5mm; box-shadow: 0 3mm 8mm rgba(120, 50, 70, .16); transform: rotate(-.8deg); }
.hero img { display: block; width: 100%; max-height: 86mm; object-fit: cover; border-radius: .8mm; }
.hero .cap { text-align: center; font-size: 9.5pt; color: #7A4A58; padding-top: 2mm; font-family: "Kaiti SC", "STKaiti", "KaiTi", "Songti SC", serif; }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: 4.5mm 6mm; margin-top: 2.5mm; }
.grid.single { grid-template-columns: 1fr; max-width: 96mm; margin-left: auto; margin-right: auto; }
.pola { background: #fff; padding: 2.4mm 2.4mm 2mm; border-radius: 1.2mm; box-shadow: 0 2mm 5mm rgba(120, 50, 70, .13); }
.pola:nth-child(odd) { transform: rotate(-.7deg); }
.pola:nth-child(even) { transform: rotate(.7deg); }
.pola img { display: block; width: 100%; height: 40mm; object-fit: cover; border-radius: .6mm; }
.grid.single .pola img { height: 50mm; }
.pola .cap { text-align: center; font-size: 8.8pt; color: #7A4A58; padding-top: 1.6mm; font-family: "Kaiti SC", "STKaiti", "KaiTi", "Songti SC", serif; }
.section-t { display: flex; align-items: center; gap: 2.5mm; font-size: 11pt; color: #B8254C; letter-spacing: .14em; margin: 3mm 0 2mm; font-weight: 700; }
.section-t::after { content: ""; flex: 1; height: .3mm; background: #F0D3CE; }
.mems { margin: 0; padding: 0; list-style: none; }
.mems li { display: flex; gap: 3mm; padding: 1.6mm 0; border-bottom: .3mm dashed #F0DDD8; font-size: 9.8pt; color: #4A2635; }
.mems li .d { color: #B08A95; font-size: 8.6pt; width: 24mm; flex: none; padding-top: .6mm; letter-spacing: .02em; }
.tags { margin-top: 3.5mm; }
.tag { display: inline-block; font-size: 8.6pt; color: #B8254C; background: #FFEFF1; border: .3mm solid #F5CDD4; border-radius: 9mm; padding: .8mm 3.2mm; margin: 0 1.5mm 1.5mm 0; letter-spacing: .06em; }
.note-card { background: #FFF3EE; border: .3mm solid #F5DDD5; border-radius: 3mm; padding: 4mm 5mm; margin-bottom: 3.5mm; position: relative; }
.note-card .who { font-size: 8.8pt; color: #B8254C; letter-spacing: .1em; margin-bottom: 1mm; }
.note-card .txt { font-size: 10.5pt; line-height: 1.95; color: #4A2635; }
.note-card .dt { font-size: 8.2pt; color: #B08A95; margin-top: 1.4mm; text-align: right; }
.moment-card { display: flex; gap: 4mm; padding: 3.2mm 0; border-bottom: .3mm dashed #EBCFC9; }
.moment-card .md { width: 23mm; flex: none; font-size: 8.8pt; color: #B8254C; padding-top: .8mm; }
.moment-card .mb { flex: 1; }
.moment-card .mt { font-size: 10.8pt; font-weight: 700; color: #3B1D2B; margin-bottom: .6mm; }
.moment-card .mx { font-size: 9.8pt; color: #5A3340; line-height: 1.85; white-space: pre-wrap; }
.moment-card .ms { font-size: 8pt; color: #B08A95; margin-top: 1mm; letter-spacing: .06em; }
.wish-line { display: flex; align-items: center; gap: 3mm; padding: 2.4mm 0; border-bottom: .3mm dashed #F0DDD8; font-size: 10.2pt; color: #4A2635; }
.wish-line svg { width: 4.2mm; height: 4.2mm; flex: none; }
.wish-line .wd { margin-left: auto; font-size: 8.6pt; color: #B08A95; }
.empty-note { color: #A8828D; font-size: 10pt; padding: 6mm 0; text-align: center; letter-spacing: .08em; }
"""


def _esc(t) -> str:
    return html.escape(str(t or ""))


def _heart_svg(filled: bool = True) -> str:
    fill = HEART_FILL if filled else "none"
    stroke = HEART_FILL if filled else HEART_EMPTY
    return (f'<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">'
            f'<path d="M12 21s-7.5-4.8-7.5-10.4A4.1 4.1 0 0 1 12 8a4.1 4.1 0 0 1 7.5 2.6C19.5 16.2 12 21 12 21z" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.3"/></svg>')


def _hearts(rating: int) -> str:
    try:
        n = max(1, min(5, int(rating or 0)))
    except (TypeError, ValueError):
        n = 5
    return "".join(_heart_svg(i < n) for i in range(5))


def _parse_date(s: str):
    try:
        return date.fromisoformat(str(s or "")[:10])
    except Exception:
        return None


def _fmt_cn(s: str) -> str:
    d = _parse_date(s)
    if not d:
        return _esc(s or "")
    return f"{d.year} 年 {d.month} 月 {d.day} 日"


def _fmt_md(s: str) -> str:
    d = _parse_date(s)
    if not d:
        return _esc(s or "")
    return f"{d.month} 月 {d.day} 日"


def _days_since(start, d) -> int:
    if not start or not d:
        return 0
    return (d - start).days + 1


class _Photos:
    """Lazy, cached data-URI encoder for photos."""

    def __init__(self, store):
        self.store = store
        self.cache: dict = {}

    def uri(self, photo: dict, max_side: int = 900) -> str:
        key = (photo.get("thumb") or "", photo.get("filename") or "", max_side)
        if key in self.cache:
            return self.cache[key]
        out = ""
        for folder, fn in (("thumbs", photo.get("thumb")), ("photos", photo.get("filename"))):
            if not fn:
                continue
            p = self.store.data_dir / folder / fn
            if not p.is_file():
                continue
            try:
                with Image.open(p) as im:
                    im = ImageOps.exif_transpose(im)
                    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                        rgba = im.convert("RGBA")
                        bg = Image.new("RGB", rgba.size, (255, 253, 251))
                        bg.paste(rgba, mask=rgba.split()[-1])
                        im = bg
                    else:
                        im = im.convert("RGB")
                    im.thumbnail((max_side, max_side), Image.LANCZOS)
                    buf = io.BytesIO()
                    im.save(buf, "JPEG", quality=80, optimize=True)
                    out = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                break
            except Exception:
                continue
        self.cache[key] = out
        return out


def _pfoot(left: str, right: str) -> str:
    return f'<div class="pfoot"><span>{_esc(left)}</span><span>{_esc(right)}</span></div>'


def _city_section(city: dict, idx: int, start, enc: _Photos, layout: str = "classic") -> str:
    d = _parse_date(city.get("date"))
    days = _days_since(start, d)
    photos = [p for p in (city.get("photos") or []) if enc.uri(p)]
    cover = photos[0] if photos else None
    rest = photos[1:] if len(photos) > 1 else []
    meta_bits = [b for b in [city.get("province") or "", _fmt_cn(city.get("date") or "")] if b]
    if days > 0:
        meta_bits.append(f"在一起第 {days} 天")
    head = "".join([f'<div class="city-head">',
                    f'<div style="display:flex;align-items:flex-end"><div class="idx">{idx:02d}</div>'
                    f'<div><div class="nm serif">{_esc(city.get("name"))}</div>'
                    f'<div class="meta">{_esc(" · ".join(meta_bits))}</div></div></div>',
                    f'<div class="hearts">{_hearts(city.get("rating"))}</div></div>'])
    story = (city.get("story") or "").strip()
    if story:
        story_html = f'<div class="story">{_esc(story)}</div>'
    else:
        story_html = '<div class="story empty">这座城市还没有写下故事，但照片替你们记住了那天的风。</div>'
    photo_parts = []
    if cover:
        cap = (cover.get("caption") or "").strip() or (city.get("name") or "")
        photo_parts.append(f'<div class="hero"><img src="{enc.uri(cover, 1000)}" alt=""><div class="cap">{_esc(cap)}</div></div>')
    if rest:
        cells = []
        for p in rest[:4]:
            cap = (p.get("caption") or "").strip() or " "
            cells.append(f'<div class="pola"><img src="{enc.uri(p, 760)}" alt=""><div class="cap">{_esc(cap)}</div></div>')
        cls = "grid single" if len(cells) == 1 else "grid"
        photo_parts.append(f'<div class="{cls}">{"".join(cells)}</div>')
    mems = [m for m in (city.get("memories") or []) if (m.get("text") or "").strip()]
    mems_html = ""
    if mems:
        mem_limit = 4 if layout in ("magazine", "columns") else 6
        rows = [f'<li><span class="d">{_fmt_md(m.get("date") or city.get("date") or "")}</span><span>{_esc(m.get("text"))}</span></li>'
                for m in mems[:mem_limit]]
        mems_html = '<div class="section-t">那天的小事</div><ul class="mems">' + "".join(rows) + '</ul>'
    tags = [t for t in (city.get("tags") or []) if str(t).strip()]
    tags_html = ('<div class="tags">' + "".join(f'<span class="tag">{_esc(t)}</span>' for t in tags) + '</div>') if tags else ""
    if layout == "magazine":
        left = "".join(photo_parts) or '<div class="mag-empty">这一页还没有照片，<br>文字替你们记住了那天的风。</div>'
        return (head + f'<div class="mag-body"><div class="mag-left">{left}</div>'
                f'<div class="mag-right">{story_html}{mems_html}{tags_html}</div></div>')
    if layout == "columns":
        left = "".join(photo_parts) or '<div class="col-empty">这一页还没有照片，<br>文字替你们记住了那天的风。</div>'
        return (head + f'<div class="col-body"><div class="col-photos">{left}</div>'
                f'<div class="col-text">{story_html}{mems_html}{tags_html}</div></div>')
    return head + story_html + "".join(photo_parts) + mems_html + tags_html


def _year_data(st: dict, year: int) -> dict:
    ys = str(year)
    cities = sorted([c for c in st["cities"] if (c.get("date") or "").startswith(ys)],
                    key=lambda c: (c.get("date") or "", c.get("id") or 0))
    moments = [m for m in st["moments"] if (m.get("date") or "").startswith(ys)]
    moments.sort(key=lambda m: (m.get("date") or "", -(m.get("id") or 0)))
    notes = [n for n in st["notes"] if (n.get("date") or "").startswith(ys)]
    notes.sort(key=lambda n: (n.get("date") or "", n.get("id") or 0))
    wishes = [w for w in st["wishes"] if w.get("done") and (w.get("done_date") or "").startswith(ys)]
    wishes.sort(key=lambda w: (w.get("done_date") or "", w.get("id") or 0))
    km = 0.0
    for i in range(1, len(cities)):
        a, b = cities[i - 1], cities[i]
        if a.get("lng") is not None and b.get("lng") is not None:
            km += haversine_km((a["lng"], a["lat"]), (b["lng"], b["lat"]))
    photos = sum(len(c.get("photos") or []) for c in cities)
    return {"year": year, "cities": cities, "moments": moments, "notes": notes, "wishes": wishes,
            "km": round(km), "photos": photos}


def _qa_by_year(store) -> dict:
    """Daily Q&A answers grouped by year (oldest first), v1.7."""
    try:
        from questions import daily_question
        items = store.daily_history(limit=1000)
    except Exception:
        return {}
    out: dict = {}
    for it in sorted(items, key=lambda x: (x.get("date") or "", x.get("qid") or 0)):
        ds = str(it.get("date") or "")
        if len(ds) < 4 or not ds[:4].isdigit():
            continue
        y = int(ds[:4])
        ans = [a for a in (it.get("answers") or []) if (a.get("text") or "").strip()]
        if not ans:
            continue
        out.setdefault(y, []).append({
            "date": ds, "q": daily_question(int(it.get("qid") or 0)),
            "answers": ans, "both": bool(it.get("both")),
        })
    return out


def _qa_section(y: int, items: list, foot_names: str, recipient: str, sender: str, limit: int = 10) -> str:
    shown = items[:limit]
    out = [f'<section class="page qa-page" id="qa-{y}">',
           f'<div class="phead"><div class="t serif">我们的问答<small>Q &amp; A</small></div>'
           f'<div class="n">{y} 年</div></div>',
           f'<div class="lead">每一天的一个小问题，你们都认真写过答案。这里收着 <b>{y}</b> 年的 '
           f'<b>{len(items)}</b> 个问答，翻回来看看当时的你们在想什么。</div>']
    for it in shown:
        by = {str(a.get("author") or ""): (a.get("text") or "") for a in it["answers"]}
        cells = []
        for who in (recipient, sender):
            txt = by.get(who)
            if txt:
                cells.append(f'<div class="qa-a"><div class="who">{_esc(who)}</div>'
                             f'<div class="txt">{_esc(txt)}</div></div>')
            else:
                cells.append(f'<div class="qa-a missing"><div class="who">{_esc(who)}</div>'
                             f'<div class="txt">这一天没有回答</div></div>')
        others = [a for a in it["answers"] if str(a.get("author") or "") not in (recipient, sender)]
        for a in others:
            cells.append(f'<div class="qa-a"><div class="who">{_esc(a.get("author") or "匿名")}</div>'
                         f'<div class="txt">{_esc(a.get("text") or "")}</div></div>')
        out.append(f'<div class="qa-item"><div class="qa-head"><span class="qa-date">{_esc(_fmt_md(it["date"]))}</span>'
                   f'<span class="qa-q">{_esc(it["q"])}</span></div>'
                   f'<div class="qa-ans">{"".join(cells)}</div></div>')
    if len(items) > limit:
        out.append(f'<div class="qa-more">还有 {len(items) - limit} 个问答，收录在软件的「每日一问 · 往期」里</div>')
    out.append(f'{_pfoot(foot_names, f"{y} · 我们的问答")}</section>')
    return "".join(out)


def build_book(store, year=None, theme="rose", include_qa=True, layout="classic",
               cover_title="", dedication="") -> str:
    st = store.get_state()
    s = st.get("settings") or {}
    today = date.today()
    start = _parse_date(s.get("startDate") or "")
    days_total = _days_since(start, today)
    recipient = s.get("recipient") or "她"
    sender = s.get("sender") or "他"
    enc = _Photos(store)
    theme_key = theme if theme in BOOK_THEMES else "rose"
    layout_key = layout if layout in BOOK_LAYOUTS else "classic"
    title_text = _norm_cover_title(cover_title)
    ded_text = _norm_dedication(dedication)
    qa_by_year = _qa_by_year(store) if include_qa else {}

    year_i = None
    if year not in (None, "", "all", 0, "0"):
        try:
            year_i = int(year)
        except (TypeError, ValueError):
            year_i = None

    # all years that have any content
    yset = set()
    for c in st["cities"]:
        if (c.get("date") or "")[:4].isdigit():
            yset.add(int(c["date"][:4]))
    for m in st["moments"]:
        if (m.get("date") or "")[:4].isdigit():
            yset.add(int(m["date"][:4]))
    for n in st["notes"]:
        if (n.get("date") or "")[:4].isdigit():
            yset.add(int(n["date"][:4]))
    for w in st["wishes"]:
        if w.get("done") and (w.get("done_date") or "")[:4].isdigit():
            yset.add(int(w["done_date"][:4]))
    for y in qa_by_year:
        yset.add(int(y))
    all_years = sorted(yset)
    years = [year_i] if year_i else (all_years or [today.year])

    stats = st.get("stats") or {}
    if year_i:
        # scoped overview numbers
        yd = [_year_data(st, year_i)]
        ov = {
            "cities": sum(len(y["cities"]) for y in yd), "photos": sum(y["photos"] for y in yd),
            "km": sum(y["km"] for y in yd), "moments": sum(len(y["moments"]) for y in yd),
            "wishes": sum(len(y["wishes"]) for y in yd), "notes": sum(len(y["notes"]) for y in yd),
            "countries": len({(c.get("province") or "").split(" · ")[0] for y in yd for c in y["cities"] if c.get("province")}),
        }
        scope_label = f"{year_i} 年"
        range_label = f"{year_i} 年"
    else:
        yd = [_year_data(st, y) for y in years]
        ov = {
            "cities": stats.get("cities", 0), "photos": stats.get("photos", 0), "km": stats.get("km", 0),
            "moments": stats.get("moments", 0),
            "wishes": stats.get("wishesDone", 0), "notes": len(st["notes"]),
            "countries": stats.get("countries", 0),
        }
        scope_label = "全部年份"
        range_label = (f"{years[0]} — {years[-1]}" if len(years) > 1 else f"{years[0]}")

    title = f"{recipient} & {sender} 的恋爱回忆书"
    out = []
    out.append('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">')
    out.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    out.append(f'<meta name="generator" content="恋爱日志 v{VERSION} 回忆书">')
    out.append(f'<title>{_esc(title_text)} · {_esc(recipient)} &amp; {_esc(sender)}</title>')
    out.append(f'<style>{_CSS}{_EXTRA_CSS}{_THEME_CSS.get(theme_key, "")}{_LAYOUT_CSS.get(layout_key, "")}</style>'
               f'</head><body class="book-theme-{theme_key} layout-{layout_key}">')

    # ── cover ──
    out.append('<section class="page cover"><div class="blob b1"></div><div class="blob b2"></div><div class="blob b3"></div><div class="frame"></div>')
    out.append('<div class="inner">')
    out.append(f'<div class="heart-big">{_heart_svg(True)}</div>')
    out.append('<div class="kicker">OUR LITTLE UNIVERSE</div>')
    out.append(f'<h1 class="names serif">{_esc(recipient)}<span class="amp">&amp;</span>{_esc(sender)}</h1>')
    out.append(f'<div class="title serif">{_esc(title_text)}</div>')
    if ded_text:
        out.append(f'<div class="dedication serif">“{_esc(ded_text)}”</div>')
    out.append(f'<div class="sub">{_esc(range_label)} · {_esc(scope_label)}</div>')
    out.append('<div class="rule"></div>')
    if days_total > 0:
        out.append(f'<div class="days">在一起第 <b>{days_total}</b> 天</div>')
    out.append('</div>')
    out.append(f'<div class="foot">写于 {today.year} 年 {today.month} 月 {today.day} 日 · 恋爱日志</div></section>')

    # ── overview ──
    out.append('<section class="page"><div class="phead"><div class="t serif">写在前面<small>PREFACE</small></div><div class="n">恋爱日志</div></div>')
    lead = (f'这本书里收着 <b>{_esc(recipient)}</b> 和 <b>{_esc(sender)}</b> 一起走过的路：'
            f'点亮过的城市、拍下的照片、写在小事里的日常，还有那些说给对方听的话。'
            f'时间一直在往前走，还好我们把它们都留了下来。')
    if year_i:
        lead += f'这一册只收录 <b>{year_i} 年</b> 的故事。'
    out.append(f'<p class="lead">{lead}</p>')
    stat_cells = [
        (f'{days_total}' if days_total > 0 else "—", "在一起的天数"),
        (ov["cities"], "座城市"), (ov["photos"], "张照片"),
        (f'{ov["km"]:,}' if isinstance(ov["km"], int) else ov["km"], "公里红线"),
        (ov["countries"], "个国家 / 地区"), (ov["moments"], "条回忆碎片"),
        (ov["wishes"], "个心愿达成"), (ov["notes"], "句情话"),
    ]
    out.append('<div class="stat-grid">' + "".join(
        f'<div class="stat"><b>{_esc(v)}</b><span>{_esc(k)}</span></div>' for v, k in stat_cells) + '</div>')
    if not year_i:
        out.append('<div class="toc"><h3 class="serif">目录</h3>')
        for y in years:
            d = _year_data(st, y)
            bits = []
            if d["cities"]:
                bits.append(f'{len(d["cities"])} 座城市')
            if d["photos"]:
                bits.append(f'{d["photos"]} 张照片')
            if d["moments"]:
                bits.append(f'{len(d["moments"])} 条小事')
            if d["notes"]:
                bits.append(f'{len(d["notes"])} 句情话')
            if qa_by_year.get(y):
                bits.append(f'{len(qa_by_year[y])} 个问答')
            out.append(f'<a class="toc-item" href="#y{y}"><span class="y serif">{y}</span>'
                       f'<span class="d">{_esc(" · ".join(bits) or "这一年还没有留下记录")}</span>'
                       f'<span class="p">{y} 年</span></a>')
        out.append('</div>')
        # clickable city index (v1.7)
        toc_cities = []
        gi = 0
        for y in years:
            for c in _year_data(st, y)["cities"]:
                gi += 1
                toc_cities.append(f'<a class="tc" href="#city-{gi}">{gi:02d} · {_esc(c.get("name"))}</a>')
        if toc_cities:
            out.append('<div class="toc-cities"><h4>城市索引（点一下直接翻到那一页）</h4>' + "".join(toc_cities) + '</div>')
    out.append(f'{_pfoot(f"{recipient} & {sender}", "写在前面")}</section>')
    foot_names = f"{recipient} & {sender}"

    # ── chapters ──
    global_idx = 0
    for y in years:
        d = _year_data(st, y)
        desc = (f'这一年，我们一起走过 <b>{len(d["cities"])}</b> 座城市，留下 <b>{d["photos"]}</b> 张照片'
                f'{"，红线在地图上又长了 " + format(d["km"], ",") + " 公里" if d["km"] else ""}。')
        out.append(f'<section class="page chapter" id="y{y}">')
        out.append(f'<div class="yr serif">{y}</div><div class="yr-sub">那 一 年 的 我 们</div>')
        out.append('<div class="ch-line"></div>')
        out.append(f'<div class="ch-desc">{desc}</div>')
        out.append('<div class="ch-stats">')
        for val, lab in ((len(d["cities"]), "座城市"), (d["photos"], "张照片"), (len(d["moments"]), "条回忆"),
                         (len(d["wishes"]), "个心愿"), (len(d["notes"]), "句情话")):
            out.append(f'<div class="ch-stat"><b>{val}</b><span>{lab}</span></div>')
        out.append('</div>')
        out.append(f'{_pfoot(foot_names, f"{y} 年")}</section>')

        for c in d["cities"]:
            global_idx += 1
            out.append(f'<section class="page" id="city-{global_idx}">')
            out.append(f'<div class="phead"><div class="t serif">城市回忆<small>MEMORY</small></div>'
                       f'<div class="n">{_esc(_fmt_cn(c.get("date") or ""))}</div></div>')
            out.append(_city_section(c, global_idx, start, enc, layout_key))
            city_foot = f"{y} · {c.get('name')}"
            out.append(f'{_pfoot(foot_names, city_foot)}</section>')

        # moments + notes + wishes page(s)
        if d["moments"] or d["notes"] or d["wishes"]:
            out.append('<section class="page">')
            out.append(f'<div class="phead"><div class="t serif">{y} 年的小事<small>LITTLE THINGS</small></div>'
                       f'<div class="n">{_esc(scope_label)}</div></div>')
            if d["moments"]:
                out.append('<div class="section-t">记下来的回忆</div>')
                for m in d["moments"][:12]:
                    src = SOURCE_LABELS.get(m.get("source") or "manual", "回忆")
                    extra = " · ".join(x for x in [m.get("city_name") or "", src] if x)
                    out.append(f'<div class="moment-card"><div class="md">{_esc(_fmt_md(m.get("date") or ""))}</div>'
                               f'<div class="mb"><div class="mt">{_esc(m.get("title") or "回忆碎片")}</div>'
                               f'<div class="mx">{_esc(m.get("text") or "")}</div>'
                               f'<div class="ms">{_esc(extra)}</div></div></div>')
            if d["wishes"]:
                out.append('<div class="section-t">实现的心愿</div>')
                for w in d["wishes"][:8]:
                    kind = "想去的城市" if w.get("kind") == "city" else "想做的事"
                    out.append(f'<div class="wish-line">{_heart_svg(True)}<span>{_esc(w.get("title"))}'
                               f'<span style="color:#B08A95;font-size:8.6pt"> · {kind}</span></span>'
                               f'<span class="wd">{_esc(_fmt_md(w.get("done_date") or ""))}</span></div>')
            if d["notes"]:
                out.append('<div class="section-t">写给你的话</div>')
                for n in d["notes"][:6]:
                    who = n.get("author") or ""
                    out.append(f'<div class="note-card"><div class="who">—— {_esc(who)}</div>'
                               f'<div class="txt">{_esc(n.get("text"))}</div>'
                               f'<div class="dt">{_esc(_fmt_cn(n.get("date") or ""))}</div></div>')
            out.append(f'{_pfoot(foot_names, f"{y} 年")}</section>')

        # v1.7 Q&A chapter for this year (landscape pages hold fewer items)
        if include_qa and qa_by_year.get(y):
            out.append(_qa_section(y, qa_by_year[y], foot_names, recipient, sender,
                                   limit=7 if layout_key == "magazine" else 10))

    # ── ending ──
    out.append('<section class="page ending"><div class="blob b2" style="position:absolute;border-radius:50%;width:150mm;height:150mm;left:-60mm;bottom:-70mm;background:radial-gradient(circle at 60% 40%, rgba(255,150,180,.5), rgba(255,150,180,0) 70%)"></div>')
    out.append('<div class="inner">')
    out.append(f'<div class="heart-big">{_heart_svg(True)}</div>')
    out.append('<div class="big serif">未完待续</div>')
    out.append('<div class="line">故事还在继续，<br>下一座城市、下一张照片、下一句晚安，<br>都想和你一起写下去。</div>')
    out.append(f'<div class="names-small serif">{_esc(recipient)} &amp; {_esc(sender)}</div>')
    out.append('</div>')
    out.append(f'<div class="foot">恋爱日志 v{VERSION} · 回忆书 · 生成于 {today.isoformat()}</div></section>')

    out.append('</body></html>')
    return "".join(out)


def _book_dir(store) -> Path:
    d = store.data_dir / "books"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _year_label(year) -> tuple:
    if year in (None, "", "all", 0, "0"):
        return None, "全部"
    try:
        y = int(year)
    except (TypeError, ValueError):
        return None, "全部"
    return y, f"{y}年"


def _norm_theme(theme) -> str:
    return theme if theme in BOOK_THEMES else "rose"


def _norm_layout(layout) -> str:
    return layout if layout in BOOK_LAYOUTS else "classic"


def _norm_cover_title(cover_title) -> str:
    t = " ".join(str(cover_title or "").split())[:40]
    return t or "我们的恋爱回忆书"


def _norm_dedication(dedication) -> str:
    return str(dedication or "").strip()[:120]


def export_book(store, year=None, theme="rose", include_qa=True, layout="classic",
                cover_title="", dedication="") -> dict:
    year_i, label = _year_label(year)
    theme_key = _norm_theme(theme)
    layout_key = _norm_layout(layout)
    title_text = _norm_cover_title(cover_title)
    ded_text = _norm_dedication(dedication)
    html_text = build_book(store, year_i, theme=theme_key, include_qa=bool(include_qa), layout=layout_key,
                           cover_title=title_text, dedication=ded_text)
    out_dir = _book_dir(store)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"恋爱日志回忆书_{label}_{stamp}.html"
    path = out_dir / filename
    path.write_text(html_text, encoding="utf-8")
    return {"filename": filename, "path": str(path), "size": path.stat().st_size,
            "year": year_i, "pages": html_text.count('class="page'), "format": "html",
            "theme": theme_key, "themeName": BOOK_THEMES[theme_key],
            "layout": layout_key, "layoutName": BOOK_LAYOUTS[layout_key],
            "coverTitle": title_text, "dedication": ded_text,
            "qa": html_text.count('class="qa-item"')}


def _find_browser_exe() -> str:
    try:
        import launcher
        for kind, exe in launcher.find_browsers():
            if kind in ("edge", "chrome") and Path(exe).is_file():
                return exe
    except Exception:
        pass
    return ""


def export_book_pdf(store, year=None, theme="rose", include_qa=True, layout="classic",
                    cover_title="", dedication="") -> dict:
    info = export_book(store, year, theme=theme, include_qa=include_qa, layout=layout,
                       cover_title=cover_title, dedication=dedication)
    html_path = Path(info["path"])
    pdf_path = html_path.with_suffix(".pdf")
    exe = _find_browser_exe()
    if not exe:
        raise ValueError("导出 PDF 需要电脑上安装 Microsoft Edge 或 Google Chrome；也可以先导出 HTML，再用浏览器打印成 PDF")
    profile = tempfile.mkdtemp(prefix="olu_pdf_")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        cmd = [exe, "--headless=new", "--disable-gpu", "--disable-extensions", "--no-first-run",
               "--no-pdf-header-footer", f"--user-data-dir={profile}",
               f"--print-to-pdf={pdf_path}", html_path.as_uri()]
        try:
            subprocess.run(cmd, capture_output=True, timeout=180, creationflags=flags)
        except subprocess.TimeoutExpired:
            raise ValueError("生成 PDF 超时了，可以先导出 HTML 再用浏览器打印")
        if not pdf_path.is_file() or pdf_path.stat().st_size < 1000:
            raise ValueError("生成 PDF 失败：浏览器没有输出文件（可以先导出 HTML 再手动打印）")
        head = pdf_path.read_bytes()[:5]
        if head != b"%PDF-":
            raise ValueError("生成 PDF 失败：输出文件格式异常")
        return {**info, "htmlFilename": info["filename"], "filename": pdf_path.name, "path": str(pdf_path),
                "size": pdf_path.stat().st_size, "format": "pdf"}
    finally:
        shutil.rmtree(profile, ignore_errors=True)
