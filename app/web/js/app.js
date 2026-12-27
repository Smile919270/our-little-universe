import { api } from './api.js';
import { ChinaMap, getCitiesData } from './map.js';
import * as outbox from './outbox.js';
import {
  QUOTES, SIGNS, HOT_CITIES, TAG_SUGGESTIONS, esc, pad2, todayStr, parseDate,
  daysBetween, formatCN, formatMD, dayOfYear, nextOccurrence,
  dailyQuestion, nextMilestone, currentMilestone, questionTheme, WEEKDAYS,
} from './data.js';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const HEART = 'M12 21s-7.5-4.8-7.5-10.4A4.1 4.1 0 0 1 12 8a4.1 4.1 0 0 1 7.5 2.6C19.5 16.2 12 21 12 21z';

let state = null;
let citiesData = [];
let map = null;
let modal = null;
let lightbox = null;
let lockBuf = '';
let confirmResolver = null;

const ui = {
  view: 'today',
  selectedCityId: null,
  year: 'all',
  albumCity: 'all',
  quoteShift: 0,
  randomShift: 0,
  dailyAuthor: null,
  dailySaving: false,
  wrapped: null,
  wrappedYear: null,
  calMonth: null,
  searchSeq: 0,
  searchItems: [],
  searchActive: -1,
  syncSeen: '',
  showRoute: true,
  showWishes: true,
  showFootprint: false,
  petMsg: '',
  focusCity: false,
  bookTheme: 'rose',
  bookQa: true,
  bookLayout: 'classic',
  bookTitle: '',
  bookDedication: '',
  outboxCount: 0,
  outboxBusy: false,
  boxMe: null,
  boxOpen: '',
  noteFilter: 'all',
};

const NAV = [
  ['today', '今天', 'i-sparkle'],
  ['map', '地图', 'i-pin'],
  ['timeline', '时光轴', 'i-clock'],
  ['album', '相册', 'i-image'],
  ['anniv', '纪念日', 'i-calendar'],
  ['plan', '计划', 'i-flag'],
  ['wishes', '愿望单', 'i-star'],
  ['notes', '情话', 'i-mail'],
  ['duet', '互动', 'i-gift'],
  ['home', '小窝', 'i-home'],
  ['achievements', '成就', 'i-medal'],
];

/* ───────────── helpers ───────────── */
function icon(name, cls = '') {
  return `<svg class="icon ${cls}" aria-hidden="true"><use href="#${name}"/></svg>`;
}
function heartSvg(cls = '') {
  return `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${HEART}"/></svg>`;
}
function initial(name) { return Array.from((name || '?').trim())[0] || '?'; }
function togetherDays() { return Math.max(0, daysBetween(state.settings.startDate, todayStr()) + 1); }
function cityDayNo(d) { return Math.max(1, daysBetween(state.settings.startDate, d) + 1); }
function avatarClass(author) { return author === state.settings.sender ? 'b' : 'a'; }
function otherPerson(author) {
  const s = state.settings;
  return author === s.sender ? s.recipient : s.sender;
}
function boxMe() {
  const s = state.settings;
  if ([s.recipient, s.sender].includes(ui.boxMe)) return ui.boxMe;
  return s.devicePerson === 'sender' ? s.sender : s.recipient;
}
function currentQuote() { return QUOTES[(dayOfYear() + ui.quoteShift) % QUOTES.length]; }
function currentSign() { return SIGNS[dayOfYear() % SIGNS.length]; }
function nextAnniversary() {
  let best = null;
  for (const a of state.anniversaries) {
    const occ = nextOccurrence(a);
    if (!occ) continue;
    const yearly = a.yearly === 1 || a.yearly === true;
    if (!yearly && occ.days < 0) continue; // one-off events in the past are not "next"
    if (!best || (occ.days >= 0 && (best.occ.days < 0 || occ.days < best.occ.days))) best = { item: a, occ };
  }
  return best;
}
function allPhotos() {
  const out = [];
  const cities = [...state.cities].sort((a, b) => (b.date || '').localeCompare(a.date || '') || b.id - a.id);
  for (const c of cities) {
    for (const p of [...(c.photos || [])].sort((x, y) => (x.sort || 0) - (y.sort || 0))) out.push({ photo: p, city: c });
  }
  return out;
}
function findCity(id) { return state.cities.find((c) => c.id === Number(id)); }
function addDaysISO(n) {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}
function fmtTodayLong() {
  const d = parseDate(todayStr()) || new Date();
  const wk = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'][d.getDay()];
  return `${d.getFullYear()} 年 ${d.getMonth() + 1} 月 ${d.getDate()} 日 · ${wk}`;
}
function sourceLabel(src) {
  return ({ wish: '心愿达成', daily: '每日一问', plan: '计划达成', manual: '回忆碎片' })[src] || '回忆碎片';
}
function sourceIcon(src) {
  return ({ wish: 'i-star', daily: 'i-sparkle', plan: 'i-flag' })[src] || 'i-book';
}
function memoryPool() {
  const out = [];
  for (const c of state.cities) {
    const cover = (c.photos || [])[0];
    const memo = (c.memories || []).find((m) => (m.text || '').trim());
    out.push({
      kind: 'city', id: c.id, date: c.date || '', title: c.name,
      text: c.story || (memo && memo.text) || '一起去过的地方',
      thumb: cover ? cover.thumb : '', cityId: c.id,
    });
  }
  for (const m of (state.moments || [])) {
    out.push({
      kind: 'moment', id: m.id, date: m.date || '', title: m.title || '回忆碎片',
      text: m.text || '', thumb: m.photo_thumb || '', cityId: m.city_id || null,
      source: m.source || 'manual',
    });
  }
  return out.filter((x) => x.date);
}
function onThisDayItems() {
  const t = todayStr();
  const md = t.slice(5), y = t.slice(0, 4);
  return memoryPool().filter((x) => x.date.slice(5) === md && x.date.slice(0, 4) !== y)
    .sort((a, b) => b.date.localeCompare(a.date));
}
function recentMemory() {
  return memoryPool().sort((a, b) => (b.date || '').localeCompare(a.date || ''))[0] || null;
}
function randomMemory() {
  const pool = memoryPool();
  if (!pool.length) return null;
  return pool[(dayOfYear() + ui.randomShift) % pool.length];
}
function openMemory(el) {
  if (el.dataset.kind === 'moment') openMomentModal(Number(el.dataset.id));
  else selectCity(Number(el.dataset.id), true);
}
function dailyInfo() {
  const d = state.daily || { date: todayStr(), qid: 0, answers: [] };
  const recipient = state.settings.recipient, sender = state.settings.sender;
  const by = {};
  for (const a of (d.answers || [])) by[a.author] = a;
  const dp = state.settings.devicePerson;
  const deviceWho = dp === 'sender' ? sender : (dp === 'recipient' ? recipient : null);
  const me = [recipient, sender].includes(ui.dailyAuthor) ? ui.dailyAuthor : (deviceWho || recipient);
  const other = me === recipient ? sender : recipient;
  const saved = (state.moments || []).some((m) => m.source === 'daily' && m.date === d.date && Number(m.ref_id) === Number(d.qid));
  const q = dailyQuestion(d.qid);
  return {
    q, theme: questionTheme(q), qid: d.qid, date: d.date, by, me, other, recipient, sender, saved,
    both: !!by[recipient] && !!by[sender],
    pending: Object.values(by).some((a) => a && a.pending),
    streak: d.streak || 0, totalDays: d.totalDays || 0, week: d.week || [],
  };
}
function reminderItems() {
  const out = [];
  const days = togetherDays();
  for (const a of state.anniversaries) {
    const occ = nextOccurrence(a);
    if (occ && occ.days >= 0 && occ.days <= 3) {
      out.push({ icon: 'i-calendar', title: a.title, sub: occ.days === 0 ? '就是今天，别忘了说声节日快乐' : `还有 ${occ.days} 天 · ${formatCN(occ.date)}` });
    }
  }
  const cm = currentMilestone(days);
  if (cm && cm.need === days) out.push({ icon: 'i-heart', title: cm.label, sub: '就是今天，记得好好庆祝一下呀' });
  const nm = nextMilestone(days);
  if (nm && nm.left > 0 && nm.left <= 3) out.push({ icon: 'i-heart', title: nm.label, sub: `还有 ${nm.left} 天 · ${formatCN(addDaysISO(nm.left))}` });
  return out;
}

function toast(msg, type = '') {
  const root = $('#toast-root');
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.textContent = msg;
  root.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; }, 2400);
  setTimeout(() => el.remove(), 2750);
}

/* ───────────── clock ───────────── */
let daySyncBusy = false;
function syncDayIfNeeded() {
  if (!state || daySyncBusy) return;
  if (state.today === todayStr()) return;
  if (!$('#lock').classList.contains('hidden')) return;
  daySyncBusy = true;
  api.state().then((st) => {
    state = st;
    if (!$('#app').classList.contains('hidden')) {
      if (ui.view === 'map') updateMapDynamic(); else renderView();
    }
  }).catch(() => { /* ignore */ }).finally(() => { daySyncBusy = false; });
}
function tickClock() {
  if (!state) return;
  syncDayIfNeeded();
  const start = parseDate(state.settings.startDate);
  if (!start) return;
  const now = new Date();
  let sec = Math.floor((now - start) / 1000);
  if (sec < 0) sec = 0;
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const text = `${d.toLocaleString('en-US')} 天 ${pad2(h)} : ${pad2(m)} : ${pad2(s)}`;
  const short = `${pad2(h)} : ${pad2(m)} : ${pad2(s)}`;
  $$('[data-clock]').forEach((el) => { el.textContent = text; });
  $$('[data-clock-short]').forEach((el) => { el.textContent = short; });
  $$('[data-together-days]').forEach((el) => { el.textContent = (d + 1).toLocaleString('en-US'); });
}

/* ───────────── rail ───────────── */
function renderRail() {
  const s = state.settings;
  const nav = NAV.map(([v, label, ic]) => `
    <button class="nav ${ui.view === v ? 'active' : ''}" data-action="nav" data-view="${v}">
      ${icon(ic)}<span>${label}</span>
    </button>`).join('');
  $('#rail').innerHTML = `
    <div class="logo">${heartSvg('')}</div>
    ${nav}
    <div class="spacer"></div>
    <button class="nav ${ui.view === 'settings' ? 'active' : ''}" data-action="nav" data-view="settings">${icon('i-settings')}<span>设置</span></button>
    <div class="avatars"><div class="av a">${esc(initial(s.recipient))}</div><div class="av b">${esc(initial(s.sender))}</div></div>`;
}

/* ───────────── views ───────────── */
function renderView() {
  const root = $('#view');
  const mapView = ui.view === 'map';
  root.innerHTML = ({
    today: viewToday, map: viewMap, timeline: viewTimeline, album: viewAlbum, anniv: viewAnniv, plan: viewPlan,
    wrapped: viewWrapped, wishes: viewWishes, notes: viewNotes, duet: viewDuet, home: viewHome, achievements: viewAchievements, settings: viewSettings,
  }[ui.view] || viewToday)();
  if (mapView) initMapView();
  enhanceA11y(root);
  tickClock();
}

function heroHTML() {
  const s = state.settings;
  const st = state.stats;
  return `
  <div class="hero">
    <div class="couple">
      <div class="pair">
        <div class="av a">${esc(initial(s.recipient))}</div>
        <div class="av b">${esc(initial(s.sender))}</div>
        <div class="hrt">${heartSvg('')}</div>
      </div>
      <div>
        <h1 class="serif">恋爱<span class="rose">日志</span></h1>
        <div class="sub" id="hero-sub">${heroSubHTML()}</div>
      </div>
    </div>
    <div class="actions">
      <div class="search" id="map-search-box">
        ${icon('i-search')}
        <input class="input" id="map-search" placeholder="搜索城市或回忆" autocomplete="off">
        <div class="search-pop hidden" id="search-pop"></div>
      </div>
      <button class="btn btn-outline btn-sm" data-action="make-poster" title="生成可保存的足迹海报">${icon('i-image')}足迹海报</button>
      <button class="btn btn-primary" data-action="add-city">${icon('i-plus')}记录新回忆</button>
    </div>
  </div>`;
}
function heroSubHTML() {
  const s = state.settings, st = state.stats;
  return `${esc(s.recipient)} &amp; ${esc(s.sender)} · 在一起第 <b data-together-days>${togetherDays().toLocaleString('en-US')}</b> 天
    <span class="clock" data-clock-short></span> · 已点亮 ${st.cities} 座城 · ${st.km.toLocaleString('en-US')} 公里`;
}

/* ── today (home overview) ── */
function viewToday() {
  const s = state.settings;
  const days = togetherDays();
  const na = nextAnniversary();
  const cm = currentMilestone(days), nm = nextMilestone(days);
  const daily = dailyInfo();
  const otd = onThisDayItems();
  const recent = recentMemory();
  const np = nextPlan();
  const sign = currentSign();
  const msLabel = nm ? nm.label : (cm ? cm.label : '一直在一起');
  const msLeft = nm ? nm.left : 0;
  const msPct = nm ? Math.min(100, Math.round(days / nm.need * 100)) : 100;
  return `
  <div class="page-head today-head">
    <div>
      <h1>今天，也在<span class="rose">一起</span></h1>
      <div class="sub">${esc(fmtTodayLong())} · 在一起第 <b data-together-days>${days.toLocaleString('en-US')}</b> 天 <span class="clock" data-clock-short></span></div>
    </div>
    <div class="actions">
      <button class="btn btn-outline btn-sm" data-action="open-search" title="搜索全部回忆（Ctrl+K）">${icon('i-search')}搜索</button>
      <button class="btn btn-outline btn-sm" data-action="nav" data-view="map">${icon('i-pin')}打开地图</button>
      <button class="btn btn-primary" data-action="add-city">${icon('i-plus')}记录新回忆</button>
    </div>
  </div>
  <div class="scroll-area">
    <div class="today-hero">
      <div class="card today-days">
        <div class="k">我们在一起</div>
        <div class="big"><b data-together-days>${days.toLocaleString('en-US')}</b><span>天</span></div>
        <div class="clock" data-clock-short></div>
        <div class="since">从 ${esc(formatCN(s.startDate))} 开始 · ${esc(s.recipient)} &amp; ${esc(s.sender)}</div>
        <svg class="deco" viewBox="0 0 24 24"><path d="${HEART}"/></svg>
      </div>
      <div class="card today-next" data-action="nav" data-view="anniv">
        <div class="k">下一个纪念日</div>
        ${na ? `<div class="name serif">${esc(na.item.title)}</div>
          <div class="num">${na.occ.days === 0 ? '今天' : na.occ.days}<small>${na.occ.days === 0 ? '就是今天呀' : '天后'}</small></div>
          <div class="date">${esc(formatCN(na.occ.date))}${na.item.lunar ? ` · ${esc(na.item.lunarText || '农历')}` : (na.item.yearly ? ' · 每年一次' : '')}</div>`
        : `<div class="name serif">还没有纪念日</div><div class="date">点这里去添加一个吧</div>`}
      </div>
      <div class="card today-mile">
        <div class="k">下一个里程碑</div>
        <div class="name serif">${esc(msLabel)}</div>
        <div class="num">${nm ? msLeft : days}<small>${nm ? '天后' : '天啦'}</small></div>
        <div class="bar"><i style="width:${msPct}%"></i></div>
        <div class="cap">${cm ? `已经走过「${esc(cm.label)}」` : '一步一步，慢慢走'}${nm ? ` · ${esc(formatCN(addDaysISO(msLeft)))}` : ''}</div>
      </div>
    </div>
    <div class="today-grid">
      <div class="today-main">
        ${dailyCardHTML(daily)}
        ${memoryCardHTML(otd)}
      </div>
      <aside class="today-side">
        ${recentCardHTML(recent)}
        ${nextPlanCardHTML(np)}
        ${quoteHTML()}
        <div class="card today-sign">
          <div class="k">今日恋爱签</div>
          <div class="v">宜：${esc(sign.yi)} · 忌：${esc(sign.ji)}</div>
        </div>
        <div class="today-links">
          <button class="btn btn-soft btn-sm" data-action="nav" data-view="duet">${icon('i-gift')}互动</button>
          <button class="btn btn-soft btn-sm" data-action="nav" data-view="plan">${icon('i-flag')}计划</button>
          <button class="btn btn-outline btn-sm" data-action="nav" data-view="wishes">${icon('i-star')}心愿单</button>
          <button class="btn btn-outline btn-sm" data-action="nav" data-view="timeline">${icon('i-clock')}时光轴</button>
          <button class="btn btn-outline btn-sm" data-action="nav" data-view="album">${icon('i-image')}相册</button>
          <button class="btn btn-outline btn-sm" data-action="open-wrapped">${icon('i-sparkle')}年度回顾</button>
        </div>
      </aside>
    </div>
  </div>`;
}
function dailyCardHTML(d) {
  const { q, theme, by, me, other, recipient, sender, saved, both, streak, totalDays, week, pending } = d;
  const myAns = by[me], otherAns = by[other];
  const pendTag = '<span class="pending-tag">待上传</span>';
  const today = todayStr();
  const weekHTML = week.length ? `<div class="daily-week-row">
    <div class="daily-week">${week.map((w) => `<span class="dw ${w.both ? 'on' : ''} ${w.count && !w.both ? 'half' : ''} ${w.date === today ? 'today' : ''}" title="${esc(w.date)} · ${w.both ? '两个人都答了' : (w.count ? '答了一半' : '还没答')}">${WEEKDAYS[(parseDate(w.date) || new Date()).getDay()]}</span>`).join('')}</div>
    <span class="daily-week-cap">本周 ${week.filter((w) => w.both).length} / 7 天 · 累计 ${totalDays} 天</span>
  </div>` : '';
  let body = '';
  if (!myAns) {
    body = `
      <div class="daily-who">
        <span>我是</span>
        <button class="chip ${me === recipient ? 'active' : ''}" data-action="daily-author" data-author="${esc(recipient)}">${esc(recipient)}</button>
        <button class="chip ${me === sender ? 'active' : ''}" data-action="daily-author" data-author="${esc(sender)}">${esc(sender)}</button>
        ${!otherAns ? `<button class="chip daily-skip" data-action="daily-skip" title="换一道今天的问题">${icon('i-refresh')}换一题</button>` : ''}
      </div>
      <form class="daily-form" data-form="daily-form">
        <textarea class="textarea" name="text" maxlength="300" placeholder="认真写下你的答案，提交后就能看到 TA 的回答…"></textarea>
        <div class="daily-submit">
          <span class="hint">${otherAns ? 'TA 已经回答啦，提交你的答案就能揭晓' : '每天一个问题，看看你们有多懂彼此'}</span>
          <button class="btn btn-primary btn-sm" type="submit">${icon('i-check')}提交我的答案</button>
        </div>
      </form>`;
  } else if (!otherAns) {
    body = `
      <div class="daily-answers one">
        <div class="ans-bubble">
          <div class="av ${avatarClass(me)}">${esc(initial(me))}</div>
          <div class="ab-body"><b>${esc(me)}${myAns.pending ? ' ' + pendTag : ''}</b><p>${esc(myAns.text)}</p></div>
        </div>
        <div class="ans-locked">
          <div class="av ${avatarClass(other)}">${esc(initial(other))}</div>
          <div><b>${esc(other)} 还没回答</b><small>等 TA 写下答案后，就会在这里揭晓～</small></div>
        </div>
      </div>
      <div class="daily-foot">
        <button class="chip" data-action="daily-author" data-author="${esc(other)}">换 ${esc(other)} 来回答</button>
      </div>`;
  } else {
    body = `
      <div class="daily-answers">
        <div class="ans-bubble">
          <div class="av ${avatarClass(recipient)}">${esc(initial(recipient))}</div>
          <div class="ab-body"><b>${esc(recipient)}${by[recipient].pending ? ' ' + pendTag : ''}</b><p>${esc(by[recipient].text)}</p></div>
        </div>
        <div class="ans-bubble">
          <div class="av ${avatarClass(sender)}">${esc(initial(sender))}</div>
          <div class="ab-body"><b>${esc(sender)}${by[sender].pending ? ' ' + pendTag : ''}</b><p>${esc(by[sender].text)}</p></div>
        </div>
      </div>
      <div class="daily-foot">
        <span class="daily-done">${heartSvg('')}今天的答案都揭晓啦</span>
        ${saved ? `<span class="chip static active">${icon('i-check')}已存入回忆</span>` : (pending ? `<span class="pending-tag">答案待上传，联网后即可存入回忆</span>` : `<button class="btn btn-soft btn-sm" data-action="daily-save">${icon('i-book')}存为回忆</button>`)}
      </div>`;
  }
  return `
  <section class="card daily-card" id="daily-card">
    <div class="daily-head">
      <div class="daily-title">${icon('i-sparkle')}<span>每日一问</span><small>${esc(formatMD(d.date))} · ${esc(theme)}</small></div>
      <div class="daily-head-r">
        <button class="chip" type="button" data-action="open-daily-history" title="翻看往期问答">${icon('i-book')}往期</button>
        <span class="daily-badge">${streak > 0 ? `连续 ${streak} 天` : (both ? '已揭晓' : '今日问题')}</span>
      </div>
    </div>
    <div class="daily-q serif">“${esc(q)}”</div>
    ${weekHTML}
    ${body}
  </section>`;
}
function memoryCardHTML(otd) {
  const isOtd = otd.length > 0;
  const item = isOtd ? otd[0] : randomMemory();
  if (!item) {
    return `<section class="card memory-card" id="memory-card">
      <div class="daily-head"><div class="daily-title">${icon('i-clock')}<span>那年今日</span></div></div>
      <div class="mem-empty">还没有可以重温的回忆，去记录第一段吧～</div>
    </section>`;
  }
  const yearsAgo = isOtd ? (Number(todayStr().slice(0, 4)) - Number(item.date.slice(0, 4))) : 0;
  const thumb = item.thumb
    ? `<img class="mem-thumb" src="/media/thumbs/${item.thumb}" alt="">`
    : `<div class="mem-thumb ph">${icon(item.kind === 'moment' ? sourceIcon(item.source) : 'i-pin')}</div>`;
  return `
  <section class="card memory-card" id="memory-card">
    <div class="daily-head">
      <div class="daily-title">${icon('i-clock')}<span>${isOtd ? '那年今日' : '随机回忆'}</span><small>${isOtd ? `${yearsAgo} 年前的今天` : esc(formatCN(item.date))}</small></div>
      ${isOtd ? '' : `<button class="chip" data-action="memory-next">${icon('i-refresh')}换一条</button>`}
    </div>
    <div class="mem-row" data-action="open-memory" data-kind="${item.kind}" data-id="${item.id}">
      ${thumb}
      <div class="mem-body">
        <div class="mem-meta">${item.kind === 'city' ? '城市回忆' : sourceLabel(item.source)} · ${esc(formatCN(item.date))}${isOtd && otd.length > 1 ? ` · 还有 ${otd.length - 1} 条` : ''}</div>
        <h3 class="serif">${esc(item.title)}</h3>
        <p>${esc(item.text)}</p>
        <span class="mem-go">${item.kind === 'moment' ? '查看这条回忆' : '打开这段回忆'} ${icon('i-right')}</span>
      </div>
    </div>
  </section>`;
}
function recentCardHTML(item) {
  if (!item) return `<div class="card recent-card"><div class="k">最近一条回忆</div><div class="mem-empty">还没有回忆，去记录第一段吧～</div></div>`;
  const thumb = item.thumb
    ? `<img class="recent-thumb" src="/media/thumbs/${item.thumb}" alt="">`
    : `<div class="recent-thumb ph">${icon(item.kind === 'moment' ? sourceIcon(item.source) : 'i-pin')}</div>`;
  return `<div class="card recent-card" data-action="open-memory" data-kind="${item.kind}" data-id="${item.id}">
    ${thumb}
    <div class="recent-body">
      <div class="k">最近一条回忆 · ${esc(formatCN(item.date))}</div>
      <b class="serif">${esc(item.title)}</b>
      <p>${esc(item.text)}</p>
    </div>
  </div>`;
}

/* ── map view ── */
function viewMap() {
  const sel = findCity(ui.selectedCityId);
  return `${heroHTML()}
  <div class="map-layout">
    <section class="map-col">
      <div class="map-card">
        <div id="map-canvas" class="map-canvas"></div>
        <div class="map-tools">
          <button class="round-btn" data-action="map-zoom-in" title="放大（可放大到区县边界）">＋</button>
          <button class="round-btn" data-action="map-zoom-out" title="缩小">－</button>
          <button class="round-btn" data-action="map-reset" title="回到全球">${icon('i-refresh')}</button>
          <div class="map-levels" id="map-levels">
            <button type="button" data-action="map-level" data-level="globe" title="全球视野（拖动可 360° 旋转）">全球</button>
            <button type="button" data-action="map-level" data-level="province" title="省级视野（含国外州 / 省 / 一级行政区）">省级</button>
            <button type="button" data-action="map-level" data-level="prefecture" title="地级市 / 州 / 盟边界（国外为州 / 省）">地级</button>
            <button type="button" data-action="map-level" data-level="county" title="区县边界（如 桂林 → 阳朔、东京 → 涩谷）">区县</button>
          </div>
        </div>
        <div class="map-legend">
          <div class="chip static"><svg class="h-ic" viewBox="0 0 24 24"><path d="${HEART}"/></svg>已点亮城市</div>
          <div class="chip static hollow"><svg class="h-ic" viewBox="0 0 24 24"><path d="${HEART}"/></svg>想去的地方</div>
          <button class="chip toggle ${ui.showRoute ? '' : 'off'}" data-action="toggle-route">红线轨迹</button>
          <button class="chip toggle ${ui.showFootprint ? '' : 'off'}" data-action="toggle-footprint" title="看看我们的足迹统计">${icon('i-sparkle')}足迹统计</button>
        </div>
        ${ui.showFootprint ? footprintPanelHTML() : ''}
        <div class="map-stats" id="map-stats">${statsHTML()}</div>
        <div class="map-attr">底图：Natural Earth 全球国家边界 · 高德 DataV.GeoAtlas 省 / 地级 / 区县边界 · 国外行政区 GADM 4.1 · 审图号 GS(2024)0650号</div>
      </div>
      ${polaroidsHTML()}
    </section>
    <aside class="side-panel">
      ${sel ? cityCardHTML(sel) : emptyCityCardHTML()}
      ${quoteHTML()}
      ${minisHTML()}
    </aside>
  </div>`;
}
function statsHTML() {
  const st = state.stats;
  return `
    <div class="stat"><b>${st.cities}</b><span>座城市</span></div>
    <div class="stat"><b>${st.provinces}</b><span>个省/市/州</span></div>
    <div class="stat"><b>${st.km.toLocaleString('en-US')}</b><span>公里红线</span></div>
    <div class="stat"><b>${st.photos}</b><span>张照片</span></div>`;
}
function footprintPanelHTML() {
  const st = state.stats;
  const total = st.wishesTotal || 0;
  const done = st.wishesDone || 0;
  const pct = total ? Math.round(done / total * 100) : 0;
  return `<div class="footprint-panel" id="footprint-panel">
    <div class="fp-head"><b>${icon('i-sparkle')}我们的足迹</b><button type="button" data-action="toggle-footprint" title="收起">${icon('i-close')}</button></div>
    <div class="fp-grid">
      <div><b>${st.cities}</b><span>座城市</span></div>
      <div><b>${st.provinces}</b><span>省 / 州</span></div>
      <div><b>${st.countries || 0}</b><span>个国家</span></div>
      <div><b>${st.chinaCities || 0} / ${st.foreignCities || 0}</b><span>国内 / 国外</span></div>
      <div><b>${st.km.toLocaleString('en-US')}</b><span>公里红线</span></div>
      <div><b>${st.photos}</b><span>张照片</span></div>
      <div><b>${done} / ${total}</b><span>完成心愿</span></div>
      <div><b>${st.moments || 0}</b><span>条回忆碎片</span></div>
    </div>
    <div class="fp-progress">
      <div class="bar"><i style="width:${pct}%"></i></div>
      <div class="cap"><span>心愿完成度</span><b>${pct}%</b></div>
    </div>
    <div class="fp-foot">${st.foreignCities ? `已经走出国门，点亮了 ${st.foreignCities} 座国外城市` : '下一站，想和 TA 一起解锁哪座城？'}</div>
  </div>`;
}
function polaroidsHTML() {
  const list = allPhotos().slice(0, 3);
  if (!list.length) return `<div class="polaroids" id="polaroids"><div class="strip-label"><span class="s">Memories</span></div><div class="polaroid empty">还没有照片，去添加第一段回忆吧</div></div>`;
  return `<div class="polaroids" id="polaroids">
    <div class="strip-label"><span class="s">Memories</span></div>
    ${list.map(({ photo, city }) => `
      <div class="polaroid" data-action="open-photo" data-city="${city.id}" data-photo="${photo.id}">
        <div class="tape"></div>
        <img class="ph" src="/media/thumbs/${photo.thumb}" alt="">
        <div class="cap">${esc(city.name)} · ${esc(photo.caption || formatCN(city.date))}</div>
      </div>`).join('')}
  </div>`;
}
function cityCardHTML(city) {
  const s = state.settings;
  const photos = city.photos || [];
  const cover = photos[0];
  const stamp = `${esc(initial(s.recipient))} &amp; ${esc(initial(s.sender))}`;
  const hearts = [1, 2, 3, 4, 5].map((i) => `
    <button class="heart-btn" data-action="rate" data-id="${city.id}" data-rating="${i}" title="心动 ${i} 颗">
      <svg viewBox="0 0 24 24" class="${i <= city.rating ? 'on' : 'off'}"><path d="${HEART}"/></svg>
    </button>`).join('');
  const coverInner = cover
    ? `<img src="/media/photos/${cover.filename}" alt="">`
    : `<div style="position:absolute;inset:0;background:var(--rose-grad)"></div>`;
  const cells = photos.slice(0, 3).map((p) => `
    <button class="cell" data-action="open-photo" data-city="${city.id}" data-photo="${p.id}">
      <img src="/media/thumbs/${p.thumb}" alt=""><span class="lbl">${esc(p.caption || '照片')}</span>
    </button>`).join('');
  const addCell = `<button class="cell add" data-action="quick-add-photo" data-id="${city.id}">${icon('i-camera')}添加照片</button>`;
  const grid = photos.length === 0
    ? `${addCell}<div class="cell add" style="cursor:default;opacity:.55">${icon('i-heart-o')}第一张照片</div>`
    : cells + addCell;
  const memos = (city.memories || []).map((m) => `
    <div class="memo">${heartSvg('')}<span>${m.date ? `<b>${esc(formatMD(m.date))}</b>` : ''}${esc(m.text)}</span></div>`).join('');
  return `
  <div class="card citycard" id="city-panel">
    <div class="cover">
      ${coverInner}<div class="hill"></div>
      <div class="stamp">${stamp}</div>
      <div class="cap">${esc(city.name)} · ${esc(cover && cover.caption ? cover.caption : (city.province || '我们的回忆'))}</div>
    </div>
    <div class="ctitle"><h2 class="serif">${esc(city.name)}</h2><span class="date">${esc(formatCN(city.date))} · 第 ${cityDayNo(city.date).toLocaleString('en-US')} 天</span></div>
    <div class="csub">${esc(s.recipient)} &amp; ${esc(s.sender)} 一起在这里 · 心动指数 <span class="hearts">${hearts}</span></div>
    <div class="pgrid">${grid}</div>
    ${city.story ? `<p class="story">${esc(city.story)}</p>` : ''}
    ${(city.tags || []).length ? `<div class="tags">${city.tags.map((t, i) => `<span class="tag ${i >= 2 ? 'gold' : ''}">${esc(t)}</span>`).join('')}</div>` : ''}
    ${memos ? `<div class="memolist">${memos}</div>` : ''}
    <div class="cbtns">
      <button class="cbtn p" data-action="write-note" data-city="${city.id}">${icon('i-mail')}写封情话</button>
      <button class="cbtn o" data-action="edit-city" data-id="${city.id}">${icon('i-edit')}编辑回忆</button>
    </div>
  </div>`;
}
function emptyCityCardHTML() {
  return `
  <div class="card empty-card" id="city-panel">
    <div class="big-heart">${heartSvg('')}</div>
    <h3 class="serif">点一颗爱心，打开我们的回忆</h3>
    <p>地图上每一颗爱心，都是一起去过的地方。点开它，看看照片和那天发生的小事。</p>
    <button class="btn btn-primary btn-sm" data-action="add-city">${icon('i-plus')}记录新回忆</button>
  </div>`;
}
function quoteHTML() {
  const q = currentQuote();
  return `
  <div class="quote">
    <div class="q">“</div>
    <div class="txt">${esc(q[0])}</div>
    <div class="sig"><span>— ${esc(q[1])} · 今日情话</span><button data-action="quote-next">${icon('i-refresh')}换一句</button></div>
  </div>`;
}
function minisHTML() {
  const na = nextAnniversary();
  const sign = currentSign();
  const title = na ? na.item.title : '还没有纪念日';
  const sub = na ? (na.occ.days === 0 ? '就是今天' : `还有 ${na.occ.days} 天`) : '去添加一个吧';
  return `
  <div class="minis">
    <div class="mini anniv" data-action="nav" data-view="anniv">
      <div class="k">下一个纪念日</div>
      <div class="v">${esc(title)}<b>${sub}</b></div>
    </div>
    <div class="mini sign">
      <div class="k">今日恋爱签</div>
      <div class="v">宜：${esc(sign.yi)}<br>忌：${esc(sign.ji)}</div>
    </div>
  </div>`;
}

async function initMapView() {
  const canvas = $('#map-canvas');
  if (!canvas) return;
  map = new ChinaMap(canvas, {
    onSelectCity: (id) => selectCity(id),
    onWishClick: (wish) => openCityWishModal(wish),
    onPickPrefecture: (p) => openCityModal({ prefill: { name: p.name, province: p.province, lng: p.lng, lat: p.lat } }),
    onPickCounty: (p) => openCityModal({ prefill: { name: p.name, province: p.province, lng: p.lng, lat: p.lat } }),
    onViewChange: (v) => updateMapLevel(v),
  });
  await map.init();
  window.__universeMap = map;
  map.setData({
    cities: state.cities, wishes: state.wishes, selectedId: ui.selectedCityId,
    showRoute: ui.showRoute, showWishes: ui.showWishes,
  });
  if (ui.selectedCityId && ui.focusCity) { map.focusCity(ui.selectedCityId); ui.focusCity = false; }
  updateMapLevel({ level: map.level(), z: map.z });
}
function updateMapLevel(v) {
  const box = $('#map-levels');
  if (box) {
    $$('button', box).forEach((b) => b.classList.toggle('on', b.dataset.level === v.level));
  }
}
function selectCity(id, focus = false) {
  ui.selectedCityId = Number(id);
  try { history.replaceState(null, '', '#map/' + ui.selectedCityId); } catch (e) { /* ignore */ }
  if (ui.view === 'map' && map) {
    const holder = $('#city-panel');
    const sel = findCity(ui.selectedCityId);
    if (holder) holder.outerHTML = sel ? cityCardHTML(sel) : emptyCityCardHTML();
    map.setData({ cities: state.cities, wishes: state.wishes, selectedId: ui.selectedCityId, showRoute: ui.showRoute, showWishes: ui.showWishes });
    enhanceA11y();
    if (focus) map.focusCity(ui.selectedCityId);
    return;
  }
  ui.view = 'map';
  ui.focusCity = focus;
  renderRail();
  renderView();
}
function updateMapDynamic() {
  if (ui.view !== 'map' || !map) { renderView(); return; }
  const sel = findCity(ui.selectedCityId);
  if (!sel) ui.selectedCityId = null;
  const holder = $('#city-panel');
  if (holder) holder.outerHTML = sel ? cityCardHTML(sel) : emptyCityCardHTML();
  const pol = $('#polaroids');
  if (pol) pol.outerHTML = polaroidsHTML();
  const stats = $('#map-stats');
  if (stats) stats.innerHTML = statsHTML();
  const fp = $('#footprint-panel');
  if (fp) fp.outerHTML = footprintPanelHTML();
  const sub = $('#hero-sub');
  if (sub) sub.innerHTML = heroSubHTML();
  map.setData({ cities: state.cities, wishes: state.wishes, selectedId: ui.selectedCityId, showRoute: ui.showRoute, showWishes: ui.showWishes });
  enhanceA11y();
  tickClock();
}

/* ── timeline ── */
function timelineEntries() {
  const out = [];
  for (const c of state.cities) out.push({ kind: 'city', date: c.date || '', id: c.id, city: c });
  for (const m of (state.moments || [])) out.push({ kind: 'moment', date: m.date || '', id: m.id, moment: m });
  return out;
}
function viewTimeline() {
  const all = timelineEntries();
  const years = [...new Set(all.map((x) => (x.date || '').slice(0, 4)).filter(Boolean))].sort().reverse();
  if (ui.year !== 'all' && !years.includes(ui.year)) ui.year = 'all';
  const list = all.filter((x) => ui.year === 'all' || (x.date || '').startsWith(ui.year))
    .sort((a, b) => (b.date || '').localeCompare(a.date || '') || (a.kind === b.kind ? b.id - a.id : (a.kind === 'moment' ? -1 : 1)));
  const otd = onThisDayItems();
  return `
  <div class="page-head">
    <div><h1>我们的<span class="rose">时光轴</span></h1><div class="sub">一起走过的 ${state.cities.length} 座城市，${(state.moments || []).length} 条回忆碎片，${state.stats.photos} 张照片</div></div>
    <button class="btn btn-primary" data-action="add-city">${icon('i-plus')}记录新回忆</button>
  </div>
  <div class="tl-chips">
    <button class="chip ${ui.year === 'all' ? 'active' : ''}" data-action="tl-year" data-year="all">全部</button>
    ${years.map((y) => `<button class="chip ${ui.year === y ? 'active' : ''}" data-action="tl-year" data-year="${y}">${y} 年</button>`).join('')}
  </div>
  <div class="scroll-area">
    ${otd.length ? `<div class="card otd-banner" data-action="open-memory" data-kind="${otd[0].kind}" data-id="${otd[0].id}">
      ${heartSvg('')}<span class="otd-k">那年今日</span>
      <span class="otd-t">${esc(otd[0].date.slice(0, 4))} 年的今天，你们${otd[0].kind === 'city' ? '在' + esc(otd[0].title) : '记下了「' + esc(otd[0].title) + '」'}</span>
      ${otd.length > 1 ? `<span class="otd-more">还有 ${otd.length - 1} 条</span>` : ''}
    </div>` : ''}
    <div class="tl-list">
      ${list.length ? list.map((x) => {
        const d = parseDate(x.date) || new Date();
        if (x.kind === 'city') {
          const c = x.city;
          const cover = (c.photos || [])[0];
          return `<div class="tl-item">
            <div class="tl-date"><b>${pad2(d.getDate())}</b><span>${d.getFullYear()}.${pad2(d.getMonth() + 1)}</span></div>
            <div class="tl-axis"><div class="tl-dot">${heartSvg('')}</div></div>
            <div class="card tl-card" data-action="open-city" data-id="${c.id}">
              ${cover ? `<img class="tl-cover" src="/media/thumbs/${cover.thumb}" alt="">` : `<div class="tl-cover"></div>`}
              <div class="tl-body">
                <h3>${esc(c.name)} <small>${esc(c.province || '')} · 第 ${cityDayNo(c.date).toLocaleString('en-US')} 天</small></h3>
                ${c.story ? `<p>${esc(c.story)}</p>` : ''}
                <div class="tags">${(c.tags || []).slice(0, 4).map((t) => `<span class="tag">${esc(t)}</span>`).join('')}</div>
                ${(c.photos || []).length > 1 ? `<div class="tl-photos">${c.photos.slice(0, 6).map((p) => `<img src="/media/thumbs/${p.thumb}" alt="">`).join('')}</div>` : ''}
              </div>
            </div>
          </div>`;
        }
        const m = x.moment;
        return `<div class="tl-item moment-item">
          <div class="tl-date"><b>${pad2(d.getDate())}</b><span>${d.getFullYear()}.${pad2(d.getMonth() + 1)}</span></div>
          <div class="tl-axis"><div class="tl-dot moment">${icon(sourceIcon(m.source))}</div></div>
          <div class="card tl-card moment-card" data-action="open-moment" data-id="${m.id}">
            ${m.photo_thumb ? `<img class="tl-cover" src="/media/thumbs/${m.photo_thumb}" alt="">` : `<div class="tl-cover moment-cover">${icon(sourceIcon(m.source))}</div>`}
            <div class="tl-body">
              <h3>${esc(m.title || '回忆碎片')} <small>${esc(sourceLabel(m.source))}${m.city_name ? ' · ' + esc(m.city_name) : ''} · 第 ${cityDayNo(m.date).toLocaleString('en-US')} 天</small></h3>
              <p>${esc(m.text || '')}</p>
            </div>
          </div>
        </div>`;
      }).join('') : `<div class="tl-empty">这一年还没有回忆，去记录一段吧～</div>`}
    </div>
  </div>`;
}


/* ── plans (共享日历 / 约会计划) ── */
function monthKey(d = new Date()) { return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}`; }
function calMonthParts() {
  if (!ui.calMonth) ui.calMonth = monthKey();
  const [y, m] = ui.calMonth.split('-').map(Number);
  return { y, m };
}
function shiftMonth(delta) {
  const { y, m } = calMonthParts();
  ui.calMonth = monthKey(new Date(y, m - 1 + delta, 1));
}
function plansOn(dateStr) {
  return (state.plans || []).filter((p) => p.date === dateStr).sort((a, b) => (a.time || '').localeCompare(b.time || '') || a.id - b.id);
}
function annivOn(dateStr) {
  const md = dateStr.slice(5);
  return state.anniversaries.filter((a) => a.date === dateStr || ((a.yearly === 1 || a.yearly === true) && a.date.slice(5) === md));
}
function nextPlan() {
  const t = todayStr();
  return (state.plans || []).filter((p) => !p.done && p.date >= t)
    .sort((a, b) => (a.date || '').localeCompare(b.date || '') || (a.time || '').localeCompare(b.time || ''))[0] || null;
}
function nextPlanCardHTML(p) {
  if (!p) return `<div class="card today-plan" data-action="nav" data-view="plan"><div class="k">下一个计划</div><div class="tp-empty">还没有安排，一起去计划点什么吧</div></div>`;
  const d = daysBetween(todayStr(), p.date);
  const when = d === 0 ? '就是今天' : (d === 1 ? '明天' : `还有 ${d} 天`);
  return `<div class="card today-plan" data-action="nav" data-view="plan">
    <div class="k">下一个计划 · ${esc(formatCN(p.date))}${p.time ? ' ' + esc(p.time) : ''}</div>
    <b class="serif">${esc(p.title)}</b>
    <p>${esc(p.place || p.city_name || '')}${p.place && p.city_name ? ' · ' + esc(p.city_name) : ''} <span class="tp-when">${when}</span></p>
  </div>`;
}
function viewPlan() {
  const { y, m } = calMonthParts();
  const first = new Date(y, m - 1, 1);
  const startDow = first.getDay();
  const daysInMonth = new Date(y, m, 0).getDate();
  const today = todayStr();
  const cells = [];
  for (let i = 0; i < startDow; i++) cells.push(null);
  for (let d = 1; d <= daysInMonth; d++) cells.push(`${y}-${pad2(m)}-${pad2(d)}`);
  while (cells.length % 7 !== 0) cells.push(null);
  const upcoming = (state.plans || []).filter((p) => !p.done).sort((a, b) => (a.date || '').localeCompare(b.date || '') || (a.time || '').localeCompare(b.time || ''));
  const done = (state.plans || []).filter((p) => p.done).sort((a, b) => (b.done_date || '').localeCompare(a.done_date || ''));
  const cellHTML = cells.map((ds) => {
    if (!ds) return `<div class="cal-cell empty"></div>`;
    const plans = plansOn(ds);
    const anns = annivOn(ds);
    const day = Number(ds.slice(8));
    const isToday = ds === today;
    const chips = [
      ...anns.map((a) => `<span class="cal-chip anniv" title="纪念日：${esc(a.title)}">${heartSvg('')}${esc(a.title)}</span>`),
      ...plans.map((p) => `<button type="button" class="cal-chip plan ${p.done ? 'done' : ''}" data-action="plan-edit" data-id="${p.id}" title="${esc(p.title)}">${esc(p.title)}</button>`),
    ].slice(0, 3);
    const more = plans.length + anns.length - chips.length;
    return `<div class="cal-cell ${isToday ? 'today' : ''}" data-action="plan-add" data-date="${ds}">
      <div class="cal-day"><b>${day}</b>${isToday ? '<span>今天</span>' : ''}</div>
      <div class="cal-chips">${chips.join('')}${more > 0 ? `<span class="cal-more">+${more}</span>` : ''}</div>
    </div>`;
  }).join('');
  return `
  <div class="page-head">
    <div><h1>我们的<span class="rose">计划</span></h1><div class="sub">把想一起做的事放进日历，完成后会自动变成一条回忆</div></div>
    <button class="btn btn-primary" data-action="plan-add" data-date="${today}">${icon('i-plus')}添加计划</button>
  </div>
  <div class="scroll-area">
    <div class="plan-layout">
      <div class="card cal-card">
        <div class="cal-head">
          <button class="round-btn" data-action="plan-prev" title="上个月" aria-label="上个月">${icon('i-left')}</button>
          <div class="cal-title serif">${y} 年 ${m} 月</div>
          <div class="cal-head-ops">
            <button class="chip" data-action="plan-today">回到本月</button>
            <button class="round-btn" data-action="plan-next" title="下个月" aria-label="下个月">${icon('i-right')}</button>
          </div>
        </div>
        <div class="cal-weekdays">${['日', '一', '二', '三', '四', '五', '六'].map((w) => `<span>${w}</span>`).join('')}</div>
        <div class="cal-grid">${cellHTML}</div>
        <div class="cal-hint">${icon('i-sparkle')}点任意日期添加计划，点计划可编辑；带爱心的日子是纪念日</div>
      </div>
      <aside class="plan-side">
        <div class="card plan-list-card">
          <div class="daily-head"><div class="daily-title">${icon('i-flag')}<span>接下来的计划</span><small>${upcoming.length} 个</small></div></div>
          ${upcoming.length ? upcoming.map((p) => {
            const d = daysBetween(todayStr(), p.date);
            const when = d < 0 ? `已过 ${-d} 天` : (d === 0 ? '就是今天' : (d === 1 ? '明天' : `还有 ${d} 天`));
            return `<div class="plan-item">
              <div class="plan-date"><b>${esc(formatMD(p.date))}</b><span>${esc(p.time || '全天')}</span></div>
              <div class="plan-info"><b>${esc(p.title)}</b><small>${esc(p.place || p.city_name || '')}${p.note ? ' · ' + esc(p.note) : ''}</small><span class="plan-when">${when}</span></div>
              <div class="plan-ops">
                <button data-action="plan-done" data-id="${p.id}" data-done="1" title="完成并记入回忆">${icon('i-check')}</button>
                <button data-action="plan-edit" data-id="${p.id}" title="编辑">${icon('i-edit')}</button>
                <button data-action="delete-plan" data-id="${p.id}" title="删除">${icon('i-trash')}</button>
              </div>
            </div>`;
          }).join('') : `<div class="mem-empty">还没有计划，点日历上的日期或右上角「添加计划」开始吧～</div>`}
        </div>
        ${done.length ? `<div class="card plan-list-card">
          <div class="daily-head"><div class="daily-title">${icon('i-check')}<span>已经完成的计划</span><small>${done.length} 个</small></div></div>
          ${done.map((p) => `<div class="plan-item done">
            <div class="plan-date"><b>${esc(formatMD(p.done_date || p.date))}</b><span>完成</span></div>
            <div class="plan-info"><b>${esc(p.title)}</b><small>${esc(p.place || p.city_name || '')}${p.note ? ' · ' + esc(p.note) : ''}</small></div>
            <div class="plan-ops">
              <button data-action="plan-done" data-id="${p.id}" data-done="0" title="取消完成">${icon('i-refresh')}</button>
              <button data-action="delete-plan" data-id="${p.id}" title="删除">${icon('i-trash')}</button>
            </div>
          </div>`).join('')}
        </div>` : ''}
      </aside>
    </div>
  </div>`;
}
function openPlanModal(opts = {}) {
  const editing = opts.id ? (state.plans || []).find((p) => p.id === Number(opts.id)) : null;
  modal = { type: 'plan', editing };
  const date = editing ? editing.date : (opts.date || todayStr());
  openModal(`${modalHead(editing ? '编辑计划' : '添加计划', 'i-flag')}
    <form id="plan-form" class="modal-form" data-form="plan-form" style="display:flex;flex-direction:column;min-height:0;flex:1">
      <div class="modal-body">
        <div class="field"><label>计划名称</label><input class="input" name="title" value="${esc(editing ? editing.title : '')}" placeholder="例如：周末去看一场展 / 一起做顿晚饭" maxlength="80" required></div>
        <div class="form-row">
          <div class="field"><label>日期</label><input class="input" type="date" name="date" value="${esc(date)}" required></div>
          <div class="field"><label>时间（可选）</label><input class="input" type="time" name="time" value="${esc(editing ? editing.time : '')}"></div>
        </div>
        <div class="form-row">
          <div class="field"><label>地点（可选）</label><input class="input" name="place" value="${esc(editing ? editing.place : '')}" placeholder="例如：美术馆 / 家里" maxlength="80"></div>
          <div class="field"><label>关联城市（可选）</label><select class="select" name="cityId"><option value="">不关联</option>${state.cities.map((c) => `<option value="${c.id}" ${editing && editing.city_id === c.id ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></div>
        </div>
        <div class="field"><label>备注（可选）</label><textarea class="textarea" name="note" maxlength="500" placeholder="想提前准备什么、想说的话……">${esc(editing ? editing.note : '')}</textarea></div>
      </div>
      <div class="modal-foot">
        ${editing ? `<button class="btn btn-danger btn-sm left" type="button" data-action="delete-plan" data-id="${editing.id}">${icon('i-trash')}删除</button>` : ''}
        <button class="btn btn-outline btn-sm" data-action="modal-close" type="button">取消</button>
        <button class="btn btn-primary btn-sm" type="submit">${icon('i-check')}${editing ? '保存修改' : '加入日历'}</button>
      </div>
    </form>`, true);
}

/* ── wrapped (年度回顾) ── */
async function openWrapped(year) {
  try {
    const y = year || ui.wrappedYear || new Date().getFullYear();
    const data = await api.wrapped(y);
    ui.wrapped = data;
    ui.wrappedYear = data.year;
    ui.view = 'wrapped';
    try { history.replaceState(null, '', '#wrapped'); } catch (e) { /* ignore */ }
    renderRail();
    renderView();
  } catch (e) { toast(e.message, 'error'); }
}
function viewWrapped() {
  const w = ui.wrapped;
  if (!w) return `<div class="page-head"><div><h1>我们的<span class="rose">年度报告</span></h1><div class="sub">正在整理这一年的回忆…</div></div></div>`;
  const cards = [
    [w.cityCount, '座城市'], [w.countryCount, '个国家'], [w.photoCount, '张照片'],
    [(w.wordCount || 0).toLocaleString('en-US'), '写下的字'], [w.longestStreak || 0, '天最长连续问答'],
    [w.momentCount, '条回忆碎片'], [w.wishDoneCount, '个心愿达成'], [w.dailyDays, '天每日一问'],
  ];
  const months = w.byMonth || [];
  const maxM = Math.max(1, ...months);
  const bestM = (w.bestMonth && w.bestMonth.month) || 0;
  const monthBars = months.map((v, i) => `<div class="wm-col ${bestM === i + 1 ? 'best' : ''}" title="${i + 1} 月 · ${v} 条记录"><div class="wm-bar-wrap"><i style="height:${v ? Math.max(10, Math.round(v / maxM * 100)) : 3}%"></i></div><span>${i + 1}月</span></div>`).join('');
  const rng = w.longestStreakRange || [];
  const streakSub = w.longestStreak
    ? `连续 ${w.longestStreak} 天两个人都在回答${rng.length === 2 ? `（${esc(formatCN(rng[0]))} — ${esc(formatCN(rng[1]))}）` : ''}`
    : '还没有两个人连续回答的记录';
  const routeBits = [];
  if (w.firstCity) routeBits.push(`从 ${esc(w.firstCity)}${w.lastCity && w.lastCity !== w.firstCity ? ' 到 ' + esc(w.lastCity) : ''}`);
  if (w.km) routeBits.push(`红线在地图上长了 ${Number(w.km).toLocaleString('en-US')} 公里`);
  if (w.bestMonth) routeBits.push(`最充实的是 ${w.bestMonth.month} 月（${w.bestMonth.count} 条记录）`);
  routeBits.push(`有记录的天数：${w.recordDays || 0} 天`);
  routeBits.push(`写下的字：${(w.wordCount || 0).toLocaleString('en-US')} 字`);
  return `
  <div class="page-head">
    <div><h1>我们的 <span class="rose">${w.year}</span> 年度报告</h1><div class="sub">这一年的我们，都藏在这些数字和故事里 · 可以保存成一张长图分享</div></div>
    <div class="actions">
      <button class="btn btn-outline btn-sm" data-action="nav" data-view="today">${icon('i-left')}回到今天</button>
      <button class="btn btn-primary btn-sm" data-action="wrapped-report" data-year="${w.year}">${icon('i-download')}年度报告长图</button>
      <button class="btn btn-outline btn-sm" data-action="wrapped-book" data-year="${w.year}">${icon('i-book')}年度回忆书</button>
      <button class="btn btn-outline btn-sm" data-action="wrapped-poster" data-year="${w.year}">${icon('i-image')}年度海报</button>
    </div>
  </div>
  <div class="scroll-area">
    <div class="wrapped-hero card">
      <div class="k">${w.year} 年，我们在一起走过了</div>
      <div class="big"><b>${w.daysTogether}</b><span>天</span></div>
      <div class="sub">从 ${esc(formatCN(state.settings.startDate))} 到 ${esc(formatCN(todayStr()))} · ${esc(state.settings.recipient)} &amp; ${esc(state.settings.sender)}</div>
      <div class="wrapped-years">${(w.years || []).map((y) => `<button class="chip ${String(y) === String(w.year) ? 'active' : ''}" data-action="open-wrapped" data-year="${y}">${y} 年</button>`).join('')}</div>
    </div>
    <div class="wrapped-grid">${cards.map(([num, lab]) => `<div class="card wrapped-stat"><b>${num}</b><span>${lab}</span></div>`).join('')}</div>
    <div class="card wrapped-highlights">
      <div class="wh-item"><b>${(w.wordCount || 0).toLocaleString('en-US')}</b><span>今年写下的字</span><small>城市故事、小事、回忆、情话、心愿与问答</small></div>
      <div class="wh-item"><b>${w.longestStreak || 0}<small> 天</small></b><span>最长连续每日一问</span><small>${streakSub}</small></div>
      <div class="wh-item"><b>${w.recordDays || 0}</b><span>有记录的天数</span><small>${w.bestMonth ? `最充实的是 ${w.bestMonth.month} 月` : '慢慢记，慢慢攒'}</small></div>
    </div>
    <div class="wrapped-cols">
      <div class="card wrapped-card">
        <h3 class="serif">${w.year} 年月度足迹</h3>
        <div class="wrapped-months">${monthBars}</div>
        <div class="hint wrapped-month-cap">${w.bestMonth ? `${w.bestMonth.month} 月留下的记录最多，共 ${w.bestMonth.count} 条；柱子越高，这个月过得越热闹。` : '这一年还没有记录，下一笔想写在哪里？'}</div>
      </div>
      <div class="card wrapped-card">
        <h3 class="serif">${w.year} 年去过的地方</h3>
        ${w.cities && w.cities.length ? `<div class="wrapped-cities">${w.cities.map((c) => `<div class="wrapped-city"><b>${esc(c.name)}</b><small>${esc(c.province || '')} · ${esc(formatCN(c.date))}</small></div>`).join('')}</div>` : `<div class="mem-empty">这一年还没有点亮新的城市，下一站想去哪里？</div>`}
      </div>
    </div>
    <div class="wrapped-cols">
      <div class="card wrapped-card">
        <h3 class="serif">今年最心动</h3>
        ${w.bestCity ? `<div class="wrapped-best"><b>${esc(w.bestCity.name)}</b><span class="wrapped-hearts">${Array.from({ length: w.bestCity.rating || 0 }).map(() => heartSvg('')).join('')}</span><p>${esc(w.bestCity.story || '')}</p><small>${esc(formatCN(w.bestCity.date))}</small></div>` : `<div class="mem-empty">还没有记录</div>`}
        ${(w.topTags || []).length ? `<div class="tags" style="margin-top:12px">${w.topTags.map((t) => `<span class="tag">${esc(t)}</span>`).join('')}</div>` : ''}
      </div>
      <div class="card wrapped-card">
        <h3 class="serif">今年记下的回忆</h3>
        ${(w.topMoments || []).length ? w.topMoments.map((m) => `<div class="wrapped-moment"><b>${esc(m.title)}</b><small>${esc(formatCN(m.date))}</small><p>${esc(m.text)}</p></div>`).join('') : `<div class="mem-empty">今年还没有回忆碎片</div>`}
      </div>
    </div>
    <div class="wrapped-cols">
      <div class="card wrapped-card">
        <h3 class="serif">今年完成的心愿</h3>
        ${(w.wishesDone || []).length ? w.wishesDone.map((t) => `<div class="wrapped-line">${heartSvg('')}<span>${esc(t)}</span></div>`).join('') : `<div class="mem-empty">今年还没有完成的心愿</div>`}
      </div>
      <div class="card wrapped-card">
        <h3 class="serif">这一年的路线</h3>
        <div class="wrapped-route">${routeBits.map((b) => `<div class="wrapped-line">${heartSvg('')}<span>${b}</span></div>`).join('')}</div>
      </div>
    </div>
  </div>`;
}

/* ── poster modal ── */
function openPosterModal(res, template = 'classic', year = null) {
  modal = { type: 'poster', template, year, url: res.url, path: res.path };
  const tabs = [['classic', '足迹地图'], ['wrapped', '年度回顾'], ['moments', '回忆卡片'], ['report', '年度报告']];
  openModal(`${modalHead('我们的海报', 'i-image')}
    <div class="modal-body" style="align-items:center">
      <div class="poster-tabs">${tabs.map(([id, label]) => `<button class="chip ${template === id ? 'active' : ''}" data-action="poster-tab" data-template="${id}">${label}</button>`).join('')}</div>
      <img id="poster-img" src="${res.url}" alt="海报" style="max-width:100%;max-height:54vh;border-radius:16px;border:1px solid var(--line);box-shadow:var(--shadow)">
      <div class="hint" id="poster-hint" style="font-size:12px;color:var(--muted)">${template === 'report' ? '1080 × 1920 年度报告长图，可以保存下来发朋友圈或发给 TA。' : '1080 × 1440 高清海报，可以保存下来发朋友圈或打印出来。'}</div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-soft btn-sm left" data-action="open-folder" data-target="posters" type="button">${icon('i-folder')}打开所在文件夹</button>
      <a class="btn btn-outline btn-sm" id="poster-download" href="${res.url}" download="恋爱日志海报.png">${icon('i-download')}保存图片</a>
      <button class="btn btn-primary btn-sm" data-action="modal-close" type="button">好的</button>
    </div>`, true);
}

/* ── memory book modal (v1.5) ── */
function bookYears() {
  const set = new Set([String(new Date().getFullYear())]);
  for (const c of state.cities || []) if (/^\d{4}/.test(c.date || '')) set.add((c.date || '').slice(0, 4));
  for (const m of state.moments || []) if (/^\d{4}/.test(m.date || '')) set.add((m.date || '').slice(0, 4));
  for (const n of state.notes || []) if (/^\d{4}/.test(n.date || '')) set.add((n.date || '').slice(0, 4));
  return [...set].filter((y) => /^\d{4}$/.test(y)).sort((a, b) => b.localeCompare(a));
}
function openBookModal(year = null) {
  const y = year ? Number(year) : null;
  ui.bookYear = y;
  modal = { type: 'book', year: y };
  const years = bookYears();
  openModal(`${modalHead('我们的回忆书', 'i-book')}
    <div class="modal-body">
      <div class="book-intro">把你们点亮过的城市、拍下的照片、写下的小事和情话，排成一本可以翻阅、打印、珍藏的回忆书：封面、写在前面、按年份分章，每座城市一页。照片会直接嵌入文件里，换台电脑也能打开。v1.7 起目录可以点击跳转，并新增「城市索引」「我们的问答」章节和三种配色；v1.8 起新增三种版式（经典竖版 / 横向杂志 / 双栏图文），还可以自定义封面标题和一句献词。</div>
      <div class="field">
        <label>收录范围</label>
        <div class="chip-row" id="book-years">
          <button type="button" class="chip ${!y ? 'active' : ''}" data-action="book-year" data-year="">全部年份</button>
          ${years.map((yy) => `<button type="button" class="chip ${String(y) === yy ? 'active' : ''}" data-action="book-year" data-year="${yy}">${yy} 年</button>`).join('')}
        </div>
      </div>
      <div class="field">
        <label>版式</label>
        <div class="chip-row" id="book-layouts">
          ${[['classic', '经典竖版'], ['magazine', '横向杂志'], ['columns', '双栏图文']].map(([id, name]) => `<button type="button" class="chip ${(ui.bookLayout || 'classic') === id ? 'active' : ''}" data-action="book-layout" data-layout="${id}">${name}</button>`).join('')}
        </div>
        <div class="hint" id="book-layout-hint">${ui.bookLayout === 'magazine' ? 'A4 横版：左边大图、右边故事，适合在大屏幕上翻阅和打印成册。' : (ui.bookLayout === 'columns' ? 'A4 竖版：左列照片、右列故事与小事，图文并排更好读。' : 'A4 竖版：故事、大图、拍立得小照片依次排列，经典耐看。')}</div>
      </div>
      <div class="field">
        <label>封面与配色</label>
        <div class="chip-row" id="book-themes">
          ${[['rose', '经典玫瑰'], ['night', '星夜'], ['cream', '奶油晨光']].map(([id, name]) => `<button type="button" class="chip ${(ui.bookTheme || 'rose') === id ? 'active' : ''}" data-action="book-theme" data-theme="${id}">${name}</button>`).join('')}
        </div>
      </div>
      <div class="form-row">
        <div class="field"><label>封面标题（选填）</label><input class="input" id="book-title" maxlength="40" placeholder="我们的恋爱回忆书" value="${esc(ui.bookTitle || '')}"></div>
        <div class="field"><label>封面献词（选填）</label><input class="input" id="book-dedication" maxlength="80" placeholder="写一句想放在封面上的话" value="${esc(ui.bookDedication || '')}"></div>
      </div>
      <label class="switch book-qa-switch"><input type="checkbox" id="book-qa" ${ui.bookQa !== false ? 'checked' : ''}><span class="track"></span><span>收录「我们的问答」（每日一问里你们写下的答案）</span></label>
      <div class="data-actions">
        <button class="btn btn-primary btn-sm" type="button" data-action="book-export">${icon('i-download')}导出 HTML 回忆书</button>
        <button class="btn btn-outline btn-sm" type="button" data-action="book-pdf">${icon('i-book')}导出 PDF（A4 可打印）</button>
      </div>
      <div id="book-result" class="book-result"></div>
      <div class="hint">回忆书保存在数据目录的 books/ 文件夹；PDF 用电脑上的 Edge / Chrome 排版成 A4 大小，可以直接打印成册（首次可能需要几秒）。</div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-soft btn-sm left" data-action="open-folder" data-target="books" type="button">${icon('i-folder')}打开 books 文件夹</button>
      <button class="btn btn-primary btn-sm" data-action="modal-close" type="button">关闭</button>
    </div>`, false);
}
function renderBookResult(res, title) {
  const box = $('#book-result');
  const kb = Math.max(1, Math.round((res.size || 0) / 1024));
  const bits = [`${kb} KB`];
  if (res.pages) bits.push(`${res.pages} 页`);
  if (res.cities) bits.push(`${res.cities} 座城市`);
  if (res.photos) bits.push(`${res.photos} 张照片`);
  if (res.themeName) bits.push(`配色：${res.themeName}`);
  if (res.layoutName) bits.push(`版式：${res.layoutName}`);
  if (res.coverTitle && res.coverTitle !== '我们的恋爱回忆书') bits.push(`封面：${res.coverTitle}`);
  if (res.qa) bits.push(`${res.qa} 个问答`);
  if (box) {
    box.innerHTML = `<div class="book-done">
      <div class="book-done-head">${icon('i-check')}<b>${esc(title)}</b></div>
      <div class="path-box">${esc(res.path || '')}</div>
      <div class="book-done-foot"><span class="hint">${esc(bits.join(' · '))}</span>
        <button class="btn btn-outline btn-sm" type="button" data-action="book-open" data-path="${esc(res.path || '')}">${icon('i-book')}打开看看</button></div>
    </div>`;
  }
  toast(title, 'success');
}
function bookOptions() {
  const titleEl = $('#book-title'), dedEl = $('#book-dedication');
  return {
    theme: ui.bookTheme || 'rose',
    includeQa: ui.bookQa !== false,
    layout: ui.bookLayout || 'classic',
    coverTitle: titleEl ? titleEl.value.trim() : (ui.bookTitle || ''),
    dedication: dedEl ? dedEl.value.trim() : (ui.bookDedication || ''),
  };
}

/* ── v1.6 sync conflicts modal ── */
const CONFLICT_FIELD_LABELS = {
  name: '名称', province: '省份', date: '日期', story: '故事', rating: '心动指数', text: '内容',
  title: '标题', author: '作者', time: '时间', place: '地点', note: '备注', done: '完成',
  done_date: '完成日期', yearly: '每年重复', lunar: '农历', lunar_month: '农历月', lunar_day: '农历日', kind: '类型',
};
const CONFLICT_KINDS = {
  cities: '城市回忆', memories: '回忆碎片', anniversaries: '纪念日', wishes: '愿望', notes: '情话',
  moments: '回忆碎片', plans: '计划', daily_answers: '每日一问',
};
function fmtConflictVal(key, v) {
  if (key === 'done' || key === 'yearly' || key === 'lunar') return Number(v) ? '是' : '否';
  if (key === 'lunar_month') return Number(v) ? (['', '正月', '二月', '三月', '四月', '五月', '六月', '七月', '八月', '九月', '十月', '冬月', '腊月'][Number(v)] || String(v)) : '';
  if (key === 'lunar_day') return Number(v) ? `第 ${Number(v)} 天` : '';
  if (key === 'rating') return Number(v) ? `${Number(v)} 颗心` : '';
  if (key === 'kind') return v === 'city' ? '想去的城市' : (v === 'todo' ? '想做的事' : String(v || ''));
  if (v === null || v === undefined || v === '') return '（空）';
  return String(v);
}
function conflictDiffFields(c) {
  const out = [];
  const norm = (x) => (x === null || x === undefined) ? '' : String(x);
  for (const k of (c.fields || [])) {
    if (norm(c.local ? c.local[k] : '') !== norm(c.remote ? c.remote[k] : '')) out.push(k);
  }
  return out;
}
function conflictTextKey(c) {
  const f = c.fields || [];
  if (c.tbl === 'cities') return f.includes('story') ? 'story' : (f.includes('name') ? 'name' : '');
  if (f.includes('text')) return 'text';
  if (f.includes('note')) return 'note';
  return '';
}
function openConflictsModal() {
  modal = { type: 'conflicts' };
  openModal(`${modalHead('同步冲突', 'i-flag')}
    <div class="modal-body">
      <div class="hint">两台电脑都在上次同步之后改过同一条内容时，软件会保留本机版本并在这里列出两边的内容，由你决定保留哪一边；处理结果会在下一次同步时同步给对方。</div>
      <div id="conflict-list" class="conflict-list"><div class="mem-empty">正在读取冲突…</div></div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-soft btn-sm left" type="button" data-action="open-sync-diag">${icon('i-search')}同步诊断</button>
      <button class="btn btn-primary btn-sm" type="button" data-action="modal-close">关闭</button>
    </div>`, false);
  loadConflicts();
}
async function loadConflicts() {
  const box = $('#conflict-list');
  if (!box) return;
  let items = [];
  try { const res = await api.syncConflicts(); items = res.items || []; }
  catch (e) { box.innerHTML = `<div class="mem-empty">${esc(e.message)}</div>`; return; }
  if (!items.length) {
    box.innerHTML = '<div class="mem-empty">没有需要处理的冲突，两台电脑的内容是一致的～</div>';
    return;
  }
  box.innerHTML = items.map((c) => {
    const diffs = conflictDiffFields(c);
    const keys = diffs.length ? diffs : (c.fields || []).slice(0, 4);
    const rows = `<div class="conflict-row head"><span class="cl"></span><span class="cv">本机版本</span><span class="cv">对方版本</span></div>` +
      keys.map((k) => `<div class="conflict-row"><span class="cl">${esc(CONFLICT_FIELD_LABELS[k] || k)}</span>
        <span class="cv local">${esc(fmtConflictVal(k, c.local ? c.local[k] : ''))}</span>
        <span class="cv remote">${esc(fmtConflictVal(k, c.remote ? c.remote[k] : ''))}</span></div>`).join('');
    const tkey = conflictTextKey(c);
    const mergeBox = tkey ? `<div class="conflict-merge hidden" id="conflict-merge-${c.id}">
      <div class="hint">编辑合并后的内容（已填入本机版本，对方版本见上方右侧）：</div>
      <textarea class="input" id="conflict-text-${c.id}" rows="4">${esc((c.local && c.local[tkey]) || '')}</textarea>
      <div class="data-actions"><button class="btn btn-primary btn-sm" type="button" data-action="conflict-merge-save" data-id="${c.id}" data-field="${tkey}">${icon('i-check')}保存合并结果</button></div>
    </div>` : '';
    return `<div class="conflict-card" data-id="${c.id}">
      <div class="conflict-head"><b class="serif">${esc(c.title || '同步内容')}</b><span class="trash-kind">${esc(CONFLICT_KINDS[c.tbl] || c.tbl)}</span>
        <small>${c.localTs ? esc(fmtSyncTime(c.localTs)) + ' 本机改过' : ''}${c.remoteTs ? ' · ' + esc(fmtSyncTime(c.remoteTs)) + ' 对方改过' : ''}</small></div>
      <div class="conflict-cols">${rows}</div>
      <div class="data-actions">
        <button class="btn btn-outline btn-sm" type="button" data-action="conflict-local" data-id="${c.id}">${icon('i-check')}保留本机</button>
        <button class="btn btn-outline btn-sm" type="button" data-action="conflict-remote" data-id="${c.id}">${icon('i-download')}采用对方</button>
        ${tkey ? `<button class="btn btn-soft btn-sm" type="button" data-action="conflict-merge" data-id="${c.id}">${icon('i-edit')}合并文本</button>` : ''}
      </div>
      ${mergeBox}
    </div>`;
  }).join('');
}
async function resolveConflict(id, choice, fields = {}) {
  try {
    const res = await api.resolveConflict(id, choice, fields);
    state = res.state;
    toast('已处理这条冲突', 'success');
    if (modal && modal.type === 'conflicts') loadConflicts(); else renderView();
    try {
      const r = await api.syncNow();
      state = r.state;
      ui.syncSeen = (state.sync && state.sync.lastSyncAt) || '';
      if (modal && modal.type === 'conflicts') loadConflicts(); else if (ui.view === 'settings') renderView();
    } catch (e2) { /* the next automatic sync will send the resolution */ }
  } catch (e) { toast(e.message, 'error'); }
}

/* ── v1.6 sync diagnostics modal ── */
function openSyncDiagModal() {
  modal = { type: 'sync-diag' };
  openModal(`${modalHead('同步诊断', 'i-search')}
    <div class="modal-body">
      <div id="diag-body" class="diag-body"><div class="mem-empty">正在检查同步状态…</div></div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-soft btn-sm left" type="button" data-action="open-sync-diag">${icon('i-refresh')}重新检查</button>
      <button class="btn btn-primary btn-sm" type="button" data-action="modal-close">关闭</button>
    </div>`, false);
  loadDiagnostics();
}
async function loadDiagnostics() {
  const box = $('#diag-body');
  if (!box) return;
  let d;
  try { const res = await api.syncDiagnostics(); d = res.diagnostics || {}; }
  catch (e) { box.innerHTML = `<div class="mem-empty">${esc(e.message)}</div>`; return; }
  const modeLabel = d.mode === 'webdav' ? 'WebDAV 直连' : '同步文件夹';
  const sm = d.summary || {};
  const lastBits = [];
  if (sm.added) lastBits.push(`新增 ${sm.added}`);
  if (sm.updated) lastBits.push(`更新 ${sm.updated}`);
  if (sm.deleted) lastBits.push(`删除 ${sm.deleted}`);
  if (sm.conflicts) lastBits.push(`冲突 ${sm.conflicts}`);
  const sizeMB = d.remote && d.remote.size ? (d.remote.size / 1048576).toFixed(1) + ' MB' : '';
  const peers = (d.peers || []).length
    ? d.peers.map((p) => `<div class="diag-peer">${icon('i-check')}${esc(p.deviceName || '未命名设备')}${p.exportedAt ? ` · ${esc(fmtSyncTime(p.exportedAt))}` : ''}</div>`).join('')
    : '<div class="hint">还没有发现另一台设备</div>';
  const logs = (d.logs || []).slice().reverse().map((l) => `<div class="diag-log ${l.kind === 'error' ? 'err' : ''}"><span>${esc(String(l.t || '').slice(5, 19))}</span>${esc(l.msg || '')}</div>`).join('') || '<div class="hint">还没有同步日志</div>';
  box.innerHTML = `
    ${d.error ? `<div class="diag-warn">${esc(d.error)}</div>` : ''}
    <div class="diag-grid">
      <div class="diag-item"><span>同步方式</span><b>${esc(modeLabel)}</b></div>
      <div class="diag-item"><span>自动同步</span><b>${d.enabled ? '已开启' : '未开启'}</b></div>
      <div class="diag-item"><span>端到端加密</span><b>${d.encrypted ? '已开启' : '未开启'}</b></div>
      <div class="diag-item"><span>待处理冲突</span><b>${d.conflicts || 0} 条</b></div>
      <div class="diag-item"><span>上次同步</span><b>${esc(d.lastSyncAt || '还没有同步过')}</b></div>
      <div class="diag-item"><span>上次结果</span><b>${esc(lastBits.join('，') || (d.lastSyncAt ? '已是最新' : '—'))}${sm.durationMs ? `（${sm.durationMs} ms）` : ''}</b></div>
      <div class="diag-item"><span>云端备份</span><b>${(d.cloudBackup && d.cloudBackup.enabled) ? `已开启${d.cloudBackup.lastAt ? ' · ' + esc(d.cloudBackup.lastAt) : ''}` : '未开启'}</b></div>
      <div class="diag-item"><span>远端文件</span><b>${d.remote ? `${d.remote.devices} 个快照 · ${d.remote.blobs} 张照片${d.remote.backups ? ` · ${d.remote.backups} 份备份` : ''}${sizeMB ? ` · ${sizeMB}` : ''}` : '—'}</b></div>
    </div>
    <div class="path-box diag-loc">${esc(d.location || '（还没有设置同步位置）')}</div>
    <div class="diag-sec"><h4>已发现的设备</h4>${peers}</div>
    <div class="diag-sec"><h4>最近同步日志</h4><div class="diag-logs">${logs}</div></div>`;
}

/* ── v1.6 cloud backup restore modal ── */
function openCloudRestoreModal() {
  modal = { type: 'cloud-restore' };
  openModal(`${modalHead('从云端备份恢复', 'i-download')}
    <div class="modal-body">
      <div class="hint">下面是同步位置 backups/ 文件夹里的备份（最多保留最近 7 份）。恢复前软件会先把当前数据自动备份到本地，再整体恢复；本机的同步设备编号与设备名会保留。</div>
      <div id="cloud-restore-list" class="conflict-list"><div class="mem-empty">正在读取云端备份…</div></div>
    </div>
    <div class="modal-foot"><button class="btn btn-primary btn-sm" type="button" data-action="modal-close">关闭</button></div>`, false);
  loadCloudRestore();
}
async function loadCloudRestore() {
  const box = $('#cloud-restore-list');
  if (!box) return;
  let items = [];
  try { const res = await api.cloudBackupList(); items = res.items || []; }
  catch (e) { box.innerHTML = `<div class="mem-empty">${esc(e.message)}</div>`; return; }
  if (!items.length) { box.innerHTML = '<div class="mem-empty">云端还没有备份，可以先关闭弹窗点「立即备份到云端」。</div>'; return; }
  box.innerHTML = items.map((it) => `<div class="trash-item">
      <span class="si-ic">${icon(it.encrypted ? 'i-lock' : 'i-folder')}</span>
      <div class="si-body"><b>${esc(it.base || it.name)}${it.encrypted ? ' <em class="trash-kind">加密</em>' : ''}</b>
        <small>${it.mtime ? esc(fmtSyncTime(it.mtime * 1000)) : esc(it.name)}</small></div>
      <div class="trash-acts"><button class="btn btn-outline btn-sm" type="button" data-action="cloud-restore" data-name="${esc(it.name)}">${icon('i-download')}恢复</button></div>
    </div>`).join('');
}

/* ── v1.6 daily Q&A archive modal ── */
function openDailyHistoryModal() {
  modal = { type: 'daily-hist' };
  ui.dailyHistItems = [];
  ui.dailyHistYear = '';
  openModal(`${modalHead('我们的问答档案馆', 'i-sparkle')}
    <div class="modal-body">
      <div class="hint">每一天的问题和你们写下的答案都会收在这里，偶尔翻一翻，看看当时的你们在想什么。</div>
      <div class="chip-row" id="daily-hist-years"></div>
      <div id="daily-hist-list" class="daily-hist-list"><div class="mem-empty">正在翻找回忆…</div></div>
    </div>
    <div class="modal-foot"><button class="btn btn-primary btn-sm" type="button" data-action="modal-close">关闭</button></div>`, false);
  loadDailyHistory();
}
async function loadDailyHistory() {
  const box = $('#daily-hist-list');
  if (!box) return;
  try { const res = await api.dailyHistory(); ui.dailyHistItems = res.items || []; }
  catch (e) { box.innerHTML = `<div class="mem-empty">${esc(e.message)}</div>`; return; }
  renderDailyHistory();
}
function renderDailyHistory() {
  const box = $('#daily-hist-list');
  const ybox = $('#daily-hist-years');
  if (!box) return;
  const items = ui.dailyHistItems || [];
  const years = [...new Set(items.map((it) => (it.date || '').slice(0, 4)).filter((y) => /^\d{4}$/.test(y)))];
  if (ybox) {
    ybox.innerHTML = items.length
      ? [`<button type="button" class="chip ${!ui.dailyHistYear ? 'active' : ''}" data-action="daily-hist-year" data-year="">全部</button>`]
        .concat(years.map((y) => `<button type="button" class="chip ${ui.dailyHistYear === y ? 'active' : ''}" data-action="daily-hist-year" data-year="${y}">${y} 年</button>`)).join('')
      : '';
  }
  const list = ui.dailyHistYear ? items.filter((it) => (it.date || '').startsWith(ui.dailyHistYear)) : items;
  if (!list.length) {
    box.innerHTML = '<div class="mem-empty">还没有往期问答记录，等你们答完今天的问题再来看看吧～</div>';
    return;
  }
  const recipient = state.settings.recipient, sender = state.settings.sender;
  box.innerHTML = list.map((it) => {
    const q = dailyQuestion(it.qid);
    const ans = {};
    for (const a of (it.answers || [])) ans[a.author] = a.text || '';
    const row = (who) => `<div class="dh-ans"><span class="avatar ${avatarClass(who)}">${esc(initial(who))}</span><div class="dh-b"><b>${esc(who)}</b><p>${ans[who] ? esc(ans[who]) : '<span class="muted">这一天没有回答</span>'}</p></div></div>`;
    return `<div class="dh-card card">
      <div class="dh-head"><span class="dh-date">${esc(formatCN(it.date))}</span><span class="dh-theme">${esc(questionTheme(q))}</span>${it.both ? '<span class="dh-both">两人都答了</span>' : ''}</div>
      <div class="dh-q serif">“${esc(q)}”</div>
      ${row(recipient)}${row(sender)}
    </div>`;
  }).join('');
}

/* ── global search modal ── */
function openSearchModal() {
  modal = { type: 'search' };
  ui.searchItems = [];
  ui.searchActive = -1;
  openModal(`${modalHead('搜索全部回忆', 'i-search')}
    <div class="modal-body">
      <div class="search-box">${icon('i-search')}<input class="input" id="global-search" placeholder="搜索城市、回忆、情话、愿望、计划……" autocomplete="off"></div>
      <div id="search-suggest" class="search-suggest hidden"></div>
      <div id="search-results" class="search-results"><div class="mem-empty">输入关键词试试，比如「杭州」「火锅」「跨年」</div></div>
    </div>`, true);
  renderSearchSuggest(suggestFor(''), '');
  setTimeout(() => { const i = $('#global-search'); if (i) i.focus(); }, 60);
}
function searchRecent() {
  try {
    const arr = JSON.parse(localStorage.getItem('olu_search_recent') || '[]');
    return Array.isArray(arr) ? arr.filter((x) => typeof x === 'string' && x.trim()) : [];
  } catch (e) { return []; }
}
function pushSearchRecent(q) {
  q = (q || '').trim();
  if (!q) return;
  const list = [q, ...searchRecent().filter((x) => x !== q)].slice(0, 8);
  try { localStorage.setItem('olu_search_recent', JSON.stringify(list)); } catch (e) { /* ignore */ }
}
function suggestFor(q) {
  const out = [];
  const seen = new Set();
  const add = (item) => {
    const k = item.type + '|' + item.value;
    if (seen.has(k)) return;
    seen.add(k);
    out.push(item);
  };
  const qq = (q || '').trim();
  if (!qq) {
    for (const r of searchRecent()) add({ type: 'recent', label: r, sub: '最近搜索', value: r });
    return out.slice(0, 8);
  }
  const low = qq.toLowerCase();
  for (const c of state.cities || []) {
    if ((c.name || '').toLowerCase().includes(low)) {
      add({ type: 'city', label: c.name, sub: `${c.province || ''} · 已点亮的回忆`, value: c.name, id: c.id });
    }
  }
  const tags = new Set();
  for (const c of state.cities || []) for (const t of (c.tags || [])) tags.add(t);
  for (const t of tags) {
    if (t.toLowerCase().includes(low)) add({ type: 'tag', label: t, sub: '标签', value: t });
  }
  for (const c of citiesData || []) {
    if (out.length >= 8) break;
    const nm = c.short || c.name || '';
    const prov = c.province || '';
    if (nm.toLowerCase().includes(low) || prov.toLowerCase().includes(low)) {
      if ((state.cities || []).some((x) => x.name === nm)) continue;
      add({ type: 'builtin', label: nm, sub: `${prov} · 搜索关键词`, value: nm });
    }
  }
  return out.slice(0, 8);
}
function renderSearchSuggest(items, q) {
  const box = $('#search-suggest');
  if (!box) return;
  ui.searchItems = items || [];
  ui.searchActive = -1;
  if (!items || !items.length) { box.classList.add('hidden'); box.innerHTML = ''; return; }
  const icons = { recent: 'i-clock', city: 'i-pin', tag: 'i-star', builtin: 'i-search' };
  box.classList.remove('hidden');
  box.innerHTML = (q ? '' : '<div class="ss-cap">最近搜索</div>') + items.map((s, i) => `<button type="button" class="ss-item" data-action="search-suggest" data-idx="${i}">
    <span class="si-ic">${icon(icons[s.type] || 'i-search')}</span>
    <span class="ss-label">${esc(s.label)}</span><small>${esc(s.sub || '')}</small>
  </button>`).join('');
}
async function runGlobalSearch(q, save) {
  q = (q || '').trim();
  const box = $('#search-results');
  const sug = $('#search-suggest');
  if (sug) { sug.classList.add('hidden'); sug.innerHTML = ''; }
  if (!q) { if (box) box.innerHTML = '<div class="mem-empty">输入关键词试试，比如「杭州」「火锅」「跨年」</div>'; return; }
  if (save) pushSearchRecent(q);
  const seq = ++ui.searchSeq;
  try {
    const rs = await api.search(q);
    if (seq === ui.searchSeq) renderSearchResults(rs, q);
  } catch (err) { if (box) box.innerHTML = `<div class="mem-empty">${esc(err.message)}</div>`; }
}
function renderSearchResults(results, q) {
  const box = $('#search-results');
  if (!box) return;
  if (!results.length) { box.innerHTML = `<div class="mem-empty">没有找到和「${esc(q)}」有关的回忆</div>`; return; }
  const icons = { city: 'i-pin', moment: 'i-book', note: 'i-mail', wish: 'i-star', plan: 'i-flag' };
  box.innerHTML = results.map((r) => `<button type="button" class="search-item" data-action="search-go" data-type="${r.type}" data-id="${r.id}">
    <span class="si-ic">${icon(icons[r.type] || 'i-search')}</span>
    <span class="si-body"><b>${esc(r.title)}</b><small>${esc(r.sub || '')}${r.text ? ' · ' + esc(r.text) : ''}</small></span>
    ${icon('i-right')}
  </button>`).join('');
}
async function openTrashModal() {
  modal = { type: 'trash' };
  openModal(`${modalHead('回收站', 'i-trash')}
    <div class="modal-body">
      <div class="hint" style="margin-bottom:8px">删除的回忆卡、单张照片和手动回忆碎片会先放在这里，点「恢复」就能放回原处并同步给对方；「彻底删除」或清空后才会真正删掉文件。</div>
      <div id="trash-list" class="trash-list"><div class="mem-empty">正在读取回收站…</div></div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-danger btn-sm left" type="button" data-action="trash-empty">${icon('i-trash')}清空回收站</button>
      <button class="btn btn-primary btn-sm" data-action="modal-close" type="button">关闭</button>
    </div>`, false);
  let items = [];
  try {
    const res = await api.trashList();
    items = res.items || [];
  } catch (e) {
    const box0 = $('#trash-list');
    if (box0) box0.innerHTML = `<div class="mem-empty">${esc(e.message)}</div>`;
    return;
  }
  const box = $('#trash-list');
  if (!box) return;
  const emptyBtn = document.querySelector('.modal [data-action="trash-empty"]');
  if (!items.length) {
    box.innerHTML = '<div class="mem-empty">回收站是空的，这里很干净～</div>';
    if (emptyBtn) emptyBtn.disabled = true;
    return;
  }
  if (emptyBtn) emptyBtn.disabled = false;
  const icons = { city: 'i-pin', moment: 'i-book', photo: 'i-image' };
  const kinds = { city: '回忆卡', moment: '回忆碎片', photo: '照片' };
  box.innerHTML = items.map((t) => `<div class="trash-item" data-id="${t.id}">
    <span class="si-ic">${icon(icons[t.kind] || 'i-trash')}</span>
    <span class="si-body"><b>${esc(t.title || '未命名')}<em class="trash-kind">${kinds[t.kind] || esc(t.kind)}</em></b><small>${esc(t.subtitle || '')}${t.createdAt ? ' · 删除于 ' + esc(t.createdAt) : ''}</small></span>
    <span class="trash-acts">
      <button class="btn btn-soft btn-sm" type="button" data-action="trash-restore" data-id="${t.id}">恢复</button>
      <button class="btn btn-outline btn-sm" type="button" data-action="trash-delete" data-id="${t.id}">彻底删除</button>
    </span>
  </div>`).join('');
}
function goView(view) {
  ui.view = view;
  try { history.replaceState(null, '', '#' + view); } catch (e) { /* ignore */ }
  renderRail();
  renderView();
}

/* ── album ── */
function albumFiltered() {
  const all = allPhotos();
  if (ui.albumCity === 'all') return all;
  return all.filter((x) => x.city.id === Number(ui.albumCity));
}
function viewAlbum() {
  const list = albumFiltered();
  const citiesWithPhotos = state.cities.filter((c) => (c.photos || []).length);
  return `
  <div class="page-head">
    <div><h1>我们的<span class="rose">相册</span></h1><div class="sub">共 ${state.stats.photos} 张照片，点开可以看大图</div></div>
    <button class="btn btn-primary" data-action="add-city">${icon('i-camera')}添加照片</button>
  </div>
  <div class="album-filters">
    <button class="chip ${ui.albumCity === 'all' ? 'active' : ''}" data-action="album-filter" data-city="all">全部 (${state.stats.photos})</button>
    ${citiesWithPhotos.map((c) => `<button class="chip ${ui.albumCity === String(c.id) ? 'active' : ''}" data-action="album-filter" data-city="${c.id}">${esc(c.name)} (${c.photos.length})</button>`).join('')}
  </div>
  <div class="scroll-area">
    ${list.length ? `<div class="album-grid">${list.map(({ photo, city }) => `
      <div class="album-cell" data-action="open-photo" data-city="${city.id}" data-photo="${photo.id}">
        <img src="/media/thumbs/${photo.thumb}" alt="">
        <div class="ov"><b>${esc(photo.caption || city.name)}</b><small>${esc(city.name)} · ${esc(formatCN(city.date))}</small></div>
      </div>`).join('')}</div>` : `<div class="album-empty">还没有照片，去地图里添加一段回忆吧～</div>`}
  </div>`;
}

/* ── anniversaries ── */
function viewAnniv() {
  const na = nextAnniversary();
  const s = state.settings;
  return `
  <div class="page-head">
    <div><h1>我们的<span class="rose">纪念日</span></h1><div class="sub">重要的日子，一个都不想错过</div></div>
    <button class="btn btn-primary" data-action="add-anniv">${icon('i-plus')}添加纪念日</button>
  </div>
  <div class="scroll-area">
    <div class="anniv-hero">
      <div class="card anniv-main">
        <div class="k">我们在一起</div>
        <div class="big"><b data-together-days>${togetherDays().toLocaleString('en-US')}</b><span>天</span></div>
        <div class="clock" data-clock-short></div>
        <div class="since">从 ${esc(formatCN(s.startDate))} 开始 · ${esc(s.recipient)} &amp; ${esc(s.sender)}</div>
        <svg class="deco" viewBox="0 0 24 24"><path d="${HEART}"/></svg>
      </div>
      <div class="card anniv-next">
        <div class="k">下一个纪念日</div>
        ${na ? `<div class="name serif">${esc(na.item.title)}</div>
          <div class="num">${na.occ.days === 0 ? '今天' : na.occ.days}<small>${na.occ.days === 0 ? '就是今天呀' : '天后'}</small></div>
          <div class="date">${esc(formatCN(na.occ.date))}${na.item.yearly ? ' · 每年一次' : ''}</div>`
        : `<div class="name serif">还没有纪念日</div><div class="date">点右上角添加一个吧</div>`}
      </div>
    </div>
    <div class="anniv-grid" style="margin-top:14px">
      ${state.anniversaries.map((a) => {
        const occ = nextOccurrence(a);
        return `<div class="card anniv-card">
          <div class="ops">
            <button data-action="edit-anniv" data-id="${a.id}" title="编辑">${icon('i-edit')}</button>
            <button data-action="delete-anniv" data-id="${a.id}" title="删除">${icon('i-trash')}</button>
          </div>
          <div class="t serif">${esc(a.title)}</div>
          <div class="d">${a.lunar ? `${esc(a.lunarText || '农历')} · 每年重复` : `${esc(formatCN(a.date))}${a.yearly ? ' · 每年重复' : ' · 仅一次'}`}</div>
          <div class="cd">${occ ? occ.label : ''}${occ && occ.days >= 0 ? ` · ${esc(formatCN(occ.date))}` : ''}</div>
        </div>`;
      }).join('')}
    </div>
  </div>`;
}

/* ── wishes ── */
function claimTagHTML(who) {
  if (!who) return '';
  return `<em class="claim-tag"><i class="av ${avatarClass(who)}">${esc(initial(who))}</i>${esc(who)} 认领</em>`;
}
function viewWishes() {
  const cityWishes = state.wishes.filter((w) => w.kind === 'city');
  const todos = state.wishes.filter((w) => w.kind === 'todo');
  const pending = cityWishes.filter((w) => !w.done);
  const doneCities = cityWishes.filter((w) => w.done);
  const pendingTodos = todos.filter((t) => !t.done);
  const claimed = state.wishes.filter((w) => !w.done && (w.claimed_by || '').trim()).length;
  return `
  <div class="page-head">
    <div><h1>我们的<span class="rose">愿望单</span></h1><div class="sub">想去的地方、想一起做的事，一件一件慢慢实现${claimed ? ` · 已经有 ${claimed} 个被认领啦` : ''}</div></div>
    <button class="btn btn-primary" data-action="add-city-wish">${icon('i-plus')}想去的地方</button>
  </div>
  <div class="scroll-area">
    <div class="wish-section">
      <h2 class="serif">想去的地方 <small>${pending.length} 个愿望在路上</small></h2>
      ${pending.length ? `<div class="wish-city-grid">${pending.map((w) => `
        <div class="card wish-city-card ${w.claimed_by ? 'claimed' : ''}">
          <svg class="h-ic" viewBox="0 0 24 24"><path d="${HEART}"/></svg>
          <div class="info"><b>${esc(w.title)}</b><small>${esc(w.province || '')}</small>${claimTagHTML(w.claimed_by)}</div>
          <div class="ops">
            <button data-action="claim-wish" data-id="${w.id}" class="${w.claimed_by ? 'on' : ''}" title="${w.claimed_by ? '取消认领' : '我来实现这个愿望'}">${icon('i-heart')}</button>
            <button data-action="lightup-wish" data-id="${w.id}" title="点亮这座城市">${icon('i-sparkle')}</button>
            <button data-action="delete-wish" data-id="${w.id}" title="删除">${icon('i-trash')}</button>
          </div>
        </div>`).join('')}</div>` : `<div class="card" style="padding:18px;color:var(--muted);font-size:12.5px">还没有想去的地方，点右上角添加一个吧～</div>`}
      ${doneCities.length ? `<div class="wish-city-grid" style="margin-top:10px">${doneCities.map((w) => `
        <div class="card wish-city-card done">
          <svg class="h-ic" viewBox="0 0 24 24"><path d="${HEART}"/></svg>
          <div class="info"><b>${esc(w.title)}</b><small>${w.done_date ? esc(formatCN(w.done_date)) + ' 点亮' : '已点亮'}</small>${claimTagHTML(w.claimed_by)}</div>
          <div class="ops"><button data-action="delete-wish" data-id="${w.id}" title="删除">${icon('i-trash')}</button></div>
        </div>`).join('')}</div>` : ''}
    </div>
    <div class="wish-section">
      <h2 class="serif">想一起做的事 <small>${todos.filter((t) => t.done).length} / ${todos.length} 已完成${pendingTodos.filter((t) => (t.claimed_by || '').trim()).length ? ` · ${pendingTodos.filter((t) => (t.claimed_by || '').trim()).length} 个已认领` : ''}</small></h2>
      <div class="todo-list">
        ${todos.map((t) => `
          <div class="todo-item ${t.done ? 'done' : ''} ${t.claimed_by ? 'claimed' : ''}">
            <button class="hb" data-action="toggle-todo" data-id="${t.id}" data-done="${t.done ? '0' : '1'}" title="完成">
              <svg viewBox="0 0 24 24"><path d="${HEART}"/></svg>
            </button>
            <span>${esc(t.title)}</span>
            ${t.done ? '' : `<button class="chip claim-chip ${t.claimed_by ? 'on' : ''}" data-action="claim-wish" data-id="${t.id}" title="${t.claimed_by ? '点一下可以取消认领' : '认领这个愿望，由你来实现'}">${icon('i-heart')}${t.claimed_by ? `${esc(t.claimed_by)} 已认领` : '我来实现'}</button>`}
            <button class="del" data-action="delete-wish" data-id="${t.id}" title="删除">${icon('i-trash')}</button>
          </div>`).join('')}
      </div>
      <form id="todo-form" class="todo-add" data-form="todo-form">
        <input class="input" name="title" placeholder="还想和 TA 一起做什么？" maxlength="60" autocomplete="off">
        <button class="btn btn-soft" type="submit">${icon('i-plus')}加入清单</button>
      </form>
    </div>
  </div>`;
}

/* ── notes ── */
function viewNotes() {
  const q = currentQuote();
  const s = state.settings;
  const f = ui.noteFilter || 'all';
  const openCount = state.notes.filter((n) => !(n.reply || '').trim() && !n.pending).length;
  const repliedCount = state.notes.filter((n) => !!(n.reply || '').trim()).length;
  const notes = state.notes.filter((n) => (f === 'open' ? !(n.reply || '').trim() && !n.pending : (f === 'replied' ? !!(n.reply || '').trim() : true)));
  return `
  <div class="page-head">
    <div><h1>情话<span class="rose">与悄悄话</span></h1><div class="sub">有些话，写下来就不会被忘记；有些悄悄话，记得回一封</div></div>
  </div>
  <div class="scroll-area">
    <div class="card quote-feature" style="margin-bottom:14px">
      <div class="qh">${heartSvg('')}</div>
      <div class="qt"><div class="txt">${esc(q[0])}</div><div class="sig">— ${esc(q[1])} · 今日情话</div></div>
      <button class="btn btn-outline btn-sm" data-action="quote-next">${icon('i-refresh')}换一句</button>
    </div>
    <form id="note-form" class="card note-composer" data-form="note-form" style="margin-bottom:16px">
      <div class="row">
        <select class="select" name="author">
          <option value="${esc(s.recipient)}">${esc(s.recipient)} 写的</option>
          <option value="${esc(s.sender)}">${esc(s.sender)} 写的</option>
        </select>
        <select class="select grow" name="city_id">
          <option value="">不关联城市</option>
          ${state.cities.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join('')}
        </select>
      </div>
      <textarea class="textarea" name="text" placeholder="写一句想对 TA 说的话……" maxlength="300"></textarea>
      <div style="display:flex;justify-content:flex-end"><button class="btn btn-primary" type="submit">${icon('i-mail')}贴到情话墙</button></div>
    </form>
    ${state.notes.length ? `<div class="note-filter">
      <button class="chip ${f === 'all' ? 'active' : ''}" data-action="note-filter" data-filter="all">全部 ${state.notes.length}</button>
      <button class="chip ${f === 'open' ? 'active' : ''}" data-action="note-filter" data-filter="open">等回信 ${openCount}</button>
      <button class="chip ${f === 'replied' ? 'active' : ''}" data-action="note-filter" data-filter="replied">有回信 ${repliedCount}</button>
      ${openCount ? `<span class="note-filter-hint">${heartSvg('')}还有 ${openCount} 条悄悄话在等一封回信</span>` : ''}
    </div>` : ''}
    ${notes.length ? `<div class="notes-wall">${notes.map((n) => `
      <div class="note-card ${n.pending ? 'pending' : ''} ${n.reply ? 'replied' : ''}">
        ${n.pending ? '' : `<button class="del" data-action="delete-note" data-id="${n.id}" title="删除">${icon('i-trash')}</button>`}
        <div class="nt">${esc(n.text)}</div>
        ${n.reply ? `<div class="note-reply">
          <div class="nr-head"><i class="av ${avatarClass(n.reply_by)}">${esc(initial(n.reply_by))}</i><b>${esc(n.reply_by || 'TA')} 的回信</b>${n.reply_at ? `<small>${esc(formatCN((n.reply_at || '').slice(0, 10)))}</small>` : ''}</div>
          <p>${esc(n.reply)}</p>
        </div>` : ''}
        <div class="nf">
          <div class="av ${avatarClass(n.author)}">${esc(initial(n.author))}</div>
          <span>${esc(n.author || '匿名')}</span>
          <span>${esc(formatCN(n.date))}</span>
          ${n.city_name ? `<span class="city">${esc(n.city_name)}</span>` : ''}
          ${n.pending ? '<span class="pending-tag">待上传</span>' : ''}
        </div>
        ${n.pending ? '' : `<div class="note-acts"><button class="chip reply-btn" data-action="reply-note" data-id="${n.id}">${icon('i-mail')}${n.reply ? '改回信' : '回一封悄悄话'}</button></div>`}
      </div>`).join('')}</div>` : (state.notes.length ? `<div class="album-empty">这里还没有${f === 'open' ? '等回信的' : '有回信的'}悄悄话～</div>` : `<div class="album-empty">还没有情话，写下第一句吧～</div>`)}
  </div>`;
}

/* ── duet (v1.9 two-person interaction) ── */
function boxRoundHTML(r, idx) {
  const me = boxMe(), other = otherPerson(me);
  const q = dailyQuestion(r.qid), theme = questionTheme(q);
  const by = {};
  for (const a of (r.answers || [])) by[a.author] = a;
  const mine = by[me], theirs = by[other];
  const both = !!mine && !!theirs;
  const open = !both && (idx === 0 || ui.boxOpen === r.uid);
  let body = '';
  if (both) {
    body = `<div class="daily-answers">
        <div class="ans-bubble"><div class="av ${avatarClass(me)}">${esc(initial(me))}</div><div class="ab-body"><b>${esc(me)}</b><p>${esc(mine.text)}</p></div></div>
        <div class="ans-bubble"><div class="av ${avatarClass(other)}">${esc(initial(other))}</div><div class="ab-body"><b>${esc(other)}</b><p>${esc(theirs.text)}</p></div></div>
      </div>
      <div class="box-foot"><span class="daily-done">${heartSvg('')}两个人都答完啦，看看你们有多默契</span></div>`;
  } else if (mine) {
    body = `<div class="daily-answers one">
        <div class="ans-bubble"><div class="av ${avatarClass(me)}">${esc(initial(me))}</div><div class="ab-body"><b>${esc(me)}</b><p>${esc(mine.text)}</p></div></div>
        <div class="ans-locked"><div class="av ${avatarClass(other)}">${esc(initial(other))}</div><div><b>${esc(other)} 还没回答</b><small>等 TA 写下答案，就会在这里一起揭晓～</small></div></div>
      </div>
      <div class="box-foot"><button class="chip" type="button" data-action="box-me" data-author="${esc(other)}">换 ${esc(other)} 来回答</button></div>`;
  } else if (open) {
    body = `<div class="daily-who"><span>我是</span>
        ${[state.settings.recipient, state.settings.sender].map((n) => `<button type="button" class="chip ${me === n ? 'active' : ''}" data-action="box-me" data-author="${esc(n)}">${esc(n)}</button>`).join('')}
        ${theirs ? '<span class="box-tease">TA 已经答完啦，就等你</span>' : ''}
      </div>
      <form class="daily-form" data-form="box-form" data-round="${esc(r.uid)}">
        <input type="hidden" name="author" value="${esc(me)}">
        <textarea class="textarea" name="text" maxlength="300" placeholder="先别偷看 TA 的答案，写下你自己的……"></textarea>
        <div class="daily-submit"><span class="hint">${theirs ? '提交后就能看到 TA 的答案啦' : '两个人都答完，答案才会一起揭晓'}</span><button class="btn btn-primary btn-sm" type="submit">${icon('i-check')}封存我的答案</button></div>
      </form>`;
  } else {
    body = `<div class="box-foot"><span class="hint">${theirs ? `${esc(other)} 已经答完啦，等你来揭晓` : '这一题还没回答'}</span><button class="btn btn-soft btn-sm" data-action="box-open" data-uid="${esc(r.uid)}">${icon('i-mail')}我来回答</button></div>`;
  }
  return `<div class="box-round ${both ? 'done' : 'open'} ${idx === 0 ? 'latest' : ''}">
    <div class="box-head">
      <span class="box-tag">${idx === 0 ? '最新一题' : '往期盲盒'}</span>
      <span class="box-theme">${esc(theme)}</span>
      <span class="box-date">${esc(formatCN(r.date))}</span>
      <button class="del" data-action="delete-box" data-id="${r.id}" title="删除这一题">${icon('i-trash')}</button>
    </div>
    <div class="daily-q box-q">${esc(q)}</div>
    ${body}
  </div>`;
}
function askCardHTML(a) {
  const other = otherPerson(a.asker);
  const answered = !!(a.answer || '').trim();
  const canEdit = answered && a.answer_by === other;
  return `
  <div class="ask-card ${answered ? 'answered' : 'open'}">
    <div class="ask-row ask-q">
      <div class="av ${avatarClass(a.asker)}">${esc(initial(a.asker))}</div>
      <div class="ask-body">
        <b>${esc(a.asker || 'TA')} 问</b>
        <p>${esc(a.text)}</p>
      </div>
      <button class="del" data-action="delete-ask" data-id="${a.id}" title="删除这道题">${icon('i-trash')}</button>
    </div>
    ${answered ? `
      <div class="ask-row ask-a">
        <div class="av ${avatarClass(a.answer_by)}">${esc(initial(a.answer_by))}</div>
        <div class="ask-body">
          <b>${esc(a.answer_by || 'TA')} 答</b>
          <p>${esc(a.answer)}</p>
          <small>${esc(a.answered_at ? formatCN(a.answered_at.slice(0, 10)) : '')}</small>
        </div>
        ${canEdit ? `<button class="chip ask-edit" data-action="answer-ask" data-id="${a.id}">${icon('i-edit')}改答案</button>` : ''}
      </div>` : `
      <div class="ask-row ask-wait">
        <span class="ask-wait-t">等 ${esc(other)} 来回答</span>
        <button class="btn btn-soft btn-sm" data-action="answer-ask" data-id="${a.id}">${icon('i-mail')}我来回答</button>
      </div>`}
  </div>`;
}
function viewDuet() {
  const s = state.settings;
  const asks = state.asks || [];
  const pendingAsks = asks.filter((a) => !(a.answer || '').trim()).length;
  const rounds = ((state.box && state.box.rounds) || []).slice(0, 8);
  const openNotes = state.notes.filter((n) => !(n.reply || '').trim() && !n.pending).length;
  const defAsker = s.devicePerson === 'sender' ? s.sender : s.recipient;
  return `
  <div class="page-head">
    <div><h1>两个人的<span class="rose">互动</span></h1><div class="sub">互相出题、抽个盲盒，都答完才揭晓对方的答案</div></div>
    <div class="actions">
      <button class="btn btn-outline btn-sm" data-action="nav" data-view="notes">${icon('i-mail')}去回悄悄话${openNotes ? ` (${openNotes})` : ''}</button>
    </div>
  </div>
  <div class="scroll-area duet-grid">
    <section class="card duet-card">
      <div class="duet-head">
        <div class="daily-title">${icon('i-gift')}<span>问答盲盒</span><small>从题库里随机抽一题，两个人都答完才一起揭晓</small></div>
        <button class="btn btn-primary btn-sm" data-action="box-draw">${icon('i-refresh')}${rounds.length ? '再抽一题' : '抽一题'}</button>
      </div>
      ${rounds.length ? `<div class="box-list">${rounds.map((r, i) => boxRoundHTML(r, i)).join('')}</div>`
        : `<div class="duet-empty">还没有抽过盲盒。点右上角「抽一题」，看看今天你们会聊到什么～</div>`}
    </section>
    <section class="card duet-card">
      <div class="duet-head">
        <div class="daily-title">${icon('i-mail')}<span>互相出题</span><small>写一道想问 TA 的问题，等 TA 来回答</small></div>
        <span class="daily-badge">${pendingAsks ? `${pendingAsks} 题等回答` : (asks.length ? '都答完啦' : '还没有题目')}</span>
      </div>
      <form class="daily-form ask-form" data-form="ask-form">
        <div class="daily-who">
          <span>出题人</span>
          <select class="select ask-who" name="asker">
            <option value="${esc(s.recipient)}" ${defAsker === s.recipient ? 'selected' : ''}>${esc(s.recipient)}</option>
            <option value="${esc(s.sender)}" ${defAsker === s.sender ? 'selected' : ''}>${esc(s.sender)}</option>
          </select>
        </div>
        <textarea class="textarea" name="text" maxlength="120" placeholder="比如：如果只能带我再去一个地方，你会选哪里？"></textarea>
        <div class="daily-submit"><span class="hint">最多 120 字，出题后等 TA 来回答</span><button class="btn btn-primary btn-sm" type="submit">${icon('i-plus')}出题给 TA</button></div>
      </form>
      ${asks.length ? `<div class="ask-list">${asks.map(askCardHTML).join('')}</div>` : `<div class="duet-empty">还没有互相出过题，写下第一道吧～</div>`}
    </section>
  </div>`;
}

/* ── home / pet ── */
function petSvg(level) {
  return `
  <svg class="pet-svg" viewBox="0 0 200 200" aria-hidden="true">
    <ellipse cx="100" cy="188" rx="62" ry="9" fill="rgba(120,50,70,.12)"/>
    <g class="cat-body">
      <path class="tail" d="M58 170 C30 164 20 136 38 122 C48 114 60 122 54 132 C46 144 52 156 66 158" fill="none" stroke="#F3B98F" stroke-width="11" stroke-linecap="round"/>
      <ellipse cx="100" cy="152" rx="46" ry="36" fill="#FFE3C8"/>
      <path d="M64 92 L58 58 L90 78 Z" fill="#FFE3C8" stroke="#F3B98F" stroke-width="3" stroke-linejoin="round"/>
      <path d="M136 92 L142 58 L110 78 Z" fill="#FFE3C8" stroke="#F3B98F" stroke-width="3" stroke-linejoin="round"/>
      <path d="M66 84 L63 66 L80 78 Z" fill="#FFB3C6"/>
      <path d="M134 84 L137 66 L120 78 Z" fill="#FFB3C6"/>
      <ellipse cx="100" cy="106" rx="44" ry="38" fill="#FFEBD8" stroke="#F3B98F" stroke-width="3"/>
      <ellipse class="eye" cx="83" cy="104" rx="5" ry="6.5" fill="#4A2A1E"/>
      <ellipse class="eye" cx="117" cy="104" rx="5" ry="6.5" fill="#4A2A1E"/>
      <circle cx="85" cy="102" r="1.7" fill="#fff"/><circle cx="119" cy="102" r="1.7" fill="#fff"/>
      <ellipse cx="71" cy="118" rx="7" ry="4.5" fill="#FFB3C6" opacity=".65"/>
      <ellipse cx="129" cy="118" rx="7" ry="4.5" fill="#FFB3C6" opacity=".65"/>
      <path d="M100 114 l-4.5 3.5 4.5 3.5 4.5-3.5z" fill="#F0507A"/>
      <path d="M100 121 q-4 5 -8 2 M100 121 q4 5 8 2" fill="none" stroke="#4A2A1E" stroke-width="2" stroke-linecap="round"/>
      <path d="M60 110 L46 106 M60 117 L46 118 M140 110 L154 106 M140 117 L154 118" stroke="#D9A48C" stroke-width="2" stroke-linecap="round" fill="none"/>
      <path d="M70 140 Q100 152 130 140" fill="none" stroke="#F0507A" stroke-width="5" stroke-linecap="round"/>
      <circle cx="100" cy="148" r="5" fill="#F2C14E" stroke="#D9A441" stroke-width="1.5"/>
      <ellipse cx="80" cy="184" rx="12" ry="7" fill="#FFEBD8" stroke="#F3B98F" stroke-width="2.5"/>
      <ellipse cx="120" cy="184" rx="12" ry="7" fill="#FFEBD8" stroke="#F3B98F" stroke-width="2.5"/>
    </g>
    ${level >= 2 ? `<g transform="translate(136 58) rotate(18)"><path d="M0 0 L-16 -10 L-16 10 Z" fill="#F0507A"/><path d="M0 0 L16 -10 L16 10 Z" fill="#F0507A"/><circle cx="0" cy="0" r="5" fill="#FF9DB8"/></g>` : ''}
    ${level >= 4 ? `<g transform="translate(100 46)"><path d="M-20 8 L-20 -10 L-8 -2 L0 -14 L8 -2 L20 -10 L20 8 Z" fill="#F2C14E" stroke="#D9A441" stroke-width="2" stroke-linejoin="round"/></g>` : ''}
  </svg>`;
}
function viewHome() {
  const pet = state.pet;
  const s = state.settings;
  const sign = currentSign();
  const bubble = ui.petMsg || `今天是和${esc(s.recipient)}、${esc(s.sender)}在一起的一天呀`;
  const remain = pet.nextNeed != null ? Math.max(0, pet.nextNeed - pet.cityCount) : 0;
  return `
  <div class="page-head">
    <div><h1>我们的<span class="rose">小窝</span></h1><div class="sub">一起养一只小猫，把日子过得软乎乎的</div></div>
  </div>
  <div class="home-grid">
    <div class="card pet-card">
      <div class="room-bg"></div>
      <div class="pet-top">
        <span class="tag">Lv.${pet.level} · ${esc(pet.levelName)}</span>
        <span class="tag gold">${esc(pet.name)} 的开心值 ${pet.happiness}%</span>
      </div>
      <div class="pet-stage">
        <div class="pet-bubble" id="pet-bubble">${bubble}</div>
        ${petSvg(pet.level)}
        <div class="pet-name serif">${esc(pet.name)}<small>已经陪你点亮了 ${pet.cityCount} 座城市</small></div>
      </div>
      <div class="pet-progress">
        <div class="bar"><i style="width:${Math.max(8, Math.round(pet.cityCount / Math.max(1, pet.nextNeed || pet.cityCount || 1) * 100))}%"></i></div>
        <div class="cap"><span>${pet.nextNeed != null ? `再点亮 ${remain} 座城，${esc(pet.name)}就长大啦` : '已经是最高等级啦，真棒'}</span><span>被摸过 ${pet.pats} 次</span></div>
      </div>
      <div class="pet-actions">
        <button class="btn btn-primary" data-action="pet-pat">${heartSvg('')}摸摸它</button>
        <button class="btn btn-outline" data-action="pet-feed">${icon('i-gift')}喂好吃的</button>
      </div>
    </div>
    <div class="home-side">
      <div class="home-stat-grid">
        <div class="card home-stat"><b data-together-days>${togetherDays().toLocaleString('en-US')}</b><span>在一起的天数</span></div>
        <div class="card home-stat"><b>${state.stats.cities}</b><span>点亮的城市</span></div>
        <div class="card home-stat"><b>${state.stats.photos}</b><span>收藏的照片</span></div>
        <div class="card home-stat"><b>${state.notes.length}</b><span>写下的情话</span></div>
      </div>
      <div class="card home-love">
        <h3 class="serif">今日份的小窝留言</h3>
        <p>${esc(s.recipient)} &amp; ${esc(s.sender)}，你们已经一起走过 <b data-together-days>${togetherDays().toLocaleString('en-US')}</b> 天，
        点亮了 ${state.stats.cities} 座城市，走了 ${state.stats.km.toLocaleString('en-US')} 公里，收藏了 ${state.stats.photos} 张照片。</p>
        <div class="love-sign">
          <span class="tag">今日宜：${esc(sign.yi)}</span>
          <span class="tag gold">今日忌：${esc(sign.ji)}</span>
        </div>
        <div class="love-actions">
          <button class="btn btn-soft btn-sm" data-action="nav" data-view="notes">${icon('i-mail')}去写一句情话</button>
          <button class="btn btn-outline btn-sm" data-action="nav" data-view="map">${icon('i-pin')}看看我们的地图</button>
        </div>
      </div>
    </div>
  </div>`;
}

/* ── achievements ── */
function achievementsData() {
  const st = state.stats;
  const days = togetherDays();
  const doneWishes = state.wishes.filter((w) => w.done).length;
  const memos = state.cities.reduce((n, c) => n + (c.memories || []).length, 0);
  return [
    { t: '初遇之城', d: '点亮第一座城市', on: st.cities >= 1, pg: `${Math.min(st.cities, 1)}/1`, ic: 'i-pin' },
    { t: '城市收藏家', d: '点亮 5 座城市', on: st.cities >= 5, pg: `${Math.min(st.cities, 5)}/5`, ic: 'i-pin' },
    { t: '走遍四方', d: '点亮 10 座城市', on: st.cities >= 10, pg: `${Math.min(st.cities, 10)}/10`, ic: 'i-pin' },
    { t: '跨越山海', d: '红线轨迹累计 1000 公里', on: st.km >= 1000, pg: `${Math.min(st.km, 1000)}/1000 km`, ic: 'i-star' },
    { t: '照片墙', d: '收藏 20 张照片', on: st.photos >= 20, pg: `${Math.min(st.photos, 20)}/20`, ic: 'i-image' },
    { t: '旅行日记', d: '写下 10 条回忆碎片', on: memos >= 10, pg: `${Math.min(memos, 10)}/10`, ic: 'i-book' },
    { t: '相守 100 天', d: '在一起满 100 天', on: days >= 100, pg: `${Math.min(days, 100)}/100`, ic: 'i-calendar' },
    { t: '一年四季', d: '在一起满 365 天', on: days >= 365, pg: `${Math.min(days, 365)}/365`, ic: 'i-calendar' },
    { t: '520 天', d: '在一起满 520 天', on: days >= 520, pg: `${Math.min(days, 520)}/520`, ic: 'i-heart' },
    { t: '1000 天', d: '在一起满 1000 天', on: days >= 1000, pg: `${Math.min(days, 1000)}/1000`, ic: 'i-heart' },
    { t: '1314 天', d: '在一起满 1314 天', on: days >= 1314, pg: `${Math.min(days, 1314)}/1314`, ic: 'i-heart' },
    { t: '许愿池', d: '许下 3 个愿望', on: state.wishes.length >= 3, pg: `${Math.min(state.wishes.length, 3)}/3`, ic: 'i-star' },
    { t: '梦想成真', d: '实现 1 个愿望', on: doneWishes >= 1, pg: `${Math.min(doneWishes, 1)}/1`, ic: 'i-sparkle' },
    { t: '情话大师', d: '在情话墙写下 5 句情话', on: state.notes.length >= 5, pg: `${Math.min(state.notes.length, 5)}/5`, ic: 'i-mail' },
  ];
}
function viewAchievements() {
  const list = achievementsData();
  const got = list.filter((x) => x.on).length;
  return `
  <div class="page-head">
    <div><h1>我们的<span class="rose">成就墙</span></h1><div class="sub">已解锁 ${got} / ${list.length} 枚徽章，继续一起收集吧</div></div>
  </div>
  <div class="scroll-area">
    <div class="badge-grid">
      ${list.map((a) => `
        <div class="card badge-card ${a.on ? 'on' : ''}">
          <div class="badge-icon">${icon(a.ic)}</div>
          <div class="badge-info"><b>${a.t}</b><small>${a.d}</small><div class="pg">${a.on ? '已解锁' : a.pg}</div></div>
        </div>`).join('')}
    </div>
  </div>`;
}

/* ── settings ── */
function fmtSyncTime(ms) {
  try {
    const d = new Date(Number(ms));
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  } catch (e) { return ''; }
}
function syncSummaryText(sm) {
  if (!sm) return '';
  const parts = [];
  if (sm.added) parts.push(`新增 ${sm.added}`);
  if (sm.updated) parts.push(`更新 ${sm.updated}`);
  if (sm.deleted) parts.push(`删除 ${sm.deleted}`);
  if (sm.merged) parts.push(`自动合并 ${sm.merged}`);
  return parts.length ? `（${parts.join('，')}）` : '（已是最新）';
}
function viewSettings() {
  const s = state.settings;
  const themes = [
    ['rose', '玫瑰奶油', ['#FFF8F3', '#F0507A', '#FFD7A1', '#3B1D2B']],
    ['peach', '蜜桃气泡', ['#FFF9F0', '#F2784B', '#FFD9A0', '#5A2E22']],
    ['dusk', '暮色玫瑰', ['#21121B', '#FF7FA3', '#F0C36B', '#2E1A26']],
    ['taro', '香芋奶紫', ['#FAF6FF', '#B47BE0', '#FFD9C8', '#3A2456']],
  ];
  return `
  <div class="page-head">
    <div><h1>设置<span class="rose">与数据</span></h1><div class="sub">你们的信息、外观主题、密码锁和备份都在这里</div></div>
  </div>
  <div class="scroll-area">
    <div class="settings-grid">
      <div class="card set-card">
        <h3>${icon('i-heart-o')}我们的资料</h3>
        <form id="profile-form" data-form="profile-form" style="display:flex;flex-direction:column;gap:10px">
          <div class="form-row">
            <div class="field"><label>她的称呼</label><input class="input" name="recipient" value="${esc(s.recipient)}" maxlength="12"></div>
            <div class="field"><label>他的称呼</label><input class="input" name="sender" value="${esc(s.sender)}" maxlength="12"></div>
          </div>
          <div class="form-row">
            <div class="field"><label>在一起的第一天</label><input class="input" type="date" name="startDate" value="${esc(s.startDate)}"></div>
            <div class="field"><label>小猫的名字</label><input class="input" name="petName" value="${esc(state.pet.name)}" maxlength="8"></div>
          </div>
          <div><button class="btn btn-primary btn-sm" type="submit">${icon('i-check')}保存资料</button></div>
        </form>
        <div class="device-who">
          <div class="field">
            <label>这台设备主要谁在用</label>
            <div class="chip-row">
              <button type="button" class="chip ${s.devicePerson === 'recipient' ? 'active' : ''}" data-action="set-device-person" data-person="recipient">${esc(s.recipient)}</button>
              <button type="button" class="chip ${s.devicePerson === 'sender' ? 'active' : ''}" data-action="set-device-person" data-person="sender">${esc(s.sender)}</button>
              <button type="button" class="chip ${!s.devicePerson ? 'active' : ''}" data-action="set-device-person" data-person="">不指定</button>
            </div>
            <div class="hint">指定后，每日一问和写情话会默认用这个身份，不用每天重选；只对本设备生效，不会同步给对方。</div>
          </div>
        </div>
      </div>

      <div class="card set-card">
        <h3>${icon('i-sparkle')}主题外观</h3>
        <div class="desc">点一下立刻换装，四套配色都是为情侣准备的小心思。</div>
        <div class="theme-row">
          ${themes.map(([id, name, dots]) => `
            <button class="theme-swatch ${s.theme === id ? 'active' : ''}" data-action="set-theme" data-theme="${id}">
              <div class="dots">${dots.map((c) => `<i style="background:${c}"></i>`).join('')}</div>
              <span>${name}</span>
            </button>`).join('')}
        </div>
      </div>

      <div class="card set-card">
        <h3>${icon('i-lock')}密码锁</h3>
        <div class="desc">打开软件时输入你们之间的数字密码。初始密码是 0427，可以改成纪念日。</div>
        <label class="switch">
          <input type="checkbox" id="pw-toggle" ${s.passwordEnabled ? 'checked' : ''}>
          <span class="track"></span><span>启动时显示密码锁</span>
        </label>
        <form id="password-form" data-form="password-form" style="display:flex;flex-direction:column;gap:10px">
          <div class="form-row">
            <div class="field"><label>新密码</label><input class="input" type="password" name="pw1" placeholder="4 - 12 位数字或字母" maxlength="12" autocomplete="off"></div>
            <div class="field"><label>再输一次</label><input class="input" type="password" name="pw2" placeholder="确认新密码" maxlength="12" autocomplete="off"></div>
          </div>
          <div><button class="btn btn-outline btn-sm" type="submit">${icon('i-check')}修改密码</button></div>
        </form>
      </div>

      <div class="card set-card">
        <h3>${icon('i-sparkle')}仪式感提醒</h3>
        <div class="desc">纪念日、相守 100 / 520 / 1000 天和周年纪念，会在提前 3 天和当天打开软件时弹出提醒，不想错过任何一个重要的日子。</div>
        <label class="switch">
          <input type="checkbox" id="reminders-toggle" ${s.remindersEnabled ? 'checked' : ''}>
          <span class="track"></span><span>打开软件时提醒我</span>
        </label>
      </div>

      <div class="card set-card">
        <h3>${icon('i-bell')}系统通知与开机自启</h3>
        <div class="desc">开启后，即使窗口最小化或躲在后面，也会在纪念日、里程碑、计划（今天/明天与开始前 30 分钟）、每日一问提醒时间以及「那年今日」（每天 8 点后，有往年今天的回忆时）弹出 Windows 系统通知；开启双人同步时，对方更新了内容也会通知你。「开机自启」会在登录 Windows 时自动打开恋爱日志。</div>
        <label class="switch"><input type="checkbox" id="notify-toggle" ${s.notifyEnabled ? 'checked' : ''}><span class="track"></span><span>开启系统通知</span></label>
        <label class="switch"><input type="checkbox" id="autostart-toggle" ${s.autoStart ? 'checked' : ''}><span class="track"></span><span>开机自动启动</span></label>
        <div class="form-row" style="align-items:flex-end">
          <div class="field"><label>每日一问提醒时间</label><input class="input" type="time" id="notify-time" value="${esc(s.notifyTime || '20:00')}"></div>
          <div class="field"><button class="btn btn-outline btn-sm" type="button" data-action="test-notify">${icon('i-bell')}发送测试通知</button></div>
        </div>
      </div>

      <div class="card set-card" id="widget-card">
        <h3>${icon('i-heart')}桌面悬浮窗</h3>
        <div class="desc">在桌面右下角显示一个置顶的小卡片：在一起第几天、下一个纪念日 / 里程碑 / 计划倒计时，还可以加上今日一问。按住卡片任意位置可以拖动（位置会记住），单击展开 / 收起今日一问，双击打开主窗口，右键可以更换配色、切换样式、隐藏或退出；v1.7 起可以自定义配色、不透明度与显示内容，v1.8 起新增竖排小卡和迷你圆形两种样式，只在本机显示，不会同步给对方。</div>
        <label class="switch"><input type="checkbox" id="widget-toggle" ${s.widgetEnabled ? 'checked' : ''}><span class="track"></span><span>显示桌面悬浮窗</span></label>
        <div class="widget-opts">
          <div class="field">
            <label>悬浮窗样式</label>
            <div class="chip-row" id="widget-shapes">
              ${[['card', '横版卡片'], ['vertical', '竖排小卡'], ['mini', '迷你圆形']].map(([id, name]) => `<button type="button" class="chip ${(s.widgetShape || 'card') === id ? 'active' : ''}" data-action="set-widget-shape" data-shape="${id}">${name}</button>`).join('')}
            </div>
          </div>
          <div class="field">
            <label>悬浮窗配色</label>
            <div class="chip-row" id="widget-themes">
              ${[['follow', '跟随主题'], ['rose', '玫瑰'], ['peach', '蜜桃'], ['dusk', '暮色'], ['taro', '香芋']].map(([id, name]) => `<button type="button" class="chip ${(s.widgetTheme || 'follow') === id ? 'active' : ''}" data-action="set-widget-theme" data-theme="${id}">${name}</button>`).join('')}
            </div>
          </div>
          <div class="field">
            <label>不透明度 <span id="widget-opacity-val">${Number(s.widgetOpacity || 96)}%</span></label>
            <input type="range" id="widget-opacity" min="40" max="100" step="5" value="${Number(s.widgetOpacity || 96)}">
          </div>
          <div class="field">
            <label>显示内容</label>
            <div class="chip-row widget-show-row">
              <label class="mini-check"><input type="checkbox" id="widget-show-days" ${s.widgetShowDays !== false ? 'checked' : ''}><span>在一起天数</span></label>
              <label class="mini-check"><input type="checkbox" id="widget-show-couple" ${s.widgetShowCouple !== false ? 'checked' : ''}><span>称呼</span></label>
              <label class="mini-check"><input type="checkbox" id="widget-show-note" ${s.widgetShowNote !== false ? 'checked' : ''}><span>纪念日 / 计划倒数</span></label>
              <label class="mini-check"><input type="checkbox" id="widget-show-daily" ${s.widgetShowDaily ? 'checked' : ''}><span>今日一问</span></label>
            </div>
          </div>
        </div>
      </div>

      <div class="card set-card">
        <h3>${icon('i-refresh')}双人同步</h3>
        <div class="desc">两台电脑都装上恋爱日志，选择同一种同步方式——<b>同步文件夹</b>（OneDrive、坚果云、iCloud 等云盘客户端同步的文件夹，或同一个 U 盘），或 <b>WebDAV 直连</b>（不用装云盘客户端，直接连坚果云 / Nextcloud 等支持 WebDAV 的网盘）——每天打开就会自动合并：新增的城市、照片、计划、每日一问、心愿和便签都会同步，删除也会同步；两边改了同一条时，如果都在上次同步后改过，会保留两边版本并提示你处理冲突（不再悄悄覆盖）。主题、密码、通知设置只保存在各自设备上。</div>
        <label class="switch"><input type="checkbox" id="sync-toggle" ${s.syncEnabled ? 'checked' : ''}><span class="track"></span><span>开启自动同步（文件夹约每 20 秒、WebDAV 约每 30 秒检查一次）</span></label>
        <div class="field"><label>这台设备的名字</label><input class="input" id="sync-device-name" value="${esc(s.syncDeviceName || '')}" maxlength="20" placeholder="例如：我的笔记本 / 他的台式机"></div>
        <div class="field">
          <label>同步方式</label>
          <div class="chip-row sync-mode-row">
            <button type="button" class="chip ${s.syncMode !== 'webdav' ? 'active' : ''}" data-action="set-sync-mode" data-mode="folder">${icon('i-folder')}同步文件夹</button>
            <button type="button" class="chip ${s.syncMode === 'webdav' ? 'active' : ''}" data-action="set-sync-mode" data-mode="webdav">${icon('i-refresh')}WebDAV 直连</button>
          </div>
        </div>
        ${s.syncMode === 'webdav' ? `
        <div class="webdav-fields">
          <div class="field"><label>WebDAV 服务器地址</label><input class="input" id="webdav-url" value="${esc(s.webdavUrl || '')}" placeholder="例如 https://dav.jianguoyun.com/dav/" spellcheck="false"></div>
          <div class="form-row">
            <div class="field"><label>账号（邮箱 / 用户名）</label><input class="input" id="webdav-user" value="${esc(s.webdavUser || '')}" placeholder="name@example.com" spellcheck="false" autocomplete="off"></div>
            <div class="field"><label>应用密码</label><input class="input" type="password" id="webdav-pass" value="" placeholder="${s.webdavPassSet ? '已保存，留空则不修改' : '第三方应用密码'}" autocomplete="off"></div>
          </div>
          <div class="form-row" style="align-items:flex-end">
            <div class="field"><label>远程目录</label><input class="input" id="webdav-dir" value="${esc(s.webdavDir || '恋爱日志')}" placeholder="恋爱日志" spellcheck="false"></div>
            <div class="field"><button class="btn btn-outline btn-sm" type="button" data-action="webdav-test">${icon('i-check')}保存并测试连接</button></div>
          </div>
          <label class="switch"><input type="checkbox" id="webdav-insecure" ${s.webdavInsecure ? 'checked' : ''}><span class="track"></span><span>允许自签名 / 不受信任的 HTTPS 证书（仅用于自建 NAS，会跳过证书校验）</span></label>
          <div class="hint">坚果云：在网页端「安全选项 → 第三方应用管理」添加应用并生成应用密码，地址填 https://dav.jianguoyun.com/dav/ 。Nextcloud / 群晖等填自己的 WebDAV 地址即可；两台电脑填同一个服务器与远程目录。</div>
        </div>` : `
        <div class="field">
          <label>同步文件夹</label>
          <div class="sync-dir-row">
            <input class="input" id="sync-dir" value="${esc(s.syncDir || '')}" placeholder="例如 D:\\OneDrive\\我们的恋爱日志" spellcheck="false">
            <button class="btn btn-outline btn-sm" type="button" data-action="sync-browse">${icon('i-folder')}选择</button>
          </div>
          <div class="hint">两台电脑要选同一个（云盘会自动同步的那个）文件夹。</div>
        </div>`}
        ${(() => {
          const e = (state.sync && state.sync.e2ee) || {};
          if (e.encrypted && !e.unlocked) {
            return `<div class="e2ee-box locked" id="e2ee-box">
              <div class="e2ee-head">${icon('i-lock')}<b>端到端加密已开启</b><span class="e2ee-badge">需要口令</span></div>
              <div class="hint">这个同步位置已经加密，输入你们约定的同步口令后本机才能解密并同步。</div>
              <div class="sync-dir-row">
                <input class="input" type="password" id="e2ee-pass" placeholder="输入同步口令" autocomplete="off">
                <button class="btn btn-primary btn-sm" type="button" data-action="e2ee-unlock">${icon('i-lock')}解锁同步</button>
              </div>
            </div>`;
          }
          if (e.encrypted && e.unlocked) {
            return `<div class="e2ee-box on" id="e2ee-box">
              <div class="e2ee-head">${icon('i-lock')}<b>端到端加密已开启</b><span class="e2ee-badge ok">已解锁</span></div>
              <div class="hint">同步位置里的快照与照片都用 AES-256-GCM 加密保存，云盘或 WebDAV 服务商只能看到密文；口令只保存在你们各自的电脑上。</div>
              <div class="data-actions"><button class="btn btn-outline btn-sm" type="button" data-action="e2ee-disable">${icon('i-lock')}关闭加密</button></div>
            </div>`;
          }
          return `<div class="e2ee-box" id="e2ee-box">
            <div class="e2ee-head">${icon('i-lock')}<b>端到端加密</b><span class="e2ee-badge">未开启</span></div>
            <div class="hint">开启后，同步位置里的快照和照片都会先用你们的同步口令加密（AES-256-GCM）再上传。两台电脑要设置同一个口令（至少 6 位）；口令只保存在本机，忘记了就无法解密同步内容，请务必记牢。</div>
            <div class="sync-dir-row">
              <input class="input" type="password" id="e2ee-pass" placeholder="设置同步口令（至少 6 位）" autocomplete="off">
              <button class="btn btn-primary btn-sm" type="button" data-action="e2ee-enable">${icon('i-lock')}开启加密</button>
            </div>
          </div>`;
        })()}
        <div class="data-actions">
          <button class="btn btn-primary btn-sm" type="button" data-action="sync-now">${icon('i-refresh')}立即同步</button>
          <button class="btn btn-outline btn-sm" type="button" data-action="open-conflicts">${icon('i-flag')}同步冲突${state.conflictCount ? `（${state.conflictCount}）` : ''}</button>
          <button class="btn btn-soft btn-sm" type="button" data-action="open-sync-diag">${icon('i-search')}同步诊断</button>
        </div>
        <div class="sync-status">
          ${state.sync && state.sync.lastSyncAt
            ? `<div>上次同步：${esc(state.sync.lastSyncAt)}${syncSummaryText(state.sync.summary)}</div>`
            : '<div>还没有同步过。</div>'}
          ${state.sync && state.sync.peers && state.sync.peers.length
            ? state.sync.peers.map((p) => `<div class="sync-peer">${icon('i-check')}已发现另一台设备：${esc(p.deviceName || '未命名设备')}${p.exportedAt ? `（${esc(fmtSyncTime(p.exportedAt))}）` : ''}</div>`).join('')
            : '<div class="sync-peer muted">还没有发现另一台设备——两台电脑都设置好同一个同步位置并同步一次后，这里会显示对方。</div>'}
          ${(state.sync && state.sync.e2ee && state.sync.e2ee.encrypted)
            ? '<div class="hint">当前同步已加密：内容在云端只以密文保存，照片同样加密。</div>'
            : '<div class="hint">同步位置里的内容没有加密，可以在上面开启端到端加密；也请使用只有你们两人能访问的私有云盘 / WebDAV 账号。</div>'}
        </div>
        <div class="cloud-box" id="cloud-box">
          <div class="e2ee-head">${icon('i-folder')}<b>云端备份</b><span class="e2ee-badge ${s.cloudBackupEnabled ? 'ok' : ''}">${s.cloudBackupEnabled ? '已开启' : '未开启'}</span></div>
          <label class="switch"><input type="checkbox" id="cloud-backup-toggle" ${s.cloudBackupEnabled ? 'checked' : ''}><span class="track"></span><span>每天自动备份一份完整备份到同步位置（保留最近 7 份）</span></label>
          <div class="hint">备份文件放在同步位置的 backups/ 文件夹里，换电脑或误删时可以整份恢复；开启了端到端加密时，备份也会先加密成 .zip.enc 再上传。${s.cloudBackupLastAt ? `<br>上次云端备份：${esc(s.cloudBackupLastAt)}${s.cloudBackupLastName ? `（${esc(s.cloudBackupLastName)}）` : ''}` : ''}</div>
          <div class="data-actions">
            <button class="btn btn-outline btn-sm" type="button" data-action="cloud-backup-now">${icon('i-upload')}立即备份到云端</button>
            <button class="btn btn-soft btn-sm" type="button" data-action="open-cloud-restore">${icon('i-download')}从云端备份恢复</button>
          </div>
        </div>
      </div>

      <div class="card set-card">
        <h3>${icon('i-image')}手机访问（同一 Wi-Fi）</h3>
        <div class="desc">开启后，手机连接同一个 Wi-Fi，用浏览器打开下面的地址，输入密码锁即可查看回忆、点亮城市、写每日一问。电脑需要保持开机并运行恋爱日志；为了安全，手机访问前必须先在电脑上开启密码锁。</div>
        <label class="switch"><input type="checkbox" id="lan-toggle" ${s.lanEnabled ? 'checked' : ''}><span class="track"></span><span>允许手机在局域网访问</span></label>
        ${state.lan && state.lan.enabled
          ? (state.lan.urls && state.lan.urls.length
              ? state.lan.urls.map((u) => `<button class="lan-url path-box" type="button" data-action="copy-lan" data-url="${esc(u)}" title="点击复制">${esc(u)}</button>`).join('')
                + `<div class="lan-qr-wrap"><img class="lan-qr" src="/api/lan/qr?t=${Date.now()}" alt="手机扫码访问"><div class="lan-qr-tip">手机连接同一个 Wi-Fi，用相机或微信扫一扫<br>就能直接打开恋爱日志（也可添加到主屏幕）</div></div>`
              : '<div class="path-box">已开启，但没有找到局域网地址（请检查 Wi-Fi 连接）</div>')
          : '<div class="path-box">未开启。开启后会在这里显示手机访问地址与二维码，例如 http://192.168.1.8:8797/</div>'}
        <div class="hint">首次开启时 Windows 防火墙可能会询问，请选择「允许访问」。手机端使用与电脑相同的密码锁，建议使用 4 位以上密码；手机浏览器菜单里选「添加到主屏幕」可以像 App 一样打开。</div>
      </div>

      <div class="card set-card">
        <h3>${icon('i-folder')}数据与备份</h3>
        <div class="desc">所有照片和回忆只保存在这台电脑上。软件每天首次打开会自动备份一份到 backups/auto（保留最近 ${(state.backup && state.backup.autoKeep) || 7} 份）；换电脑时导出备份，在新电脑导入即可。${state.backup && state.backup.lastBackupAt ? `<br>上次备份：${esc(state.backup.lastBackupAt)}` : ''}</div>
        <div class="data-actions">
          <button class="btn btn-primary btn-sm" data-action="export-backup">${icon('i-download')}导出完整备份</button>
          <button class="btn btn-outline btn-sm" data-action="import-backup">${icon('i-upload')}导入备份</button>
          <button class="btn btn-soft btn-sm" data-action="make-poster">${icon('i-image')}生成足迹海报</button>
          <button class="btn btn-soft btn-sm" data-action="open-book">${icon('i-book')}生成回忆书</button>
          <button class="btn btn-soft btn-sm" data-action="open-folder" data-target="data">${icon('i-folder')}打开数据文件夹</button>
        </div>
        <input type="file" id="import-input" accept=".zip" hidden>
        <div class="path-box">${esc(state.dataDir)}</div>
      </div>

      <div class="card set-card">
        <h3>${icon('i-trash')}回收站与照片隐私</h3>
        <div class="desc">删除的回忆卡、单张照片和手动回忆碎片会先放进回收站，可以随时恢复（恢复后会同步给对方）；彻底删除或清空后才会真正删掉。新上传的照片会自动压缩到最长边 2560 像素，并去掉 EXIF / GPS 等拍摄信息；旧版本保存的照片可以点下面的按钮清理定位信息。</div>
        <div class="data-actions">
          <button class="btn btn-outline btn-sm" type="button" data-action="open-trash">${icon('i-trash')}打开回收站${state.trashCount ? `（${state.trashCount}）` : ''}</button>
          <button class="btn btn-soft btn-sm" type="button" data-action="strip-exif">${icon('i-lock')}清理照片定位信息</button>
        </div>
      </div>

      <div class="card set-card">
        <h3>${icon('i-close')}窗口与退出</h3>
        <div class="desc">窗口完全无边框、四角圆润，没有标题栏：右上角是最小化、最大化 / 还原和关闭按钮；按住顶部空白区域可以拖动窗口，拖动窗口边缘可以调整大小；也可以按 Alt+F4 或点下面的按钮退出软件。</div>
        <div class="data-actions">
          <button class="btn btn-outline btn-sm" data-action="quit-app" type="button">${icon('i-close')}退出恋爱日志</button>
        </div>
      </div>

      <div class="card set-card" style="grid-column:1/-1">
        <h3>${icon('i-heart')}关于恋爱日志</h3>
        <div class="about-box">
          <div class="ver">${icon('i-heart')}恋爱日志 · v${esc(state.version)}</div>
          <div>本地优先的情侣纪念桌面软件：首页「今天」概览、每日一问、计划日历、年度回顾、真实全球地图与城市回忆卡、照片、纪念日倒数与提醒、心愿清单（完成自动记入回忆）、情话墙、小窝小猫和成就墙。不注册、不上传，数据只保存在你自己的电脑上；v1.2 起支持两台电脑通过私有云盘同步文件夹双向合并，以及同一 Wi-Fi 下用手机浏览器访问；v1.3 起支持计划到点提醒与「这台设备主要谁在用」的设备身份；v1.4 起新增桌面悬浮窗、回收站、照片去定位信息与搜索补全；v1.5 起支持端到端加密同步、WebDAV 直连同步与可打印的回忆书（HTML / PDF）；v1.6 起支持同步冲突手动合并、同步诊断、云端自动备份、农历纪念日、手机扫码访问与每日一问答档案馆；v1.7 起回忆书升级为 2.0（可点击目录、城市索引、三种配色与「我们的问答」章节）、桌面悬浮窗可自定义配色 / 不透明度 / 显示内容、手机端可离线查看上次的数据，并且两台电脑改的是同一条的不同字段时会自动合并；v1.8 起年度回顾升级为可分享的年度报告（写下的字、最长连续问答、月度足迹与 1080×1920 年度报告长图）、回忆书新增横向杂志 / 双栏图文版式与自定义封面标题和献词、悬浮窗新增竖排小卡与迷你圆形样式并支持单击展开今日一问、手机端离线时也能先写每日一问 / 情话 / 添加照片，联网后自动上传并合并。</div>
          <div>地图底图：全球国家边界来自 Natural Earth（公有领域），中国省 / 地级 / 区县边界来自高德 DataV.GeoAtlas（审图号 GS(2024)0650号），国外州 / 省与区县边界来自 GADM 4.1（仅限非商业个人使用）；城市坐标采用真实经纬度（GCJ-02），个人坐标只保存在本机。</div>
        </div>
      </div>
    </div>
  </div>`;
}

/* ───────────── modals ───────────── */
let modalOpenedAt = 0;
function openModal(html, narrow = false) {
  modalOpenedAt = performance.now();
  $('#modal-root').innerHTML = `<div class="modal-backdrop" data-action="modal-backdrop"><div class="modal ${narrow ? 'narrow' : ''}" role="dialog" aria-modal="true">${html}</div></div>`;
  enhanceA11y($('#modal-root'));
}
function closeModal() {
  $('#modal-root').innerHTML = '';
  modal = null;
}
function closeConfirm(result) {
  const r = confirmResolver;
  confirmResolver = null;
  const root = $('#confirm-root');
  if (root) root.innerHTML = '';
  if (r) r(result);
}
function modalHead(title, iconName = 'i-heart') {
  return `<div class="modal-head"><h2>${icon(iconName)}${esc(title)}</h2><button class="x" data-action="modal-close" type="button" title="关闭" aria-label="关闭">${icon('i-close')}</button></div>`;
}
function enhanceA11y(root = document) {
  if (!root || !root.querySelectorAll) return;
  root.querySelectorAll('[data-action]').forEach((el) => {
    const act = el.dataset.action;
    if (act === 'modal-backdrop' || act === 'confirm-backdrop' || act === 'prime-sink') return;
    const tag = el.tagName;
    if (tag === 'BUTTON' || tag === 'A' || tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (!el.hasAttribute('role')) el.setAttribute('role', 'button');
    if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '0');
  });
  root.querySelectorAll('button[title]').forEach((b) => {
    if (!b.hasAttribute('aria-label')) b.setAttribute('aria-label', b.getAttribute('title'));
  });
}
function uiConfirm(title, text, okText = '确定', danger = false) {
  return new Promise((resolve) => {
    confirmResolver = resolve;
    const root = $('#confirm-root');
    root.innerHTML = `<div class="confirm-backdrop" data-action="confirm-backdrop"><div class="modal narrow" role="alertdialog" aria-modal="true">
      <div class="modal-head"><h2>${icon(danger ? 'i-trash' : 'i-heart')}${esc(title)}</h2></div>
      <div class="modal-body"><div style="font-size:13px;color:var(--ink-soft);line-height:1.7">${text}</div></div>
      <div class="modal-foot">
        <button class="btn btn-outline btn-sm" data-action="confirm-cancel" type="button">再想想</button>
        <button class="btn ${danger ? 'btn-danger' : 'btn-primary'} btn-sm" data-action="confirm-ok" type="button">${esc(okText)}</button>
      </div></div></div>`;
    enhanceA11y(root);
  });
}

/* ── city picker helpers ── */
function filterCities(q) {
  q = (q || '').trim().toLowerCase();
  if (!q) return citiesData.slice(0, 80);
  return citiesData.filter((c) => (c.short || '').toLowerCase().includes(q) || c.name.toLowerCase().includes(q) || c.province.toLowerCase().includes(q)).slice(0, 80);
}
function cityPickByName(name) {
  return citiesData.find((c) => c.short === name) || citiesData.find((c) => c.name === name);
}

/* ── city modal ── */
function openCityModal(opts = {}) {
  const editing = opts.id ? findCity(opts.id) : null;
  let picked = null;
  if (opts.prefill) picked = opts.prefill;
  else if (editing) picked = { name: editing.name, province: editing.province, lng: editing.lng, lat: editing.lat };
  modal = {
    type: 'city', editing, picked,
    rating: editing ? editing.rating : 5,
    pendingFiles: [],
    memories: editing ? editing.memories.map((m) => ({ date: m.date, text: m.text })) : [],
    filtered: [],
  };
  renderCityModal();
}
function renderCityModal() {
  const m = modal;
  const editing = m.editing;
  const title = editing ? `编辑「${editing.name}」的回忆` : '记录一段新回忆';
  const pickerHTML = editing
    ? `<div class="field"><label>城市</label><div class="picker-selected">${esc(editing.name)} <small>${esc(editing.province || '')}</small></div><div class="hint">城市不可更换；如果想换一座城，请删除后重新添加。</div></div>`
    : `<div class="field">
        <label>去了哪里</label>
        <div class="picker-box">
          <input class="input" id="city-search" placeholder="搜索城市名或省份，如：杭州 / 云南" autocomplete="off">
          <div class="picker-hot">${HOT_CITIES.map((n) => `<button type="button" class="chip" data-action="pick-hot" data-name="${n}">${n}</button>`).join('')}</div>
          <div id="picker-selected">${m.picked ? `<div class="picker-selected">${esc(m.picked.name)} <small>${esc(m.picked.province || '')}</small></div>` : ''}</div>
          <div class="picker-list hidden" id="picker-list"></div>
        </div>
        <div class="hint">国外地点：在地图上放大到州 / 省或区县后直接点击，就会自动填进来。</div>
      </div>`;
  const photoSection = editing
    ? `<div class="field"><label>照片（${(editing.photos || []).length} 张）</label>
        <div class="photo-edit-grid" id="edit-photo-grid">${renderEditPhotos(editing)}</div>
        <input type="file" id="edit-up-input" accept="image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif" multiple hidden>
        <div class="hint">鼠标移到照片上可以设为封面或删除；点「添加照片」可继续上传。</div>
      </div>`
    : `<div class="field"><label>照片（可多选，第一张会作为封面）</label>
        <div class="up-grid" id="up-grid">${renderUpGrid()}</div>
        <input type="file" id="up-input" accept="image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif" multiple hidden>
      </div>`;
  const html = `${modalHead(title, editing ? 'i-edit' : 'i-plus')}
    <form id="city-form" class="modal-form" data-form="city-form" style="display:flex;flex-direction:column;min-height:0;flex:1">
      <div class="modal-body">
        ${pickerHTML}
        <div class="form-row">
          <div class="field"><label>哪一天去的</label><input class="input" type="date" name="date" value="${esc(editing ? editing.date : todayStr())}" required></div>
          <div class="field"><label>心动指数</label><div class="rate-picker" id="rate-picker">${renderRatePicker()}</div></div>
        </div>
        <div class="field"><label>那天的小故事</label><textarea class="textarea" name="story" maxlength="600" placeholder="写下那天发生的事、说过的话……">${esc(editing ? editing.story : '')}</textarea></div>
        <div class="field"><label>标签</label>
          <input class="input" id="city-tags" name="tags" value="${esc(editing ? editing.tags.join(' ') : '')}" placeholder="用空格分隔，如：第一次看海 最心动">
          <div class="picker-hot">${TAG_SUGGESTIONS.map((t) => `<button type="button" class="chip" data-action="add-tag" data-tag="${esc(t)}">＋ ${esc(t)}</button>`).join('')}</div>
        </div>
        <div class="field"><label>回忆碎片（可选）</label>
          <div id="mem-rows" style="display:flex;flex-direction:column;gap:8px">${renderMemRows()}</div>
          <div><button type="button" class="btn btn-soft btn-sm" data-action="add-memory-row">${icon('i-plus')}添加一条回忆碎片</button></div>
        </div>
        ${photoSection}
      </div>
      <div class="modal-foot">
        ${editing ? `<button class="btn btn-danger btn-sm left" type="button" data-action="delete-city" data-id="${editing.id}">${icon('i-trash')}删除这段回忆</button>` : ''}
        <button class="btn btn-outline btn-sm" data-action="modal-close" type="button">取消</button>
        <button class="btn btn-primary btn-sm" type="submit">${icon('i-heart')}${editing ? '保存修改' : '收藏这段回忆'}</button>
      </div>
    </form>`;
  openModal(html);
}
function renderRatePicker() {
  return [1, 2, 3, 4, 5].map((i) => `
    <button type="button" data-action="modal-rate" data-rating="${i}" title="${i} 颗心">
      <svg viewBox="0 0 24 24" class="${i <= modal.rating ? 'on' : 'off'}"><path d="${HEART}"/></svg>
    </button>`).join('');
}
function renderMemRows() {
  if (!modal.memories.length) return `<div class="hint">还没有回忆碎片，点下面的按钮添加一条吧。</div>`;
  return modal.memories.map((m, i) => `
    <div class="mem-row" data-idx="${i}">
      <input class="input mem-date" type="date" value="${esc(m.date || '')}">
      <input class="input mem-text" value="${esc(m.text || '')}" placeholder="例如：西湖边等到一场日落" maxlength="80">
      <button type="button" class="rm" data-action="remove-memory-row" data-idx="${i}">${icon('i-close')}</button>
    </div>`).join('');
}
function collectMemRows() {
  const rows = $$('#mem-rows .mem-row');
  if (!rows.length) { modal.memories = []; return; }
  modal.memories = rows.map((r) => ({
    date: $('.mem-date', r).value,
    text: $('.mem-text', r).value.trim(),
  }));
}
function renderUpGrid() {
  const cells = modal.pendingFiles.map((f, i) => `
    <div class="up-cell"><img src="${f.url}" alt=""><button type="button" class="rm" data-action="remove-pending" data-idx="${i}">${icon('i-close')}</button>${i === 0 ? '<span class="cover-badge">封面</span>' : ''}</div>`).join('');
  return `${cells}<div class="up-add" data-action="trigger-up">${icon('i-camera')}选择照片</div>`;
}
function renderEditPhotos(city) {
  const photos = city.photos || [];
  const cells = photos.map((p) => `
    <div class="photo-edit">
      <img src="/media/thumbs/${p.thumb}" alt="">
      ${p.is_cover ? '<span class="cover-badge">封面</span>' : ''}
      <div class="tools">
        ${p.is_cover ? '' : `<button type="button" data-action="modal-set-cover" data-photo="${p.id}">设封面</button>`}
        <button type="button" data-action="modal-delete-photo" data-photo="${p.id}">删除</button>
      </div>
    </div>`).join('');
  return `${cells}<div class="up-add" data-action="trigger-edit-up">${icon('i-camera')}添加照片</div>`;
}

/* ── note modal ── */
function openNoteModal(opts = {}) {
  const s = state.settings;
  const city = opts.city_id ? findCity(opts.city_id) : null;
  const dp = s.devicePerson;
  const defAuthor = dp === 'sender' ? s.sender : s.recipient;
  modal = { type: 'note', city_id: opts.city_id || null };
  openModal(`${modalHead(city ? `写给${city.name}的情话` : '写一句情话', 'i-mail')}
    <form class="modal-form" data-form="note-modal-form" style="display:flex;flex-direction:column;min-height:0;flex:1">
      <div class="modal-body">
        <div class="form-row">
          <div class="field"><label>谁写的</label>
            <select class="select" name="author">
              <option value="${esc(s.recipient)}" ${defAuthor === s.recipient ? 'selected' : ''}>${esc(s.recipient)}</option>
              <option value="${esc(s.sender)}" ${defAuthor === s.sender ? 'selected' : ''}>${esc(s.sender)}</option>
            </select>
          </div>
          <div class="field"><label>关联城市（可选）</label>
            <select class="select" name="city_id">
              <option value="">不关联</option>
              ${state.cities.map((c) => `<option value="${c.id}" ${opts.city_id === c.id ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
            </select>
          </div>
        </div>
        <div class="field"><label>想对 TA 说的话</label><textarea class="textarea" name="text" maxlength="300" placeholder="写一句只属于你们的话……" style="min-height:110px"></textarea></div>
      </div>
      <div class="modal-foot">
        <button class="btn btn-outline btn-sm" data-action="modal-close" type="button">取消</button>
        <button class="btn btn-primary btn-sm" type="submit">${icon('i-mail')}贴到情话墙</button>
      </div>
    </form>`, true);
}

/* ── v1.9 duet modals ── */
function openAskModal(ask) {
  const other = otherPerson(ask.asker);
  const editing = !!(ask.answer || '').trim() && ask.answer_by === other;
  modal = { type: 'ask-answer', ask, author: other };
  openModal(`${modalHead(editing ? '改一改答案' : `回答 ${ask.asker} 的问题`, 'i-mail')}
    <form class="modal-form" data-form="ask-answer-form" style="display:flex;flex-direction:column;min-height:0;flex:1">
      <div class="modal-body">
        <div class="duet-quote"><div class="av ${avatarClass(ask.asker)}">${esc(initial(ask.asker))}</div><div><b>${esc(ask.asker)} 问</b><p>${esc(ask.text)}</p></div></div>
        <div class="field"><label>${esc(other)} 的回答</label>
          <textarea class="textarea" name="text" maxlength="300" placeholder="认真写下你的答案……">${esc(editing ? ask.answer : '')}</textarea>
        </div>
      </div>
      <div class="modal-foot">
        <button class="btn btn-outline btn-sm" data-action="modal-close" type="button">取消</button>
        <button class="btn btn-primary btn-sm" type="submit">${icon('i-check')}${editing ? '保存答案' : '提交答案'}</button>
      </div>
    </form>`, true);
}
function renderNoteReplyModal() {
  const m = modal;
  if (!m || m.type !== 'note-reply') return;
  const s = state.settings;
  const note = m.note;
  const known = [s.recipient, s.sender].includes(note.author);
  const options = known ? [otherPerson(note.author)] : [s.recipient, s.sender];
  if (!options.includes(m.author)) m.author = options[0];
  const editing = !!(note.reply || '').trim();
  const prefill = editing && note.reply_by === m.author ? note.reply : '';
  const who = options.length > 1
    ? `<div class="daily-who">${options.map((n) => `<button type="button" class="chip ${m.author === n ? 'active' : ''}" data-action="reply-author" data-author="${esc(n)}">${esc(n)}</button>`).join('')}</div>`
    : `<div class="daily-who"><span class="chip static active">${esc(m.author)}</span><span class="hint">以 ${esc(m.author)} 的身份回信</span></div>`;
  openModal(`${modalHead(editing ? '改一改回信' : '回一封悄悄话', 'i-mail')}
    <form class="modal-form" data-form="note-reply-form" style="display:flex;flex-direction:column;min-height:0;flex:1">
      <div class="modal-body">
        <div class="duet-quote"><div class="av ${avatarClass(note.author)}">${esc(initial(note.author))}</div><div><b>${esc(note.author || '匿名')} 写</b><p>${esc(note.text)}</p></div></div>
        <div class="field"><label>谁来回信</label>${who}</div>
        <div class="field"><label>回信内容</label>
          <textarea class="textarea" name="text" maxlength="300" placeholder="写下你想回给 TA 的话……" style="min-height:100px">${esc(prefill)}</textarea>
        </div>
      </div>
      <div class="modal-foot">
        <button class="btn btn-outline btn-sm" data-action="modal-close" type="button">取消</button>
        <button class="btn btn-primary btn-sm" type="submit">${icon('i-mail')}${editing ? '保存回信' : '寄出回信'}</button>
      </div>
    </form>`, true);
}
function openNoteReplyModal(note) {
  const s = state.settings;
  const known = [s.recipient, s.sender].includes(note.author);
  const options = known ? [otherPerson(note.author)] : [s.recipient, s.sender];
  const def = options.includes(note.reply_by) ? note.reply_by : options[0];
  modal = { type: 'note-reply', note, author: def };
  renderNoteReplyModal();
}
function openPickPerson(title, sub, cb) {
  const s = state.settings;
  modal = { type: 'pick-person', cb };
  openModal(`${modalHead(title, 'i-heart')}
    <div class="modal-body">
      <div class="pick-sub">${esc(sub)}</div>
      <div class="pick-persons">
        <button type="button" class="pick-person" data-action="pick-person" data-who="${esc(s.recipient)}"><i class="av a">${esc(initial(s.recipient))}</i><b>${esc(s.recipient)}</b><small>由我来实现</small></button>
        <button type="button" class="pick-person" data-action="pick-person" data-who="${esc(s.sender)}"><i class="av b">${esc(initial(s.sender))}</i><b>${esc(s.sender)}</b><small>由我来实现</small></button>
      </div>
    </div>
    <div class="modal-foot"><button class="btn btn-outline btn-sm" data-action="modal-close" type="button">再想想</button></div>`, true);
}

/* ── anniversary modal ── */
function openAnnivModal(opts = {}) {
  const editing = opts.id ? state.anniversaries.find((a) => a.id === opts.id) : null;
  const isLunar = !!(editing && editing.lunar);
  modal = { type: 'anniv', editing };
  const months = ['正月', '二月', '三月', '四月', '五月', '六月', '七月', '八月', '九月', '十月', '冬月', '腊月'];
  const days = ['初一', '初二', '初三', '初四', '初五', '初六', '初七', '初八', '初九', '初十', '十一', '十二', '十三', '十四', '十五', '十六', '十七', '十八', '十九', '二十', '廿一', '廿二', '廿三', '廿四', '廿五', '廿六', '廿七', '廿八', '廿九', '三十'];
  const lm = editing && editing.lunar_month ? editing.lunar_month : 1;
  const ld = editing && editing.lunar_day ? editing.lunar_day : 1;
  openModal(`${modalHead(editing ? '编辑纪念日' : '添加纪念日', 'i-calendar')}
    <form id="anniv-form" class="modal-form" data-form="anniv-form" style="display:flex;flex-direction:column;min-height:0;flex:1">
      <div class="modal-body">
        <div class="field"><label>纪念日名称</label><input class="input" name="title" value="${esc(editing ? editing.title : '')}" placeholder="例如：在一起纪念日 / 她的生日" maxlength="20" required></div>
        <label class="switch"><input type="checkbox" id="anniv-lunar" name="lunar" ${isLunar ? 'checked' : ''}><span class="track"></span><span>农历（农历生日 / 中秋、端午等传统节日）</span></label>
        <div class="field ${isLunar ? 'hidden' : ''}" id="anniv-solar-field"><label>日期</label><input class="input" type="date" name="date" value="${esc(editing ? editing.date : todayStr())}"></div>
        <div class="form-row ${isLunar ? '' : 'hidden'}" id="lunar-fields">
          <div class="field"><label>农历月份</label><select class="input" name="lunarMonth">${months.map((n, i) => `<option value="${i + 1}" ${lm === i + 1 ? 'selected' : ''}>${n}</option>`).join('')}</select></div>
          <div class="field"><label>农历日期</label><select class="input" name="lunarDay">${days.map((n, i) => `<option value="${i + 1}" ${ld === i + 1 ? 'selected' : ''}>${n}</option>`).join('')}</select></div>
        </div>
        <div class="hint" id="lunar-hint" style="${isLunar ? '' : 'display:none'}">农历生日 / 节日每年会自动换算成对应的公历日期（闰月按当年该月计算，当月没有三十时按廿九）；提醒、倒计时和悬浮窗都会按农历日期计算。</div>
        <label class="switch"><input type="checkbox" id="anniv-yearly" name="yearly" ${!editing || editing.yearly ? 'checked' : ''} ${isLunar ? 'disabled' : ''}><span class="track"></span><span>每年重复（生日、在一起纪念日等）</span></label>
      </div>
      <div class="modal-foot">
        <button class="btn btn-outline btn-sm" data-action="modal-close" type="button">取消</button>
        <button class="btn btn-primary btn-sm" type="submit">${icon('i-check')}保存</button>
      </div>
    </form>`, true);
}

/* ── wish city modal ── */
function openCityWishModal(wish = null) {
  modal = { type: 'wish-city', picked: null, filtered: [], wish };
  const title = wish ? `点亮「${wish.title}」` : '添加想去的地方';
  const hint = wish ? `已经去过${wish.title}了吗？记录下这段回忆，愿望地图上的空心爱心就会点亮。` : '选一座想和 TA 一起去的城市，它会在地图上变成一颗虚线爱心。';
  const body = wish
    ? `<div class="hint" style="font-size:13px;color:var(--ink-soft);line-height:1.8">${esc(hint)}</div>`
    : `<div class="hint" style="font-size:12.5px;color:var(--ink-soft);line-height:1.7">${esc(hint)}</div>
        <div class="field">
          <label>选择城市</label>
          <div class="picker-box">
            <input class="input" id="wish-city-search" placeholder="搜索城市名或省份" autocomplete="off">
            <div class="picker-hot">${HOT_CITIES.map((n) => `<button type="button" class="chip" data-action="wish-pick-hot" data-name="${n}">${n}</button>`).join('')}</div>
            <div id="wish-picker-selected"></div>
            <div class="picker-list hidden" id="wish-picker-list"></div>
          </div>
        </div>`;
  openModal(`${modalHead(title, 'i-star')}
    <form id="wish-city-form" class="modal-form" data-form="wish-city-form" style="display:flex;flex-direction:column;min-height:0;flex:1">
      <div class="modal-body">
        ${body}
      </div>
      <div class="modal-foot">
        <button class="btn btn-outline btn-sm" data-action="modal-close" type="button">取消</button>
        <button class="btn btn-primary btn-sm" type="submit">${icon('i-heart')}${wish ? '去记录这段回忆' : '放进愿望地图'}</button>
      </div>
    </form>`, true);
}

/* ── moment modal ── */
function openMomentModal(id) {
  const m = (state.moments || []).find((x) => x.id === Number(id));
  if (!m) { toast('这条回忆已经不存在了', 'error'); return; }
  modal = { type: 'moment', id: m.id };
  const city = m.city_id ? findCity(m.city_id) : null;
  const photo = m.photo_thumb ? `<img class="moment-photo" src="/media/thumbs/${m.photo_thumb}" alt="">` : '';
  openModal(`${modalHead(m.title || '回忆碎片', sourceIcon(m.source))}
    <div class="modal-body">
      <div class="moment-meta"><span class="tag">${esc(sourceLabel(m.source))}</span><span>${esc(formatCN(m.date))}</span>${city ? `<span>· ${esc(city.name)}</span>` : ''}</div>
      ${photo}
      <p class="moment-text">${esc(m.text || '')}</p>
    </div>
    <div class="modal-foot">
      <button class="btn btn-danger btn-sm left" data-action="delete-moment" data-id="${m.id}" type="button">${icon('i-trash')}删除</button>
      ${city ? `<button class="btn btn-outline btn-sm" data-action="moment-city" data-city="${city.id}" type="button">${icon('i-pin')}打开${esc(city.name)}</button>` : ''}
      <button class="btn btn-primary btn-sm" data-action="modal-close" type="button">好的</button>
    </div>`, true);
}

/* ── wish done modal ── */
function openWishDoneModal(wish) {
  modal = { type: 'wish-done', wish, cityId: '', photoId: null };
  const cityOpts = state.cities.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  openModal(`${modalHead('完成心愿', 'i-sparkle')}
    <form id="wish-done-form" class="modal-form" data-form="wish-done-form" style="display:flex;flex-direction:column;min-height:0;flex:1">
      <div class="modal-body">
        <div class="wish-done-title">${icon('i-star')}<span>「${esc(wish.title)}」</span></div>
        <div class="field"><label>想记下的一句话（可选）</label>
          <textarea class="textarea" name="note" maxlength="300" placeholder="今天，我们终于……"></textarea>
        </div>
        <div class="field"><label>关联一座城市（可选）</label>
          <select class="select" name="cityId" id="wish-done-city"><option value="">不关联</option>${cityOpts}</select>
        </div>
        <div class="field"><label>选一张当时的照片（可选）</label><div class="wish-photo-row" id="wish-photo-row"><span class="hint">选择城市后可以挑一张照片</span></div></div>
        <div class="hint" style="font-size:12px;color:var(--muted)">完成后会自动生成一条回忆，出现在首页「最近一条回忆」和时光轴里。</div>
      </div>
      <div class="modal-foot">
        <button class="btn btn-outline btn-sm" data-action="modal-close" type="button">取消</button>
        <button class="btn btn-primary btn-sm" type="submit">${icon('i-heart')}完成并记入回忆</button>
      </div>
    </form>`, true);
}
function renderWishPhotoRow(cityId) {
  const row = $('#wish-photo-row');
  if (!row) return;
  const city = cityId ? findCity(cityId) : null;
  const photos = city ? (city.photos || []) : [];
  if (!photos.length) {
    row.innerHTML = `<span class="hint">${city ? '这座城市还没有照片' : '选择城市后可以挑一张照片'}</span>`;
    return;
  }
  row.innerHTML = photos.map((p) => `<button type="button" class="wish-photo ${modal && modal.photoId === p.id ? 'active' : ''}" data-action="wish-photo" data-photo="${p.id}" title="${esc(p.caption || '照片')}"><img src="/media/thumbs/${p.thumb}" alt=""></button>`).join('');
}

/* ── reminders ── */
function maybeShowReminders(attempt = 0) {
  if (!state || !state.settings.remindersEnabled) return;
  if (!$('#lock').classList.contains('hidden')) return;
  // never clobber a dialog the user just opened: wait until it closes
  if (modal || lightbox || confirmResolver) {
    if (attempt < 20) setTimeout(() => maybeShowReminders(attempt + 1), 1500);
    return;
  }
  const today = todayStr();
  try { if (localStorage.getItem('olu_reminder_' + today) === '1') return; } catch (e) { /* ignore */ }
  const list = reminderItems();
  if (!list.length) return;
  try { localStorage.setItem('olu_reminder_' + today, '1'); } catch (e) { /* ignore */ }
  modal = { type: 'reminders' };
  openModal(`${modalHead('温馨提醒', 'i-sparkle')}
    <div class="modal-body">
      <div class="remind-list">${list.map((r) => `<div class="remind-item"><div class="ri">${icon(r.icon)}</div><div><b>${esc(r.title)}</b><small>${esc(r.sub)}</small></div></div>`).join('')}</div>
      <div class="hint" style="font-size:12px;color:var(--muted)">纪念日、相守 100 / 520 / 1000 天和周年纪念会在提前 3 天和当天提醒你，可以在「设置」里关闭。</div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-primary btn-sm" data-action="modal-close" type="button">${icon('i-check')}知道啦</button>
    </div>`, true);
}

/* ── lightbox ── */
function openLightbox(list, index) {
  if (!list.length) return;
  lightbox = { list, index: Math.max(0, Math.min(list.length - 1, index)) };
  renderLightbox();
}
function renderLightbox() {
  if (!lightbox) { $('#lightbox-root')?.remove(); return; }
  const { list, index } = lightbox;
  const item = list[index];
  const p = item.photo, c = item.city;
  let root = $('#lightbox-root');
  if (!root) { root = document.createElement('div'); root.id = 'lightbox-root'; document.body.appendChild(root); }
  root.innerHTML = `<div class="lightbox">
    <div class="lb-tools">
      ${c ? `<button data-action="lb-cover">${icon('i-heart')}设为封面</button>` : ''}
      <button data-action="lb-delete">${icon('i-trash')}删除照片</button>
    </div>
    <button class="lb-close" data-action="lb-close">${icon('i-close')}</button>
    <button class="lb-btn lb-prev" data-action="lb-prev">${icon('i-left')}</button>
    <img src="/media/photos/${p.filename}" alt="">
    <div class="lb-cap">${esc(p.caption || '我们的回忆')}</div>
    <div class="lb-sub">${esc(c ? c.name + ' · ' + formatCN(c.date) : '')}${p.taken_date ? ' · 拍摄于 ' + esc(formatCN(p.taken_date)) : ''}</div>
    <button class="lb-btn lb-next" data-action="lb-next">${icon('i-right')}</button>
    <div class="lb-count">${index + 1} / ${list.length}</div>
  </div>`;
  enhanceA11y(root);
}
function closeLightbox() {
  lightbox = null;
  $('#lightbox-root')?.remove();
}
function lightboxListFor(cityId) {
  return allPhotos().filter((x) => x.city.id === Number(cityId));
}

/* ── backup modal ── */
function openBackupDoneModal(res) {
  modal = { type: 'backup-done' };
  openModal(`${modalHead('备份完成', 'i-download')}
    <div class="modal-body">
      <div style="font-size:13px;color:var(--ink-soft);line-height:1.7">完整备份已经生成（包含数据库、全部原图和缩略图），换电脑时在新电脑的「设置 → 导入备份」里选择这个文件即可恢复。</div>
      <div class="path-box">${esc(res.path)}</div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-outline btn-sm" data-action="open-folder" data-target="backups" type="button">${icon('i-folder')}打开备份文件夹</button>
      <button class="btn btn-primary btn-sm" data-action="modal-close" type="button">好的</button>
    </div>`, true);
}

/* ───────────── actions ───────────── */
const actions = {
  nav(el) {
    ui.view = el.dataset.view;
    try { history.replaceState(null, '', '#' + ui.view); } catch (e) { /* ignore */ }
    renderRail();
    renderView();
  },
  'modal-close': () => closeModal(),
  'modal-backdrop'(el, e) { if (e.target === el && performance.now() - modalOpenedAt > 300) closeModal(); },
  'confirm-ok'() { closeConfirm(true); },
  'confirm-cancel'() { closeConfirm(false); },
  'confirm-backdrop'(el, e) { if (e.target === el) closeConfirm(false); },

  'add-city': () => openCityModal(),
  'edit-city': (el) => openCityModal({ id: Number(el.dataset.id) }),
  async 'delete-city'(el) {
    const c = findCity(el.dataset.id);
    if (!c) return;
    const ok = await uiConfirm('删除这段回忆？', `「${esc(c.name)}」的 ${c.photos.length} 张照片、故事和回忆碎片会先放进回收站，之后可以在「设置 → 回收站」里恢复。`, '移到回收站', true);
    if (!ok) return;
    try {
      const res = await api.deleteCity(c.id);
      state = res.state;
      if (ui.selectedCityId === c.id) ui.selectedCityId = null;
      closeModal();
      toast('已移到回收站，可在 设置 → 回收站 恢复');
      if (ui.view === 'map') updateMapDynamic(); else renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async rate(el) {
    const id = Number(el.dataset.id), rating = Number(el.dataset.rating);
    try {
      const res = await api.setRating(id, rating);
      state = res.state;
      updateMapDynamic();
    } catch (e) { toast(e.message, 'error'); }
  },
  'quick-add-photo'(el) {
    const id = Number(el.dataset.id);
    const input = document.createElement('input');
    input.type = 'file'; input.accept = 'image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif'; input.multiple = true;
    input.addEventListener('change', async () => {
      const files = [...input.files];
      if (!files.length) return;
      if (isOffline()) {
        try {
          for (const f of files) await queuePhotoItem(id, f);
          toast(`已离线保存 ${files.length} 张照片，联网后会自动上传`, 'success');
        } catch (e) { toast(e.message || '离线保存失败', 'error'); }
        return;
      }
      let done = 0;
      try {
        toast(`正在收藏 ${files.length} 张照片…`);
        for (const f of files) {
          try {
            const res = await api.uploadPhoto(id, f);
            state = res.state;
            done++;
          } catch (e) {
            if (isNetworkError(e)) {
              for (const rest of files.slice(done)) await queuePhotoItem(id, rest);
              toast(`网络断了，剩下的 ${files.length - done} 张已离线保存，联网后自动上传`, 'success');
              if (ui.view === 'map') updateMapDynamic(); else renderView();
              return;
            }
            throw e;
          }
        }
        toast(`已收藏 ${files.length} 张照片`, 'success');
        updateMapDynamic();
      } catch (e) { toast(e.message, 'error'); }
    });
    input.click();
  },
  'open-photo'(el) {
    const cityId = Number(el.dataset.city), photoId = Number(el.dataset.photo);
    const list = lightboxListFor(cityId);
    const idx = Math.max(0, list.findIndex((x) => x.photo.id === photoId));
    openLightbox(list, idx);
  },
  'lb-close': () => closeLightbox(),
  'lb-prev'() { if (!lightbox) return; lightbox.index = (lightbox.index - 1 + lightbox.list.length) % lightbox.list.length; renderLightbox(); },
  'lb-next'() { if (!lightbox) return; lightbox.index = (lightbox.index + 1) % lightbox.list.length; renderLightbox(); },
  async 'lb-cover'() {
    if (!lightbox) return;
    const { photo, city } = lightbox.list[lightbox.index];
    try {
      const res = await api.setCover(city.id, photo.id);
      state = res.state;
      toast('已经设为这座城市封面', 'success');
      if (ui.view === 'map') updateMapDynamic(); else renderView();
      // refresh lightbox list
      const list = lightboxListFor(city.id);
      const idx = Math.max(0, list.findIndex((x) => x.photo.id === photo.id));
      lightbox = { list, index: idx };
      renderLightbox();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'lb-delete'() {
    if (!lightbox) return;
    const { photo, city } = lightbox.list[lightbox.index];
    const ok = await uiConfirm('删除这张照片？', '照片会从这座城市和相册里一起删除，无法恢复。', '删除', true);
    if (!ok) return;
    try {
      const res = await api.deletePhoto(photo.id);
      state = res.state;
      toast('照片已删除');
      const list = lightboxListFor(city.id);
      if (!list.length) { closeLightbox(); }
      else { lightbox = { list, index: Math.min(lightbox.index, list.length - 1) }; renderLightbox(); }
      if (ui.view === 'map') updateMapDynamic(); else renderView();
    } catch (e) { toast(e.message, 'error'); }
  },

  'map-zoom-in': () => map && map.zoomIn(),
  'map-zoom-out': () => map && map.zoomOut(),
  'map-reset': () => map && map.reset(),
  'map-level': (el) => {
    if (!map) return;
    const lv = el.dataset.level;
    if (lv === 'globe') map.reset();
    else if (lv === 'province') map.zoomToLevel('province');
    else if (lv === 'prefecture') map.zoomToLevel('prefecture');
    else map.zoomToLevel('county');
  },
  'toggle-route'() {
    ui.showRoute = !ui.showRoute;
    if (map) map.setData({ cities: state.cities, wishes: state.wishes, selectedId: ui.selectedCityId, showRoute: ui.showRoute, showWishes: ui.showWishes });
    renderView();
  },
  'quote-next'() {
    ui.quoteShift = (ui.quoteShift + 1) % QUOTES.length;
    renderView();
  },
  'daily-author'(el) {
    ui.dailyAuthor = el.dataset.author;
    try { localStorage.setItem('olu_daily_author', ui.dailyAuthor); } catch (e) { /* ignore */ }
    renderView();
  },
  async 'daily-save'(el) {
    const d = dailyInfo();
    if (!d.both || ui.dailySaving) return;
    ui.dailySaving = true;
    if (el) el.disabled = true;
    const title = `每日一问 · ${formatMD(d.date)}`;
    const text = `Q：${d.q}\n${d.recipient}：${d.by[d.recipient].text}\n${d.sender}：${d.by[d.sender].text}`;
    try {
      const res = await api.saveMoment({ date: d.date, title, text, source: 'daily', ref_id: d.qid });
      state = res.state;
      toast('已存入回忆，可以在时光轴里看到啦', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); if (el) el.disabled = false; }
    finally { ui.dailySaving = false; }
  },
  'memory-next'() {
    ui.randomShift += 1;
    renderView();
  },
  'open-memory'(el) { openMemory(el); },
  'open-moment'(el) { openMomentModal(Number(el.dataset.id)); },
  async 'delete-moment'(el) {
    const ok = await uiConfirm('删除这条回忆？', '这条回忆会先放进回收站，可以在「设置 → 回收站」里恢复。', '移到回收站', true);
    if (!ok) return;
    try {
      const res = await api.deleteMoment(Number(el.dataset.id));
      state = res.state;
      closeModal();
      toast('已移到回收站');
      if (ui.view === 'map') updateMapDynamic(); else renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  'moment-city'(el) {
    const id = Number(el.dataset.city);
    closeModal();
    selectCity(id, true);
  },
  'toggle-footprint'() {
    ui.showFootprint = !ui.showFootprint;
    if (ui.view !== 'map') { renderView(); return; }
    const old = $('#footprint-panel');
    if (old) old.remove();
    if (ui.showFootprint) {
      const attr = $('.map-card .map-attr');
      if (attr) attr.insertAdjacentHTML('beforebegin', footprintPanelHTML());
    }
    $$('.map-legend [data-action="toggle-footprint"]').forEach((b) => b.classList.toggle('off', !ui.showFootprint));
  },
  'wish-photo'(el) {
    if (!modal || modal.type !== 'wish-done') return;
    const pid = Number(el.dataset.photo);
    modal.photoId = modal.photoId === pid ? null : pid;
    renderWishPhotoRow(modal.cityId);
  },
  async 'make-poster'() {
    try {
      toast('正在为你们画一张海报…');
      const res = await api.makePoster('classic');
      openPosterModal(res, 'classic');
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'poster-tab'(el) {
    if (!modal || modal.type !== 'poster') return;
    const tpl = el.dataset.template;
    if (tpl === modal.template) return;
    try {
      el.disabled = true;
      const year = modal.year || ui.wrappedYear || new Date().getFullYear();
      const res = await api.makePoster(tpl, year);
      modal.template = tpl;
      modal.url = res.url;
      modal.path = res.path;
      const img = $('#poster-img'); if (img) img.src = res.url;
      const dl = $('#poster-download'); if (dl) dl.href = res.url;
      const hint = $('#poster-hint');
      if (hint) hint.textContent = tpl === 'report' ? '1080 × 1920 年度报告长图，可以保存下来发朋友圈或发给 TA。' : '1080 × 1440 高清海报，可以保存下来发朋友圈或打印出来。';
      $$('.poster-tabs .chip').forEach((b) => b.classList.toggle('active', b.dataset.template === tpl));
    } catch (e) { toast(e.message, 'error'); }
    finally { el.disabled = false; }
  },
  async 'daily-skip'() {
    try {
      const res = await api.skipDaily();
      state = res.state;
      toast('换了一道新问题，来回答吧');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  'plan-prev'() { shiftMonth(-1); renderView(); },
  'plan-next'() { shiftMonth(1); renderView(); },
  'plan-today'() { ui.calMonth = monthKey(); renderView(); },
  'plan-add'(el) { openPlanModal({ date: el.dataset.date || todayStr() }); },
  'plan-edit'(el) { openPlanModal({ id: Number(el.dataset.id) }); },
  async 'delete-plan'(el) {
    const ok = await uiConfirm('删除这个计划？', '删除后这个计划会从日历里消失，已经生成的回忆也会一起移除。', '删除', true);
    if (!ok) return;
    try {
      const res = await api.deletePlan(Number(el.dataset.id));
      state = res.state;
      if (modal && modal.type === 'plan') closeModal();
      toast('计划已删除');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'plan-done'(el) {
    const id = Number(el.dataset.id), done = el.dataset.done === '1';
    try {
      const res = await api.setPlanDone(id, done);
      state = res.state;
      if (done) { spawnHearts(el); toast('计划完成，已经记入回忆啦', 'success'); }
      else toast('已取消完成');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  'open-wrapped'(el) { openWrapped(el.dataset.year ? Number(el.dataset.year) : null); },
  async 'wrapped-poster'(el) {
    try {
      toast('正在生成年度海报…');
      const res = await api.makePoster('wrapped', Number(el.dataset.year) || ui.wrappedYear || new Date().getFullYear());
      openPosterModal(res, 'wrapped', Number(el.dataset.year) || ui.wrappedYear || new Date().getFullYear());
    } catch (e) { toast(e.message, 'error'); }
  },
  'wrapped-book'(el) { openBookModal(Number(el.dataset.year) || ui.wrappedYear || new Date().getFullYear()); },
  async 'wrapped-report'(el) {
    try {
      const y = Number(el.dataset.year) || ui.wrappedYear || new Date().getFullYear();
      toast('正在生成年度报告长图…');
      const res = await api.makePoster('report', y);
      openPosterModal(res, 'report', y);
    } catch (e) { toast(e.message, 'error'); }
  },
  'open-book'() { openBookModal(null); },
  'book-year'(el) {
    const y = el.dataset.year ? Number(el.dataset.year) : null;
    ui.bookYear = y;
    if (modal && modal.type === 'book') modal.year = y;
    $$('#book-years .chip').forEach((b) => b.classList.toggle('active', (b.dataset.year || '') === (el.dataset.year || '')));
  },
  'book-layout'(el) {
    const ly = el.dataset.layout || 'classic';
    ui.bookLayout = ly;
    $$('#book-layouts .chip').forEach((b) => b.classList.toggle('active', b.dataset.layout === ly));
    const hint = $('#book-layout-hint');
    if (hint) {
      hint.textContent = ly === 'magazine'
        ? 'A4 横版：左边大图、右边故事，适合在大屏幕上翻阅和打印成册。'
        : (ly === 'columns' ? 'A4 竖版：左列照片、右列故事与小事，图文并排更好读。' : 'A4 竖版：故事、大图、拍立得小照片依次排列，经典耐看。');
    }
  },
  'book-theme'(el) {
    const th = el.dataset.theme || 'rose';
    ui.bookTheme = th;
    $$('#book-themes .chip').forEach((b) => b.classList.toggle('active', b.dataset.theme === th));
  },
  async 'book-export'() {
    const box = $('#book-result');
    try {
      if (box) box.innerHTML = '<div class="hint">正在排版回忆书…</div>';
      const res = await api.exportBook(ui.bookYear || null, bookOptions());
      renderBookResult(res, 'HTML 回忆书已生成');
    } catch (e) { toast(e.message, 'error'); if (box) box.innerHTML = `<div class="hint error">${esc(e.message)}</div>`; }
  },
  async 'book-pdf'() {
    const box = $('#book-result');
    try {
      toast('正在生成 PDF，可能需要几秒钟…');
      if (box) box.innerHTML = '<div class="hint">正在用浏览器排版 PDF，请稍候…</div>';
      const res = await api.exportBookPdf(ui.bookYear || null, bookOptions());
      renderBookResult(res, 'PDF 回忆书已生成');
    } catch (e) { toast(e.message, 'error'); if (box) box.innerHTML = `<div class="hint error">${esc(e.message)}</div>`; }
  },
  async 'set-widget-shape'(el) {
    const sh = el.dataset.shape || 'card';
    try {
      const res = await api.saveSettings({ widgetShape: sh });
      state = res.state;
      $$('#widget-shapes .chip').forEach((b) => b.classList.toggle('active', b.dataset.shape === sh));
      toast(sh === 'mini' ? '悬浮窗已换成迷你圆形，点一下可以展开' : (sh === 'vertical' ? '悬浮窗已换成竖排小卡' : '悬浮窗已换成横版卡片'), 'success');
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'outbox-flush'() {
    await flushOutbox(true);
    if (modal && modal.type === 'outbox') renderOutboxList();
  },
  'open-outbox'() { openOutboxModal(); },
  async 'outbox-delete'(el) {
    await outbox.remove(Number(el.dataset.id));
    await refreshOutboxCount();
    renderOutboxList();
  },
  async 'set-widget-theme'(el) {
    const th = el.dataset.theme || 'follow';
    try {
      const res = await api.saveSettings({ widgetTheme: th });
      state = res.state;
      $$('#widget-themes .chip').forEach((b) => b.classList.toggle('active', b.dataset.theme === th));
      toast('悬浮窗配色已更新', 'success');
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'book-open'(el) {
    try { await api.openBook(el.dataset.path || ''); }
    catch (e) { toast(e.message, 'error'); }
  },
  'open-search'() { openSearchModal(); },
  'search-suggest'(el) {
    const s = (ui.searchItems || [])[Number(el.dataset.idx)];
    if (!s) return;
    if (s.type === 'city' && s.id) {
      pushSearchRecent(s.value);
      closeModal();
      selectCity(s.id, true);
      return;
    }
    const input = $('#global-search');
    if (input) input.value = s.value;
    runGlobalSearch(s.value, true);
  },
  'search-go'(el) {
    const type = el.dataset.type, id = Number(el.dataset.id);
    const input = $('#global-search');
    if (input && input.value.trim()) pushSearchRecent(input.value);
    closeModal();
    if (type === 'city') { selectCity(id, true); return; }
    if (type === 'moment') { openMomentModal(id); return; }
    if (type === 'note') { goView('notes'); return; }
    if (type === 'wish') { goView('wishes'); return; }
    if (type === 'plan') { goView('plan'); return; }
  },
  'open-trash'() { openTrashModal(); },
  async 'trash-restore'(el) {
    try {
      const res = await api.restoreTrash(Number(el.dataset.id));
      state = res.state;
      toast('已从回收站恢复', 'success');
      renderView();
      openTrashModal();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'trash-delete'(el) {
    const ok = await uiConfirm('彻底删除？', '彻底删除后无法恢复（包括照片文件）。', '彻底删除', true);
    if (!ok) return;
    try {
      const res = await api.deleteTrash(Number(el.dataset.id));
      state = res.state;
      toast('已彻底删除');
      renderView();
      openTrashModal();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'trash-empty'() {
    const ok = await uiConfirm('清空回收站？', `回收站里的 ${state.trashCount || ''} 项内容将被彻底删除，无法恢复。`, '清空回收站', true);
    if (!ok) return;
    try {
      const res = await api.emptyTrash();
      state = res.state;
      toast('回收站已清空');
      renderView();
      openTrashModal();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'strip-exif'() {
    try {
      toast('正在检查照片…');
      const res = await api.stripExif();
      state = res.state;
      toast(res.cleaned ? `已清理 ${res.cleaned} 张照片的拍摄信息（共检查 ${res.checked} 张）` : `已检查 ${res.checked} 张照片，没有需要清理的拍摄信息`, 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'test-notify'() {
    try { await api.testNotify(); toast('测试通知已发送，看看屏幕右下角～', 'success'); }
    catch (e) { toast(e.message, 'error'); }
  },
  async 'set-device-person'(el) {
    try {
      const res = await api.saveSettings({ devicePerson: el.dataset.person || '' });
      state = res.state;
      ui.dailyAuthor = null;
      try { localStorage.removeItem('olu_daily_author'); } catch (e) { /* ignore */ }
      toast(el.dataset.person ? '已设置这台设备的身份' : '已取消设备身份', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'sync-now'() {
    try {
      toast('正在同步…');
      const res = await api.syncNow();
      state = res.state;
      ui.syncSeen = (state.sync && state.sync.lastSyncAt) || '';
      const r = res.result || {};
      const parts = [];
      if (r.added) parts.push(`新增 ${r.added}`);
      if (r.updated) parts.push(`更新 ${r.updated}`);
      if (r.deleted) parts.push(`删除 ${r.deleted}`);
      let msg = parts.length ? `同步完成：${parts.join('，')}`
        : (r.peers ? '同步完成，已是最新' : '同步完成，但还没有发现另一台设备');
      if (r.conflicts) msg += '（有冲突待处理，点「同步冲突」查看）';
      toast(msg, 'success');
      if (ui.view === 'settings') renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'sync-browse'() {    try {
      const res = await api.syncBrowse();
      if (!res.path) return;
      const r2 = await api.saveSettings({ syncDir: res.path });
      state = r2.state;
      toast('已设置同步文件夹', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'set-sync-mode'(el) {
    const mode = el.dataset.mode === 'webdav' ? 'webdav' : 'folder';
    try {
      const res = await api.saveSettings({ syncMode: mode });
      state = res.state;
      toast(mode === 'webdav' ? '已切换到 WebDAV 直连' : '已切换到同步文件夹', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'webdav-test'() {
    try {
      const payload = {
        webdavUrl: ($('#webdav-url') && $('#webdav-url').value.trim()) || '',
        webdavUser: ($('#webdav-user') && $('#webdav-user').value.trim()) || '',
        webdavDir: ($('#webdav-dir') && $('#webdav-dir').value.trim()) || '恋爱日志',
      };
      const passEl = $('#webdav-pass');
      if (passEl && passEl.value.trim()) payload.webdavPass = passEl.value.trim();
      const saved = await api.saveSettings(payload);
      state = saved.state;
      toast('正在连接 WebDAV…');
      const res = await api.webdavTest();
      toast(`连接成功：${res.location}${res.encrypted ? '（已加密）' : ''}`, 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'e2ee-enable'() {
    const el = $('#e2ee-pass');
    const pass = el ? el.value.trim() : '';
    if (pass.length < 6) { toast('同步口令至少 6 位，建议用一句只有你们知道的话', 'error'); return; }
    try {
      toast('正在加密同步内容…');
      const res = await api.syncE2ee('enable', pass);
      state = res.state;
      toast('已开启端到端加密，之后同步的内容都会加密保存', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'e2ee-unlock'() {
    const el = $('#e2ee-pass');
    const pass = el ? el.value.trim() : '';
    if (!pass) { toast('请输入同步口令', 'error'); return; }
    try {
      const res = await api.syncE2ee('unlock', pass);
      state = res.state;
      toast('同步口令正确，已解锁', 'success');
      renderView();
      try {
        const r = await api.syncNow();
        state = r.state;
        ui.syncSeen = (state.sync && state.sync.lastSyncAt) || '';
        toast('已解锁并完成同步', 'success');
        if (ui.view === 'settings') renderView();
      } catch (e2) { toast(e2.message, 'error'); }
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'e2ee-disable'() {
    const ok = await uiConfirm('关闭端到端加密？', '关闭后，同步位置里的快照和照片会改回未加密保存（照片文件本身也会解密写回），任何能访问这个云盘 / WebDAV 的人都可能看到内容。', '关闭加密', true);
    if (!ok) return;
    try {
      const res = await api.syncE2ee('disable', '');
      state = res.state;
      toast('已关闭端到端加密', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  'open-conflicts'() { openConflictsModal(); },
  async 'conflict-local'(el) { await resolveConflict(Number(el.dataset.id), 'local'); },
  async 'conflict-remote'(el) { await resolveConflict(Number(el.dataset.id), 'remote'); },
  'conflict-merge'(el) {
    const box = $(`#conflict-merge-${el.dataset.id}`);
    if (box) box.classList.toggle('hidden');
  },
  async 'conflict-merge-save'(el) {
    const id = Number(el.dataset.id);
    const field = el.dataset.field || 'text';
    const ta = $(`#conflict-text-${id}`);
    const fields = {};
    fields[field] = ta ? ta.value : '';
    await resolveConflict(id, 'merge', fields);
  },
  'open-sync-diag'() { openSyncDiagModal(); },
  async 'cloud-backup-now'() {
    try {
      toast('正在备份到云端…');
      const res = await api.cloudBackupNow();
      state = res.state;
      const r = res.result || {};
      toast(`云端备份完成：${r.name || ''}（${Math.max(1, Math.round((r.size || 0) / 1024))} KB${r.encrypted ? '，已加密' : ''}）`, 'success');
      if (ui.view === 'settings') renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  'open-cloud-restore'() { openCloudRestoreModal(); },
  async 'cloud-restore'(el) {
    const name = el.dataset.name || '';
    const ok = await uiConfirm('从云端备份恢复？', `将用云端的「${name}」覆盖当前数据（恢复前会自动把当前数据备份到本地 backups/）。`, '恢复', true);
    if (!ok) return;
    try {
      toast('正在从云端恢复…');
      const res = await api.cloudBackupRestore(name);
      state = res.state;
      closeModal();
      toast('已从云端备份恢复', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  'open-daily-history'() { openDailyHistoryModal(); },
  'daily-hist-year'(el) {
    ui.dailyHistYear = el.dataset.year || '';
    renderDailyHistory();
  },
  async 'copy-lan'(el) {
    const url = el.dataset.url || '';
    let ok = false;
    try { await navigator.clipboard.writeText(url); ok = true; } catch (e) { ok = false; }
    if (!ok) {
      try {
        const ta = document.createElement('textarea');
        ta.value = url;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand('copy');
        ta.remove();
      } catch (e) { ok = false; }
    }
    toast(ok ? `已复制：${url}` : `手机访问地址：${url}`, ok ? 'success' : '');
  },
  'open-city'(el) { selectCity(Number(el.dataset.id), true); },
  'search-pick'(el) {
    const pop = $('#search-pop'); if (pop) pop.classList.add('hidden');
    const input = $('#map-search'); if (input) input.value = '';
    selectCity(Number(el.dataset.id), true);
  },
  'tl-year'(el) { ui.year = el.dataset.year; renderView(); },
  'album-filter'(el) { ui.albumCity = el.dataset.city; renderView(); },

  'write-note': (el) => openNoteModal({ city_id: Number(el.dataset.city) }),
  'delete-note': async (el) => {
    const ok = await uiConfirm('删除这句情话？', '删除后就找不回来啦。', '删除', true);
    if (!ok) return;
    try { const res = await api.deleteNote(Number(el.dataset.id)); state = res.state; toast('已删除'); renderView(); }
    catch (e) { toast(e.message, 'error'); }
  },
  'reply-note': (el) => {
    const note = state.notes.find((n) => n.id === Number(el.dataset.id));
    if (note) openNoteReplyModal(note);
  },
  'reply-author': (el) => {
    if (modal && modal.type === 'note-reply') { modal.author = el.dataset.author; renderNoteReplyModal(); }
  },
  'note-filter': (el) => { ui.noteFilter = el.dataset.filter || 'all'; renderView(); },

  /* ── v1.9 duet actions ── */
  async 'box-draw'() {
    if (isOffline()) { toast('离线时抽不了盲盒，联网后再试', 'error'); return; }
    try {
      const res = await api.drawBox();
      state = res.state;
      ui.boxOpen = '';
      toast('抽到一题，快写下你的答案吧', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  'box-me'(el) { ui.boxMe = el.dataset.author; renderView(); },
  'box-open'(el) { ui.boxOpen = el.dataset.uid || ''; renderView(); },
  async 'delete-box'(el) {
    const ok = await uiConfirm('删除这一题盲盒？', '两个人为这一题写下的答案也会一起删掉。', '删除', true);
    if (!ok) return;
    try { const res = await api.deleteBoxRound(Number(el.dataset.id)); state = res.state; ui.boxOpen = ''; toast('已删除这一题'); renderView(); }
    catch (e) { toast(e.message, 'error'); }
  },
  'answer-ask'(el) {
    const ask = (state.asks || []).find((a) => a.id === Number(el.dataset.id));
    if (ask) openAskModal(ask);
  },
  async 'delete-ask'(el) {
    const ok = await uiConfirm('删除这道题？', '题目和 TA 的答案都会一起消失。', '删除', true);
    if (!ok) return;
    try { const res = await api.deleteAsk(Number(el.dataset.id)); state = res.state; toast('已删除这道题'); renderView(); }
    catch (e) { toast(e.message, 'error'); }
  },
  async 'claim-wish'(el) {
    const w = state.wishes.find((x) => x.id === Number(el.dataset.id));
    if (!w) return;
    if ((w.claimed_by || '').trim()) {
      const ok = await uiConfirm('取消认领？', `「${esc(w.title)}」现在由 ${esc(w.claimed_by)} 认领，确定要取消吗？`, '取消认领', true);
      if (!ok) return;
      try { const res = await api.claimWish(w.id, ''); state = res.state; toast('已取消认领'); renderView(); }
      catch (e) { toast(e.message, 'error'); }
      return;
    }
    if (isOffline()) { toast('离线时暂时不能认领，联网后再试', 'error'); return; }
    openPickPerson('谁来认领这个愿望？', `「${w.title}」——认领之后，就由 TA 来负责实现啦。`, async (who) => {
      try { const res = await api.claimWish(w.id, who); state = res.state; toast(`${who} 认领了这个愿望`, 'success'); renderView(); }
      catch (e) { toast(e.message, 'error'); }
    });
  },
  'pick-person'(el) {
    const cb = modal && modal.type === 'pick-person' ? modal.cb : null;
    closeModal();
    if (cb) cb(el.dataset.who || '');
  },

  'add-anniv': () => openAnnivModal(),
  'edit-anniv': (el) => openAnnivModal({ id: Number(el.dataset.id) }),
  async 'delete-anniv'(el) {
    const ok = await uiConfirm('删除这个纪念日？', '删除后就不会再提醒啦。', '删除', true);
    if (!ok) return;
    try { const res = await api.deleteAnniversary(Number(el.dataset.id)); state = res.state; toast('已删除'); renderView(); }
    catch (e) { toast(e.message, 'error'); }
  },

  'add-city-wish': () => openCityWishModal(),
  'lightup-wish'(el) {
    const w = state.wishes.find((x) => x.id === Number(el.dataset.id));
    if (!w) return;
    openCityModal({ prefill: { name: w.title, province: w.province, lng: w.lng, lat: w.lat } });
  },
  async 'delete-wish'(el) {
    try { const res = await api.deleteWish(Number(el.dataset.id)); state = res.state; renderView(); }
    catch (e) { toast(e.message, 'error'); }
  },
  async 'toggle-todo'(el) {
    const id = Number(el.dataset.id);
    const w = state.wishes.find((x) => x.id === id);
    if (!w) return;
    if (el.dataset.done === '1') {
      // completing a wish: open the little "记入回忆" modal
      openWishDoneModal(w);
      return;
    }
    try {
      const res = await api.setWishDone(id, false);
      state = res.state;
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },

  async 'pet-pat'(el) {
    try {
      const res = await api.pet('pat');
      state.pet = res.pet;
      ui.petMsg = res.pet.message;
      spawnHearts(el);
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'pet-feed'(el) {
    try {
      const res = await api.pet('feed');
      state.pet = res.pet;
      ui.petMsg = res.pet.message;
      spawnHearts(el);
      if (res.pet.message.includes('已经喂过')) toast(res.pet.message);
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },

  async 'set-theme'(el) {
    try {
      const res = await api.saveSettings({ theme: el.dataset.theme });
      state = res.state;
      document.documentElement.dataset.theme = state.settings.theme;
      toast('换好新主题啦', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'export-backup'() {
    try {
      const res = await api.exportBackup();
      const a = document.createElement('a');
      a.href = '/api/backup/download?name=' + encodeURIComponent(res.filename);
      a.download = res.filename;
      document.body.appendChild(a); a.click(); a.remove();
      openBackupDoneModal(res);
    } catch (e) { toast(e.message, 'error'); }
  },
  'import-backup'() {
    const input = $('#import-input');
    if (input) { input.value = ''; input.click(); }
  },
  async 'open-folder'(el) {
    try { await api.openFolder(el.dataset.target || 'data'); }
    catch (e) { toast(e.message, 'error'); }
  },
  async 'win-min'() {
    try { await api.windowAction('min'); } catch (e) { /* ignore */ }
  },
  async 'win-max'() {
    try {
      const r = await api.windowAction('max');
      setWinMaxIcon(!!r.maximized);
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'win-close'() {
    try { await api.windowAction('close'); } catch (e) { /* ignore */ }
  },
  async 'quit-app'() {
    const ok = await uiConfirm('退出恋爱日志？', '所有回忆都已自动保存，下次打开还在。', '退出软件');
    if (!ok) return;
    try { await api.quit(); toast('正在退出…'); }
    catch (e) { toast(e.message, 'error'); }
  },

  /* city modal dynamic actions */
  'pick-hot'(el) {
    const c = cityPickByName(el.dataset.name);
    if (!c) return;
    modal.picked = { name: c.short || c.name, province: c.province, lng: c.lng, lat: c.lat };
    $('#picker-selected').innerHTML = `<div class="picker-selected">${esc(modal.picked.name)} <small>${esc(modal.picked.province)}</small></div>`;
    $('#picker-list').classList.add('hidden');
    $('#city-search').value = '';
  },
  'picker-pick'(el) {
    const c = modal.filtered[Number(el.dataset.idx)];
    if (!c) return;
    modal.picked = { name: c.short || c.name, province: c.province, lng: c.lng, lat: c.lat };
    $('#picker-selected').innerHTML = `<div class="picker-selected">${esc(modal.picked.name)} <small>${esc(modal.picked.province)}</small></div>`;
    $('#picker-list').classList.add('hidden');
  },
  'wish-pick-hot'(el) {
    const c = cityPickByName(el.dataset.name);
    if (!c) return;
    modal.picked = { name: c.short || c.name, province: c.province, lng: c.lng, lat: c.lat };
    $('#wish-picker-selected').innerHTML = `<div class="picker-selected">${esc(modal.picked.name)} <small>${esc(modal.picked.province)}</small></div>`;
    $('#wish-picker-list').classList.add('hidden');
  },
  'wish-picker-pick'(el) {
    const c = modal.filtered[Number(el.dataset.idx)];
    if (!c) return;
    modal.picked = { name: c.short || c.name, province: c.province, lng: c.lng, lat: c.lat };
    $('#wish-picker-selected').innerHTML = `<div class="picker-selected">${esc(modal.picked.name)} <small>${esc(modal.picked.province)}</small></div>`;
    $('#wish-picker-list').classList.add('hidden');
  },
  'modal-rate'(el) {
    modal.rating = Number(el.dataset.rating);
    $('#rate-picker').innerHTML = renderRatePicker();
  },
  'add-tag'(el) {
    const input = $('#city-tags');
    const cur = input.value.split(/[\s,，]+/).filter(Boolean);
    if (!cur.includes(el.dataset.tag)) cur.push(el.dataset.tag);
    input.value = cur.join(' ');
  },
  'add-memory-row'() {
    collectMemRows();
    modal.memories.push({ date: '', text: '' });
    $('#mem-rows').innerHTML = renderMemRows();
  },
  'remove-memory-row'(el) {
    collectMemRows();
    modal.memories.splice(Number(el.dataset.idx), 1);
    $('#mem-rows').innerHTML = renderMemRows();
  },
  'trigger-up'() { const i = $('#up-input'); if (i) i.click(); },
  'remove-pending'(el) {
    const i = Number(el.dataset.idx);
    URL.revokeObjectURL(modal.pendingFiles[i].url);
    modal.pendingFiles.splice(i, 1);
    $('#up-grid').innerHTML = renderUpGrid();
  },
  'trigger-edit-up'() { const i = $('#edit-up-input'); if (i) i.click(); },
  async 'modal-set-cover'(el) {
    const city = modal.editing;
    try {
      const res = await api.setCover(city.id, Number(el.dataset.photo));
      state = res.state;
      modal.editing = findCity(city.id);
      $('#edit-photo-grid').innerHTML = renderEditPhotos(modal.editing);
      toast('封面换好啦', 'success');
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'modal-delete-photo'(el) {
    const city = modal.editing;
    const ok = await uiConfirm('删除这张照片？', '照片会从这座城市和相册里移除，并先放进回收站，可以在「设置 → 回收站」里恢复。', '移到回收站', true);
    if (!ok) return;
    // confirm closed the modal; reopen city modal after deletion
    try {
      const res = await api.deletePhoto(Number(el.dataset.photo));
      state = res.state;
      toast('照片已移到回收站');
      openCityModal({ id: city.id });
    } catch (e) { toast(e.message, 'error'); openCityModal({ id: city.id }); }
  },
};

async function spawnHearts(el) {
  if (!el) return;
  const r = el.getBoundingClientRect();
  for (let i = 0; i < 7; i++) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'float-heart');
    const size = 14 + Math.random() * 14;
    svg.style.width = size + 'px'; svg.style.height = size + 'px';
    svg.style.left = (r.left + r.width / 2 + (Math.random() - 0.5) * 80) + 'px';
    svg.style.top = (r.top + (Math.random() - 0.5) * 16) + 'px';
    svg.style.setProperty('--dx', ((Math.random() - 0.5) * 90) + 'px');
    svg.style.animationDelay = (Math.random() * 0.25) + 's';
    svg.innerHTML = `<path d="${HEART}" fill="currentColor"/>`;
    document.body.appendChild(svg);
    setTimeout(() => svg.remove(), 1500);
  }
}

/* ───────────── forms ───────────── */
const forms = {
  async 'plan-form'(form) {
    const m = modal;
    const editing = m && m.editing;
    const payload = {
      id: editing ? editing.id : undefined,
      title: form.querySelector('[name=title]').value.trim(),
      date: form.querySelector('[name=date]').value,
      time: form.querySelector('[name=time]').value,
      place: form.querySelector('[name=place]').value.trim(),
      cityId: form.querySelector('[name=cityId]').value || null,
      note: form.querySelector('[name=note]').value.trim(),
    };
    if (!payload.title || !payload.date) { toast('名称和日期都要填哦', 'error'); return; }
    try {
      const res = await api.savePlan(payload);
      state = res.state;
      closeModal();
      toast(editing ? '计划已更新' : '已经加入我们的日历', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'daily-form'(form) {
    const d = dailyInfo();
    const ta = form.querySelector('[name=text]');
    const text = ta.value.trim();
    if (!text) { toast('先写下你的答案吧', 'error'); return; }
    const btn = form.querySelector('button[type=submit]');
    if (btn) btn.disabled = true;
    const queueIt = async () => {
      await queueDailyAnswer(d.me, text);
      toast('已离线保存，联网后会自动上传', 'success');
      renderView();
    };
    try {
      if (isOffline()) { await queueIt(); return; }
      const res = await api.dailyAnswer(d.me, text);
      state = res.state;
      toast(d.both || d.by[d.other] ? '答案揭晓啦' : '答案已提交，等 TA 来回答吧', 'success');
      renderView();
    } catch (e) {
      if (isNetworkError(e)) {
        try { await queueIt(); return; } catch (e2) { /* fall through */ }
      }
      toast(e.message, 'error');
      if (btn) btn.disabled = false;
    }
  },
  async 'wish-done-form'(form) {
    const m = modal;
    if (!m || m.type !== 'wish-done') return;
    const note = form.querySelector('[name=note]').value.trim();
    const cityId = form.querySelector('[name=cityId]').value;
    const btn = form.querySelector('button[type=submit]');
    if (btn) btn.disabled = true;
    try {
      const res = await api.setWishDone(m.wish.id, true, { note, cityId: cityId || null, photoId: m.photoId || null });
      state = res.state;
      spawnHearts(btn);
      closeModal();
      toast('心愿达成！已经记入回忆啦', 'success');
      if (ui.view === 'map') updateMapDynamic(); else renderView();
    } catch (e) {
      toast(e.message, 'error');
      if (btn) btn.disabled = false;
    }
  },
  async 'city-form'(form) {
    const m = modal;
    const editing = m.editing;
    if (!editing && !m.picked) { toast('先选一座城市吧', 'error'); return; }
    const date = form.querySelector('[name=date]').value;
    if (!date) { toast('选一下是哪一天去的', 'error'); return; }
    collectMemRows();
    const story = form.querySelector('[name=story]').value.trim();
    const tags = form.querySelector('#city-tags').value.split(/[\s,，]+/).map((s) => s.trim()).filter(Boolean);
    const payload = {
      id: editing ? editing.id : undefined,
      name: editing ? editing.name : m.picked.name,
      province: editing ? editing.province : m.picked.province,
      lng: editing ? editing.lng : m.picked.lng,
      lat: editing ? editing.lat : m.picked.lat,
      date, story, rating: m.rating, tags,
      memories: m.memories.filter((x) => x.text && x.text.trim()),
    };
    try {
      const btn = form.querySelector('button[type=submit]');
      if (btn) btn.disabled = true;
      const res = await api.saveCity(payload);
      state = res.state;
      const cityId = res.id;
      if (!editing && m.pendingFiles.length) {
        let done = 0;
        for (const f of m.pendingFiles) {
          const r2 = await api.uploadPhoto(cityId, f.file);
          state = r2.state;
          done++;
          toast(`正在收藏照片 ${done} / ${m.pendingFiles.length}`);
        }
        m.pendingFiles.forEach((f) => URL.revokeObjectURL(f.url));
      }
      closeModal();
      toast(editing ? '回忆已更新' : '这段回忆已经收藏进恋爱日志啦', 'success');
      ui.selectedCityId = cityId;
      ui.focusCity = !editing;
      ui.view = 'map';
      renderRail();
      renderView();
    } catch (e) {
      toast(e.message, 'error');
      const btn = form.querySelector('button[type=submit]');
      if (btn) btn.disabled = false;
    }
  },
  async 'note-modal-form'(form) {
    const author = form.querySelector('[name=author]').value;
    const cityId = form.querySelector('[name=city_id]').value;
    const text = form.querySelector('[name=text]').value.trim();
    if (!text) { toast('先写一句想说的话吧', 'error'); return; }
    const cid = cityId ? Number(cityId) : null;
    try {
      if (isOffline()) {
        await queueNoteItem({ author, text, cityId: cid });
        closeModal();
        toast('已离线保存，联网后会自动上传', 'success');
        if (ui.view === 'map') updateMapDynamic(); else renderView();
        return;
      }
      const res = await api.saveNote({ author, text, city_id: cid });
      state = res.state;
      closeModal();
      toast('情话已经贴上墙啦', 'success');
      if (ui.view === 'map') updateMapDynamic(); else renderView();
    } catch (e) {
      if (isNetworkError(e)) {
        try {
          await queueNoteItem({ author, text, cityId: cid });
          closeModal();
          toast('已离线保存，联网后会自动上传', 'success');
          if (ui.view === 'map') updateMapDynamic(); else renderView();
          return;
        } catch (e2) { /* fall through */ }
      }
      toast(e.message, 'error');
    }
  },
  async 'note-form'(form) {
    const author = form.querySelector('[name=author]').value;
    const cityId = form.querySelector('[name=city_id]').value;
    const text = form.querySelector('[name=text]').value.trim();
    if (!text) { toast('先写一句想说的话吧', 'error'); return; }
    const cid = cityId ? Number(cityId) : null;
    try {
      if (isOffline()) {
        await queueNoteItem({ author, text, cityId: cid });
        toast('已离线保存，联网后会自动上传', 'success');
        renderView();
        return;
      }
      const res = await api.saveNote({ author, text, city_id: cid });
      state = res.state;
      toast('情话已经贴上墙啦', 'success');
      renderView();
    } catch (e) {
      if (isNetworkError(e)) {
        try {
          await queueNoteItem({ author, text, cityId: cid });
          toast('已离线保存，联网后会自动上传', 'success');
          renderView();
          return;
        } catch (e2) { /* fall through */ }
      }
      toast(e.message, 'error');
    }
  },
  /* ── v1.9 duet forms ── */
  async 'ask-form'(form) {
    const asker = form.querySelector('[name=asker]').value;
    const text = form.querySelector('[name=text]').value.trim();
    if (!text) { toast('先写下你想问 TA 的问题吧', 'error'); return; }
    if (isOffline()) { toast('离线时暂时不能出题，联网后再试', 'error'); return; }
    try {
      const res = await api.saveAsk(asker, text);
      state = res.state;
      toast(`已经出好题啦，等 ${otherPerson(asker)} 来回答`, 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'ask-answer-form'(form) {
    const m = modal;
    if (!m || m.type !== 'ask-answer') return;
    const text = form.querySelector('[name=text]').value.trim();
    if (!text) { toast('答案不能为空呀', 'error'); return; }
    if (isOffline()) { toast('离线时暂时不能回答，联网后再试', 'error'); return; }
    try {
      const res = await api.answerAsk(m.ask.id, m.author, text);
      state = res.state;
      closeModal();
      toast('答案已经交给 TA 啦', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'box-form'(form) {
    const round = form.dataset.round || '';
    const author = form.querySelector('[name=author]').value;
    const text = form.querySelector('[name=text]').value.trim();
    if (!text) { toast('答案不能为空呀', 'error'); return; }
    if (isOffline()) { toast('离线时暂时不能抽盲盒，联网后再试', 'error'); return; }
    try {
      const res = await api.answerBox(round, author, text);
      state = res.state;
      ui.boxOpen = '';
      const r = ((state.box && state.box.rounds) || []).find((x) => x.uid === round);
      const n = r ? (r.answers || []).length : 0;
      toast(n >= 2 ? '两个人都答完啦，快看看 TA 的答案' : '答案已经封存，等 TA 答完一起揭晓', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'note-reply-form'(form) {
    const m = modal;
    if (!m || m.type !== 'note-reply') return;
    const text = form.querySelector('[name=text]').value.trim();
    if (!text) { toast('回信不能为空呀', 'error'); return; }
    if (isOffline()) { toast('离线时暂时不能回信，联网后再试', 'error'); return; }
    try {
      const res = await api.replyNote(m.note.id, m.author, text);
      state = res.state;
      closeModal();
      toast('悄悄话已经回给 TA 啦', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'anniv-form'(form) {
    const title = form.querySelector('[name=title]').value.trim();
    const lunar = form.querySelector('#anniv-lunar').checked;
    const yearly = form.querySelector('#anniv-yearly').checked;
    if (!title) { toast('名称和日期都要填哦', 'error'); return; }
    const payload = { id: modal.editing ? modal.editing.id : undefined, title };
    if (lunar) {
      payload.lunar = true;
      payload.lunarMonth = Number(form.querySelector('[name=lunarMonth]').value);
      payload.lunarDay = Number(form.querySelector('[name=lunarDay]').value);
      payload.yearly = true;
      if (modal.editing && modal.editing.date) payload.date = modal.editing.date;
    } else {
      const date = form.querySelector('[name=date]').value;
      if (!date) { toast('名称和日期都要填哦', 'error'); return; }
      payload.date = date;
      payload.yearly = yearly;
    }
    try {
      const res = await api.saveAnniversary(payload);
      state = res.state;
      closeModal();
      toast(lunar ? '农历纪念日已保存' : '纪念日已保存', 'success');
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'wish-city-form'(form) {
    const m = modal;
    if (m.wish) {
      // light up: open city modal prefilled
      const w = m.wish;
      closeModal();
      openCityModal({ prefill: { name: w.title, province: w.province, lng: w.lng, lat: w.lat } });
      return;
    }
    if (!m.picked) { toast('先选一座城市吧', 'error'); return; }
    try {
      const res = await api.saveWish({ kind: 'city', title: m.picked.name, province: m.picked.province, lng: m.picked.lng, lat: m.picked.lat });
      state = res.state;
      closeModal();
      toast('已经放进愿望地图啦', 'success');
      if (ui.view === 'map') updateMapDynamic(); else renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'todo-form'(form) {
    const title = form.querySelector('[name=title]').value.trim();
    if (!title) return;
    try {
      const res = await api.saveWish({ kind: 'todo', title });
      state = res.state;
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'profile-form'(form) {
    const recipient = form.querySelector('[name=recipient]').value.trim();
    const sender = form.querySelector('[name=sender]').value.trim();
    const startDate = form.querySelector('[name=startDate]').value;
    const petName = form.querySelector('[name=petName]').value.trim();
    if (!recipient || !sender || !startDate) { toast('称呼和日期都要填哦', 'error'); return; }
    try {
      const res = await api.saveSettings({ recipient, sender, startDate, petName });
      state = res.state;
      toast('资料已保存', 'success');
      renderRail();
      renderView();
    } catch (e) { toast(e.message, 'error'); }
  },
  async 'password-form'(form) {
    const pw1 = form.querySelector('[name=pw1]').value.trim();
    const pw2 = form.querySelector('[name=pw2]').value.trim();
    if (pw1.length < 4 || pw1.length > 12) { toast('密码需要 4 - 12 位', 'error'); return; }
    if (pw1 !== pw2) { toast('两次输入的密码不一样', 'error'); return; }
    try {
      const res = await api.saveSettings({ password: pw1 });
      state = res.state;
      toast('密码已修改，下次打开用新密码解锁', 'success');
      form.reset();
    } catch (e) { toast(e.message, 'error'); }
  },
};

/* ───────────── global bindings ───────────── */
function setWinMaxIcon(maximized) {
  const btn = $('.wbtn[data-action="win-max"]');
  if (!btn) return;
  btn.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#${maximized ? 'i-win-restore' : 'i-win-max'}"/></svg>`;
  btn.title = maximized ? '向下还原' : '最大化';
  btn.setAttribute('aria-label', btn.title);
}
async function initWindowControls() {
  try {
    const info = await api.windowInfo();
    if (!info || !info.managed) return;
    const bar = $('#winbar');
    if (!bar) return;
    bar.classList.remove('hidden');
    document.body.classList.add('desktop-shell');
    setWinMaxIcon(!!info.maximized);
  } catch (e) { /* plain browser mode: keep buttons hidden */ }
}

function bindGlobalEvents() {
  // the desktop host primes keyboard focus with a synthetic click at (44,40):
  // swallow it (and keep the current input focused) so it cannot close overlays
  document.addEventListener('mousedown', (e) => {
    if (e.target && e.target.closest && e.target.closest('#prime-sink')) {
      e.preventDefault();
      e.stopPropagation();
    }
  }, true);
  document.addEventListener('click', (e) => {
    if (e.target && e.target.closest && e.target.closest('#prime-sink')) return;
    const el = e.target.closest('[data-action]');
    if (el) {
      const name = el.dataset.action;
      if (name === 'modal-backdrop') { if (e.target === el && performance.now() - modalOpenedAt > 300) closeModal(); return; }
      const fn = actions[name];
      if (fn) fn(el, e);
      return;
    }
    const keyEl = e.target.closest('[data-key]');
    if (keyEl) { handleLockKey(keyEl.dataset.key); return; }
    // close search pop
    if (!e.target.closest('#map-search-box')) { const pop = $('#search-pop'); if (pop) pop.classList.add('hidden'); }
  });

  document.addEventListener('submit', (e) => {
    const form = e.target.closest('form[data-form]');
    if (!form) return;
    e.preventDefault();
    const fn = forms[form.dataset.form];
    if (fn) fn(form, e);
  });

  document.addEventListener('input', (e) => {
    const t = e.target;
    if (t.id === 'global-search') {
      const q = t.value.trim();
      const box = $('#search-results');
      if (!q) {
        if (box) box.innerHTML = '<div class="mem-empty">输入关键词试试，比如「杭州」「火锅」「跨年」</div>';
        renderSearchSuggest(suggestFor(''), '');
        return;
      }
      renderSearchSuggest(suggestFor(q), q);
      const seq = ++ui.searchSeq;
      clearTimeout(window.__searchTimer);
      window.__searchTimer = setTimeout(async () => {
        try {
          const rs = await api.search(q);
          if (seq === ui.searchSeq) renderSearchResults(rs, q);
        } catch (err) { if (box) box.innerHTML = `<div class="mem-empty">${esc(err.message)}</div>`; }
      }, 180);
      return;
    }
    if (t.id === 'book-title') { ui.bookTitle = t.value; return; }
    if (t.id === 'book-dedication') { ui.bookDedication = t.value; return; }
    if (t.id === 'map-search') {
      const q = t.value.trim().toLowerCase();
      const pop = $('#search-pop');
      if (!pop) return;
      const list = state.cities.filter((c) => c.name.toLowerCase().includes(q) || (c.province || '').toLowerCase().includes(q));
      if (!q) { pop.classList.add('hidden'); return; }
      pop.classList.remove('hidden');
      pop.innerHTML = list.length ? list.map((c) => {
        const cover = (c.photos || [])[0];
        return `<div class="sp-item" data-action="search-pick" data-id="${c.id}">
          ${cover ? `<img class="thumb" src="/media/thumbs/${cover.thumb}" alt="">` : `<div class="thumb"></div>`}
          <span>${esc(c.name)}</span><small>${esc(formatCN(c.date))}</small></div>`;
      }).join('') : `<div class="sp-item" style="color:var(--muted);cursor:default">没有找到相关城市</div>`;
      return;
    }
    if (t.id === 'city-search' && modal && modal.type === 'city') {
      modal.filtered = filterCities(t.value);
      const list = $('#picker-list');
      if (!list) return;
      list.classList.remove('hidden');
      list.innerHTML = modal.filtered.length ? modal.filtered.map((c, i) => `
        <div class="picker-item" data-action="picker-pick" data-idx="${i}"><span>${esc(c.short || c.name)}</span><small>${esc(c.province)}</small></div>`).join('')
        : `<div class="picker-item" style="cursor:default;color:var(--muted)">没有找到这座城市</div>`;
      return;
    }
    if (t.id === 'wish-city-search' && modal && modal.type === 'wish-city') {
      modal.filtered = filterCities(t.value);
      const list = $('#wish-picker-list');
      if (!list) return;
      list.classList.remove('hidden');
      list.innerHTML = modal.filtered.length ? modal.filtered.map((c, i) => `
        <div class="picker-item" data-action="wish-picker-pick" data-idx="${i}"><span>${esc(c.short || c.name)}</span><small>${esc(c.province)}</small></div>`).join('')
        : `<div class="picker-item" style="cursor:default;color:var(--muted)">没有找到这座城市</div>`;
      return;
    }
  });

  document.addEventListener('change', async (e) => {
    const t = e.target;
    if (t.id === 'up-input' && modal && modal.type === 'city') {
      for (const f of [...t.files]) {
        if (!f.type.startsWith('image/')) continue;
        modal.pendingFiles.push({ file: f, url: URL.createObjectURL(f) });
      }
      t.value = '';
      $('#up-grid').innerHTML = renderUpGrid();
      return;
    }
    if (t.id === 'edit-up-input' && modal && modal.editing) {
      const files = [...t.files];
      t.value = '';
      if (!files.length) return;
      const city = modal.editing;
      if (isOffline()) {
        try {
          for (const f of files) await queuePhotoItem(city.id, f);
          toast(`已离线保存 ${files.length} 张照片，联网后会自动上传`, 'success');
        } catch (err) { toast(err.message || '离线保存失败', 'error'); }
        return;
      }
      let done = 0;
      try {
        toast(`正在上传 ${files.length} 张照片…`);
        for (const f of files) {
          try {
            const res = await api.uploadPhoto(city.id, f);
            state = res.state;
            done++;
          } catch (err) {
            if (isNetworkError(err)) {
              for (const rest of files.slice(done)) await queuePhotoItem(city.id, rest);
              toast(`网络断了，剩下的 ${files.length - done} 张已离线保存，联网后自动上传`, 'success');
              return;
            }
            throw err;
          }
        }
        modal.editing = findCity(city.id);
        $('#edit-photo-grid').innerHTML = renderEditPhotos(modal.editing);
        toast('照片添加好啦', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'wish-done-city' && modal && modal.type === 'wish-done') {
      modal.cityId = t.value;
      modal.photoId = null;
      renderWishPhotoRow(t.value);
      return;
    }
    if (t.id === 'book-qa') {
      ui.bookQa = t.checked;
      return;
    }
    if (t.id === 'widget-opacity') {
      const v = Math.max(40, Math.min(100, Number(t.value) || 96));
      const lab = $('#widget-opacity-val');
      if (lab) lab.textContent = v + '%';
      try { const res = await api.saveSettings({ widgetOpacity: v }); state = res.state; }
      catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'widget-show-days' || t.id === 'widget-show-couple' || t.id === 'widget-show-note' || t.id === 'widget-show-daily') {
      const map = { 'widget-show-days': 'widgetShowDays', 'widget-show-couple': 'widgetShowCouple', 'widget-show-note': 'widgetShowNote', 'widget-show-daily': 'widgetShowDaily' };
      try { const res = await api.saveSettings({ [map[t.id]]: t.checked }); state = res.state; }
      catch (err) { toast(err.message, 'error'); t.checked = !t.checked; }
      return;
    }
    if (t.id === 'notify-toggle') {
      try {
        const res = await api.saveSettings({ notifyEnabled: t.checked });
        state = res.state;
        toast(t.checked ? '已开启系统通知' : '已关闭系统通知', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'autostart-toggle') {
      try {
        const res = await api.saveSettings({ autoStart: t.checked });
        state = res.state;
        toast(t.checked ? '已设置开机自动启动' : '已取消开机自动启动', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'notify-time') {
      try {
        const res = await api.saveSettings({ notifyTime: t.value || '20:00' });
        state = res.state;
        toast('每日一问提醒时间已改为 ' + (t.value || '20:00'), 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'sync-toggle') {
      try {
        const res = await api.saveSettings({ syncEnabled: t.checked });
        state = res.state;
        if (t.checked && !(state.sync && state.sync.dir)) toast('已开启自动同步，请再选择同步文件夹', 'success');
        else toast(t.checked ? '已开启自动同步' : '已关闭自动同步', 'success');
        renderView();
      } catch (err) { toast(err.message, 'error'); t.checked = !t.checked; }
      return;
    }
    if (t.id === 'sync-dir') {
      try {
        const res = await api.saveSettings({ syncDir: t.value.trim() });
        state = res.state;
        toast(t.value.trim() ? '同步文件夹已保存' : '已清空同步文件夹', 'success');
        renderView();
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'sync-device-name') {
      try {
        const res = await api.saveSettings({ syncDeviceName: t.value.trim() });
        state = res.state;
        toast('设备名称已保存', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'webdav-url' || t.id === 'webdav-user' || t.id === 'webdav-dir') {
      try {
        const payload = {};
        if (t.id === 'webdav-url') payload.webdavUrl = t.value.trim();
        if (t.id === 'webdav-user') payload.webdavUser = t.value.trim();
        if (t.id === 'webdav-dir') payload.webdavDir = t.value.trim() || '恋爱日志';
        const res = await api.saveSettings(payload);
        state = res.state;
        toast('WebDAV 设置已保存', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'webdav-insecure') {
      try {
        const res = await api.saveSettings({ webdavInsecure: t.checked });
        state = res.state;
        toast(t.checked ? '已允许自签名证书（仅对已保存的 WebDAV 地址生效）' : '已恢复证书校验', 'success');
      } catch (err) { toast(err.message, 'error'); t.checked = !t.checked; }
      return;
    }
    if (t.id === 'cloud-backup-toggle') {
      try {
        const res = await api.saveSettings({ cloudBackupEnabled: t.checked });
        state = res.state;
        toast(t.checked ? '已开启每天自动云端备份（保留最近 7 份）' : '已关闭自动云端备份', 'success');
        renderView();
      } catch (err) { toast(err.message, 'error'); t.checked = !t.checked; }
      return;
    }
    if (t.id === 'anniv-lunar') {
      const lf = $('#lunar-fields');
      const sf = $('#anniv-solar-field');
      const yl = $('#anniv-yearly');
      const lh = $('#lunar-hint');
      if (lf) lf.classList.toggle('hidden', !t.checked);
      if (sf) sf.classList.toggle('hidden', t.checked);
      if (lh) lh.style.display = t.checked ? '' : 'none';
      if (yl) { if (t.checked) yl.checked = true; yl.disabled = t.checked; }
      return;
    }
    if (t.id === 'webdav-pass') {
      const v = t.value.trim();
      if (!v) return;
      try {
        const res = await api.saveSettings({ webdavPass: v });
        state = res.state;
        t.value = '';
        t.placeholder = '已保存，留空则不修改';
        toast('WebDAV 应用密码已保存', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'lan-toggle') {
      try {
        const res = await api.saveSettings({ lanEnabled: t.checked });
        state = res.state;
        if (t.checked && !(state.lan && state.lan.enabled)) toast(state.lan && state.lan.error ? state.lan.error : '未能开启手机访问，请检查端口是否被占用', 'error');
        else toast(t.checked ? '已开启手机访问' : '已关闭手机访问', 'success');
        renderView();
      } catch (err) { toast(err.message, 'error'); t.checked = !t.checked; }
      return;
    }
    if (t.id === 'widget-toggle') {
      try {
        const res = await api.saveSettings({ widgetEnabled: t.checked });
        state = res.state;
        toast(t.checked ? '已开启桌面悬浮窗，看看桌面右下角～' : '已关闭桌面悬浮窗', 'success');
      } catch (err) { toast(err.message, 'error'); t.checked = !t.checked; }
      return;
    }
    if (t.id === 'reminders-toggle') {
      try {
        const res = await api.saveSettings({ remindersEnabled: t.checked });
        state = res.state;
        toast(t.checked ? '已开启纪念日提醒' : '已关闭纪念日提醒', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'pw-toggle') {
      try {
        const res = await api.saveSettings({ passwordEnabled: t.checked });
        state = res.state;
        toast(t.checked ? '已开启密码锁' : '已关闭密码锁', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.id === 'import-input') {
      const f = t.files && t.files[0];
      t.value = '';
      if (!f) return;
      const ok = await uiConfirm('导入备份？', '导入会覆盖当前的全部数据（导入前会自动备份当前数据到 backups 文件夹）。确定继续吗？', '导入并覆盖');
      if (!ok) return;
      try {
        toast('正在导入备份…');
        const st = await api.importBackup(f);
        state = st;
        document.documentElement.dataset.theme = state.settings.theme || 'rose';
        ui.selectedCityId = null;
        ui.view = 'map';
        toast('备份导入成功', 'success');
        renderRail();
        renderView();
      } catch (err) { toast(err.message, 'error'); }
    }
  });

  document.addEventListener('visibilitychange', () => { if (!document.hidden) syncDayIfNeeded(); });
  window.addEventListener('focus', syncDayIfNeeded);
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (!modal) openSearchModal();
      return;
    }
    if (lightbox) {
      if (e.key === 'Escape') closeLightbox();
      if (e.key === 'ArrowLeft') actions['lb-prev']();
      if (e.key === 'ArrowRight') actions['lb-next']();
      return;
    }
    if (e.key === 'Escape' && confirmResolver) { closeConfirm(false); return; }
    if (modal && modal.type === 'search' && e.target && e.target.id === 'global-search') {
      const items = ui.searchItems || [];
      const sug = $('#search-suggest');
      const open = sug && !sug.classList.contains('hidden') && items.length;
      if (open && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
        e.preventDefault();
        ui.searchActive = e.key === 'ArrowDown'
          ? (ui.searchActive + 1) % items.length
          : (ui.searchActive <= 0 ? items.length - 1 : ui.searchActive - 1);
        $$('.ss-item', sug).forEach((el, i) => el.classList.toggle('active', i === ui.searchActive));
        const act = sug.querySelector('.ss-item.active');
        if (act && act.scrollIntoView) act.scrollIntoView({ block: 'nearest' });
        return;
      }
      if (e.key === 'Enter') {
        e.preventDefault();
        if (open && ui.searchActive >= 0 && items[ui.searchActive]) {
          const s = items[ui.searchActive];
          if (s.type === 'city' && s.id) { pushSearchRecent(s.value); closeModal(); selectCity(s.id, true); return; }
          const input = $('#global-search');
          if (input) input.value = s.value;
          runGlobalSearch(s.value, true);
        } else {
          runGlobalSearch(e.target.value, true);
        }
        return;
      }
    }
    if (modal && e.key === 'Escape') { closeModal(); return; }
    if ((e.key === 'Enter' || e.key === ' ') && e.target && e.target.matches
        && e.target.matches('[data-action]')
        && !e.target.matches('button, a, input, textarea, select')) {
      e.preventDefault();
      e.target.click();
      return;
    }
    if (!$('#lock').classList.contains('hidden')) {
      if (/^[0-9]$/.test(e.key)) handleLockKey(e.key);
      else if (e.key === 'Backspace') handleLockKey('del');
      else if (e.key === 'Enter' && lockBuf.length === 4) submitLock();
    }
  });
}

/* ───────────── lock screen ───────────── */
function showLock(info) {
  lockBuf = '';
  const s = info || (state && state.settings) || {};
  const lock = $('#lock');
  lock.innerHTML = `
    <div class="lock-card">
      <div class="lock-avatars">
        <div class="av a">${esc(initial(s.recipient))}</div>
        <div class="av b">${esc(initial(s.sender))}</div>
        <div class="hrt">${heartSvg('')}</div>
      </div>
      <h2 class="serif">${esc(s.recipient)} <span class="rose">&amp;</span> ${esc(s.sender)}</h2>
      <div class="sub">${info && info.lanBlocked ? '手机访问前，请先在电脑上开启密码锁' : '输入我们的纪念日，打开恋爱日志'}</div>
      <div class="lock-dots" id="lock-dots"><i></i><i></i><i></i><i></i></div>
      <div class="err" id="lock-err">${info && info.lanBlocked ? '请在电脑端打开「设置 → 密码锁」开启密码锁后再用手机访问' : ''}</div>
      <div class="keypad">
        ${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button class="key" data-key="${n}">${n}</button>`).join('')}
        <button class="key soft" data-key="clear">清空</button>
        <button class="key" data-key="0">0</button>
        <button class="key soft" data-key="del">⌫</button>
      </div>
      <div class="hint">提示：我们的纪念日</div>
    </div>`;
  lock.classList.remove('hidden');
  $('#app').classList.add('hidden');
  updateLockDots();
}
function updateLockDots() {
  $$('#lock-dots i').forEach((el, i) => el.classList.toggle('on', i < lockBuf.length));
}
function handleLockKey(k) {
  if (k === 'del') lockBuf = lockBuf.slice(0, -1);
  else if (k === 'clear') lockBuf = '';
  else if (/^[0-9]$/.test(k) && lockBuf.length < 4) lockBuf += k;
  $('#lock-err').textContent = '';
  updateLockDots();
  if (lockBuf.length === 4) setTimeout(submitLock, 120);
}
async function submitLock() {
  if (lockBuf.length !== 4) return;
  try {
    const res = await api.unlock(lockBuf);
    if (res.valid) {
      state = res.state;
      document.documentElement.dataset.theme = state.settings.theme || 'rose';
      $('#lock').classList.add('hidden');
      $('#lock').innerHTML = '';
      enterApp();
    } else {
      const dots = $('#lock-dots');
      dots.classList.add('shake');
      $('#lock-err').textContent = res.error || '密码不对，再想想我们的纪念日～';
      setTimeout(() => { dots.classList.remove('shake'); lockBuf = ''; updateLockDots(); }, 420);
    }
  } catch (e) {
    if (await enterOfflineIfPossible()) return;
    $('#lock-err').textContent = e.message || '解锁失败';
    setTimeout(() => { lockBuf = ''; updateLockDots(); }, 700);
  }
}

/* ───────────── v1.7/v1.8 offline viewing + write outbox (service worker) ───────────── */
function isOffline() {
  return typeof navigator !== 'undefined' && navigator.onLine === false;
}
function isNetworkError(e) {
  return !!(e && (e.network || e.offline));
}
function updateOfflineBar() {
  const bar = $('#offline-bar');
  if (!bar) return;
  const off = isOffline();
  const n = ui.outboxCount || 0;
  if (!off && !n) {
    bar.classList.add('hidden');
    bar.innerHTML = '';
    return;
  }
  bar.classList.remove('hidden');
  if (off) {
    bar.innerHTML = `<span class="ob-dot"></span><span>离线模式：${n ? `已离线保存 ${n} 条，联网后自动上传` : '可以继续写每日一问、情话和添加照片，联网后自动上传'}</span>`
      + (n ? '<button class="ob-btn" type="button" data-action="open-outbox">查看</button>' : '');
  } else {
    bar.innerHTML = `<span class="ob-dot"></span><span>有 ${n} 条离线记录等待上传</span>`
      + '<button class="ob-btn" type="button" data-action="open-outbox">查看</button>'
      + '<button class="ob-btn" type="button" data-action="outbox-flush">立即上传</button>';
  }
}
async function refreshOutboxCount() {
  try { ui.outboxCount = await outbox.count(); } catch (e) { ui.outboxCount = 0; }
  updateOfflineBar();
  return ui.outboxCount;
}

// optimistic local copies so offline writes show up right away
async function queueDailyAnswer(author, text) {
  const d = dailyInfo();
  const date = d.date || todayStr();
  const qid = d.qid;
  await outbox.enqueue('daily', { author, text, date, qid });
  if (!state.daily) state.daily = { date, qid, answers: [], streak: 0, totalDays: 0, week: [] };
  const answers = (state.daily.answers || []).filter((a) => a.author !== author);
  answers.push({ author, text, created_at: new Date().toISOString(), pending: true });
  state.daily.answers = answers;
  state.daily.both = [state.settings.recipient, state.settings.sender].every(
    (who) => answers.some((a) => a.author === who && (a.text || '').trim()));
  await refreshOutboxCount();
}
async function queueNoteItem({ author, text, cityId }) {
  const clientId = outbox.uid('note');
  const date = todayStr();
  await outbox.enqueue('note', { author, text, date, city_id: cityId || null, client_id: clientId });
  const city = cityId ? findCity(cityId) : null;
  state.notes = state.notes || [];
  state.notes.unshift({
    id: -Date.now(), author, text, date, city_id: cityId || null,
    city_name: city ? city.name : '', pending: true,
  });
  await refreshOutboxCount();
}
async function queuePhotoItem(cityId, file, caption = '') {
  const clientId = outbox.uid('photo');
  await outbox.enqueue('photo', { cityId, caption, name: file.name || '', clientId }, file);
  await refreshOutboxCount();
}

function fmtOutboxTime(ms) {
  const d = new Date(Number(ms) || Date.now());
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
const OUTBOX_LABELS = { daily: '每日一问', note: '情话', moment: '回忆碎片', photo: '照片' };
function openOutboxModal() {
  modal = { type: 'outbox' };
  openModal(`${modalHead('离线待上传', 'i-upload')}
    <div class="modal-body">
      <div class="hint" style="font-size:12.5px;color:var(--muted)">离线时写下的每日一问、情话和照片会先保存在这台设备上，联网后自动上传；上传时会和另一台设备的内容自动合并，不会覆盖对方刚写的东西。</div>
      <div id="outbox-list" class="outbox-list"><div class="hint">正在读取…</div></div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-soft btn-sm left" data-action="modal-close" type="button">关闭</button>
      <button class="btn btn-primary btn-sm" data-action="outbox-flush" type="button">${icon('i-upload')}立即上传</button>
    </div>`, true);
  renderOutboxList();
}
async function renderOutboxList() {
  const box = $('#outbox-list');
  if (!box) return;
  const items = await outbox.all();
  if (!items.length) {
    box.innerHTML = '<div class="mem-empty">没有等待上传的离线记录</div>';
    return;
  }
  box.innerHTML = items.map((it) => {
    const p = it.payload || {};
    const title = OUTBOX_LABELS[it.kind] || it.kind;
    let text = '';
    if (it.kind === 'daily') text = `${p.date || ''} · ${p.author || ''}：${p.text || ''}`;
    else if (it.kind === 'note') text = `${p.author || ''}：${p.text || ''}`;
    else if (it.kind === 'moment') text = `${p.title || '回忆碎片'}：${p.text || ''}`;
    else if (it.kind === 'photo') text = `照片${p.name ? ' · ' + p.name : ''}`;
    return `<div class="outbox-item ${it.error ? 'err' : ''}">
      <div class="oi-head"><span class="tag">${esc(title)}</span><span class="oi-time">${esc(fmtOutboxTime(it.createdAt))}</span>
        <button class="oi-del" type="button" data-action="outbox-delete" data-id="${it.id}" title="不再上传">${icon('i-trash')}</button></div>
      <div class="oi-text">${esc(text)}</div>
      ${it.error ? `<div class="oi-err">${esc(it.error)}</div>` : ''}
    </div>`;
  }).join('');
}
async function flushOutbox(manual = false) {
  if (ui.outboxBusy) return;
  if (isOffline()) {
    if (manual) toast('现在没有网络，联网后会自动上传');
    return;
  }
  ui.outboxBusy = true;
  try {
    const before = await outbox.count();
    if (!before) { await refreshOutboxCount(); return; }
    if (manual) toast('正在上传离线记录…');
    const res = await outbox.flush();
    ui.outboxCount = res.remaining || 0;
    updateOfflineBar();
    if (res.uploaded) {
      try {
        state = await api.state();
        document.documentElement.dataset.theme = state.settings.theme || 'rose';
        if (!modal && !lightbox && !confirmResolver) { renderRail(); renderView(); }
      } catch (e) { /* the next refresh will pick it up */ }
      let msg = `已上传 ${res.uploaded} 条离线记录`;
      if (res.remaining) msg += `，还有 ${res.remaining} 条没上传`;
      toast(msg, 'success');
      // merge with the other device right away when two-device sync is enabled
      if (state && state.sync && state.sync.enabled) {
        try {
          const r = await api.syncNow();
          state = r.state;
          ui.syncSeen = (state.sync && state.sync.lastSyncAt) || '';
          if (!modal && !lightbox && !confirmResolver) renderView();
        } catch (e) { /* the background sync will retry on its own */ }
      }
    } else if (res.failed) {
      toast(`有 ${res.failed} 条离线记录上传失败，点顶部提示条查看`, 'error');
    } else if (manual) {
      toast('现在没有网络，稍后再试');
    }
  } catch (e) {
    if (manual) toast(e.message || '上传失败', 'error');
  } finally {
    ui.outboxBusy = false;
    await refreshOutboxCount();
  }
}
async function tryOfflineState() {
  try {
    if (!('caches' in window)) return null;
    const res = await caches.match('/api/state');
    if (!res) return null;
    const data = await res.json();
    return data && data.ok && data.state ? data.state : null;
  } catch (e) { return null; }
}
async function enterOfflineIfPossible() {
  if (!isOffline()) return false;
  const off = await tryOfflineState();
  if (!off) return false;
  state = off;
  document.documentElement.dataset.theme = state.settings.theme || 'rose';
  const lock = $('#lock');
  if (lock) { lock.classList.add('hidden'); lock.innerHTML = ''; }
  updateOfflineBar();
  enterApp();
  toast('离线模式：可以继续写每日一问、情话和添加照片，联网后自动上传');
  return true;
}
function initOfflineSupport() {
  window.addEventListener('online', () => {
    updateOfflineBar();
    toast('网络已恢复', 'success');
    flushOutbox();
  });
  window.addEventListener('offline', () => {
    updateOfflineBar();
    toast('现在没有网络，已切换为离线模式：可以继续写，联网后自动上传');
  });
  updateOfflineBar();
  refreshOutboxCount();
  try {
    if ('serviceWorker' in navigator && /^https?:$/.test(location.protocol)) {
      navigator.serviceWorker.register('/sw.js').catch(() => {});
    }
  } catch (e) { /* service worker is best-effort */ }
}

/* ───────────── boot ───────────── */
function applyDevHook() {
  const dev = new URLSearchParams(location.search).get('dev');
  if (!dev) return;
  if (dev === 'add-city') openCityModal();
  else if (dev === 'edit-city') openCityModal({ id: ui.selectedCityId || (state.cities[0] && state.cities[0].id) });
  else if (dev === 'note') openNoteModal({ city_id: ui.selectedCityId });
  else if (dev === 'anniv') openAnnivModal();
  else if (dev === 'wish-city') openCityWishModal();
  else if (dev === 'confirm') uiConfirm('删除这段回忆？', '「杭州」的 3 张照片、故事和回忆碎片都会一起删除，无法恢复。', '删除', true);
  else if (dev === 'lightbox') { const list = lightboxListFor(ui.selectedCityId || (state.cities[0] && state.cities[0].id)); openLightbox(list, 0); }
  else if (dev === 'backup') openBackupDoneModal({ path: state.dataDir + '\\backups\\恋爱日志备份_20261217_210000.zip', filename: 'x.zip', size: 1234567 });
}

function enterApp() {
  $('#app').classList.remove('hidden');
  updateOfflineBar();
  renderRail();
  renderView();
  startSyncWatch();
  refreshOutboxCount().then((n) => { if (n && !isOffline()) flushOutbox(); });
  setTimeout(maybeShowReminders, 450);
}

// poll the sync status; when the background sync merged something new from the
// other device, pull fresh state and refresh the current view
function startSyncWatch() {
  if (window.__syncTimer) clearInterval(window.__syncTimer);
  ui.syncSeen = (state.sync && state.sync.lastSyncAt) || '';
  window.__syncTimer = setInterval(async () => {
    if (document.hidden || !state || !state.sync || !state.sync.enabled) return;
    try {
      const st = await api.syncStatus();
      if (!st.lastAt || st.lastAt === ui.syncSeen) return;
      ui.syncSeen = st.lastAt;
      const sm = st.summary || {};
      if (!(sm.added || sm.updated || sm.deleted || sm.merged)) return;
      state = await api.state();
      if (!modal && !lightbox && !confirmResolver) {
        renderView();
        toast(`已同步对方的新内容：新增 ${sm.added || 0}，更新 ${sm.updated || 0}，删除 ${sm.deleted || 0}` + (sm.merged ? `，自动合并 ${sm.merged} 条` : '') + (sm.conflicts ? `，冲突 ${sm.conflicts} 条待处理` : ''), 'success');
      }
    } catch (e) { /* ignore polling errors */ }
  }, 15000);
}

function applyHash() {
  const h = (location.hash || '').replace(/^#\/?/, '');
  const [view, sub] = h.split('/');
  const valid = ['today', 'map', 'timeline', 'album', 'anniv', 'plan', 'wishes', 'notes', 'home', 'achievements', 'settings'];
  if (valid.includes(view)) ui.view = view;
  if (view === 'map' && sub) ui.selectedCityId = Number(sub) || null;
}

async function boot() {
  initOfflineSupport();
  // bind UI events before any network call so offline entry (even from the bootstrap
  // failure fallback) still gets working buttons and forms
  bindGlobalEvents();
  initWindowControls();
  applyHash();
  setInterval(tickClock, 1000);
  try {
    let info;
    try {
      info = await api.bootstrap();
    } catch (e) {
      if (await enterOfflineIfPossible()) return;
      throw e;
    }
    document.documentElement.dataset.theme = info.theme || 'rose';
    try { citiesData = await getCitiesData(); } catch (e) { citiesData = []; }
    try { ui.dailyAuthor = localStorage.getItem('olu_daily_author') || null; } catch (e) { /* ignore */ }
    if (info.passwordEnabled) {
      if (await enterOfflineIfPossible()) return;
      showLock(info);
      return;
    }
    if (info.lanBlocked) { showLock({ ...info, lanBlocked: true }); return; }
    const res = await api.unlock('');
    state = res.state;
    document.documentElement.dataset.theme = state.settings.theme || 'rose';
    enterApp();
    applyDevHook();
  } catch (e) {
    document.body.innerHTML = `<div style="padding:40px;font-family:sans-serif;color:#a33">启动失败：${esc(e.message)}</div>`;
  }
}

boot();
