// Offline 3D globe rendered with Canvas 2D (orthographic projection).
//   • world countries      : /assets/world.json        (Natural Earth 50m, public domain)
//   • China provinces      : /assets/china.json        (AMap DataV.GeoAtlas, 审图号 GS(2024)0650号)
//   • prefecture boundaries: /assets/prefectures.json  (地级市 / 自治州 / 地区 / 盟 / 直辖市与港澳的区)
//   • county boundaries    : /assets/counties/{adcode}.json  (区县，按地级行政区懒加载)
//   • world admin-1        : /assets/world_admin1.json        (国外一级行政区，GADM 4.1)
//   • world admin-2        : /assets/world_admin2/{ISO3}.json (国外二级行政区/区县，按国家懒加载)
//   • city coordinates     : /assets/cities.json       (370 cities, GCJ-02)
//
// The globe can be rotated 360° by dragging, zoomed with the wheel / buttons / double click,
// and drilled down from 全球 → 省级 → 地级 → 区县 (e.g. 桂林 → 阳朔).
const DEG = Math.PI / 180;
const TAU = Math.PI * 2;
const MAX_Z = 120;
const PREF_Z = 7.5;          // prefecture layer appears
const PREF_LABEL_Z = 9.5;    // prefecture labels appear
const COUNTY_Z = 30;         // county layer appears
const COUNTY_LABEL_Z = 32;   // county labels appear
const WORLD_ADM1_Z = 2.2;    // foreign first-level divisions appear
const WORLD_ADM1_LABEL_Z = 2.8;
const FOCUS_Z = 13;          // focus a city (prefecture scale)
const PROVINCE_Z = 2.8;      // 省级 preset
const PREF_VIEW_Z = 9.5;     // 地级 preset (no selection)
const COUNTY_VIEW_Z = 42;    // 区县 preset
const DEFAULT_LON = 105, DEFAULT_LAT = 20, DEFAULT_Z = 1;
const MAX_LAT = 89.5;
const HEART = 'M12 21s-7.5-4.8-7.5-10.4A4.1 4.1 0 0 1 12 8a4.1 4.1 0 0 1 7.5 2.6C19.5 16.2 12 21 12 21z';
const SKIP_COUNTY_PROVINCES = new Set(['北京市', '天津市', '上海市', '重庆市', '香港特别行政区', '澳门特别行政区', '台湾省']);

// ── module-level caches (shared across map instances) ────────
let _world = null, _china = null, _cities = null;
let _prefs = null, _prefsPromise = null;
const _countyCache = new Map();     // prefAdcode -> { state: 'ok'|'empty', features: [] }
const _countyPromises = new Map();
let _worldAdm1 = null, _worldAdm1Promise = null, _worldAdm2Has = new Set();
const _worldAdm2Cache = new Map();  // ISO3 -> { state, features }
const _worldAdm2Promises = new Map();

// ── small helpers ────────────────────────────────────────────
function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }
function normLon(lon) { return ((lon + 180) % 360 + 360) % 360 - 180; }
function vecFromLngLat(lng, lat) {
  const lam = lng * DEG, phi = lat * DEG, cp = Math.cos(phi);
  return [cp * Math.cos(lam), cp * Math.sin(lam), Math.sin(phi)];
}
function lngLatFromVec(x, y, z) {
  return [Math.atan2(y, x) / DEG, Math.asin(clamp(z, -1, 1)) / DEG];
}
function slerpVec(a, b, t) {
  const dot = clamp(a[0] * b[0] + a[1] * b[1] + a[2] * b[2], -1, 1);
  const ang = Math.acos(dot);
  if (ang < 1e-6) return [a[0], a[1], a[2]];
  const s = Math.sin(ang);
  const ka = Math.sin((1 - t) * ang) / s, kb = Math.sin(t * ang) / s;
  return [a[0] * ka + b[0] * kb, a[1] * ka + b[1] * kb, a[2] * ka + b[2] * kb];
}
function parseColor(c) {
  c = String(c || '').trim();
  if (c[0] === '#') {
    if (c.length === 4) c = '#' + c[1] + c[1] + c[2] + c[2] + c[3] + c[3];
    return [parseInt(c.slice(1, 3), 16) || 0, parseInt(c.slice(3, 5), 16) || 0, parseInt(c.slice(5, 7), 16) || 0];
  }
  const m = c.match(/rgba?\(([^)]+)\)/);
  if (m) { const p = m[1].split(',').map(Number); return [p[0] || 0, p[1] || 0, p[2] || 0]; }
  return [0, 0, 0];
}
function withAlpha(c, a) {
  const [r, g, b] = parseColor(c);
  return `rgba(${r},${g},${b},${a})`;
}
function escapeHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function shortProv(name) {
  return String(name || '').replace(/(壮族自治区|回族自治区|维吾尔自治区|自治区|特别行政区|省|市)$/g, '') || String(name || '');
}

// ── geometry conversion ──────────────────────────────────────
function makeRing(coords) {
  const n = coords.length;
  const ll = new Float32Array(n * 2);
  const v = new Float32Array(n * 3);
  let minLng = 1e9, minLat = 1e9, maxLng = -1e9, maxLat = -1e9;
  for (let i = 0; i < n; i++) {
    const lng = coords[i][0], lat = coords[i][1];
    ll[i * 2] = lng; ll[i * 2 + 1] = lat;
    const lam = lng * DEG, phi = lat * DEG, cp = Math.cos(phi);
    v[i * 3] = cp * Math.cos(lam); v[i * 3 + 1] = cp * Math.sin(lam); v[i * 3 + 2] = Math.sin(phi);
    if (lng < minLng) minLng = lng;
    if (lng > maxLng) maxLng = lng;
    if (lat < minLat) minLat = lat;
    if (lat > maxLat) maxLat = lat;
  }
  return { v, ll, bbox: [minLng, minLat, maxLng, maxLat] };
}

function buildPolys(g) {
  if (!g) return [];
  let polysRaw;
  if (g.t) polysRaw = g.t === 'M' ? g.c : [g.c];
  else polysRaw = g.type === 'MultiPolygon' ? g.coordinates : [g.coordinates];
  const polys = [];
  for (const poly of polysRaw || []) {
    const rings = [];
    for (const ring of poly || []) {
      if (ring && ring.length >= 4) rings.push(makeRing(ring));
    }
    if (rings.length) polys.push(rings);
  }
  return polys;
}

function geomBBox(polys) {
  let minLng = 1e9, minLat = 1e9, maxLng = -1e9, maxLat = -1e9;
  for (const poly of polys) for (const ring of poly) {
    const b = ring.bbox;
    if (b[0] < minLng) minLng = b[0];
    if (b[2] > maxLng) maxLng = b[2];
    if (b[1] < minLat) minLat = b[1];
    if (b[3] > maxLat) maxLat = b[3];
  }
  return [minLng, minLat, maxLng, maxLat];
}

function buildWorld(raw) {
  const out = [];
  for (const f of raw.features || []) {
    const polys = buildPolys(f.g);
    if (!polys.length) continue;
    const bbox = geomBBox(polys);
    const ctr = f.c || [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2];
    out.push({
      n: f.n || '', e: f.e || '', iso: f.i || '', k: f.k || 6, ctr,
      cvec: vecFromLngLat(ctr[0], ctr[1]), rad: Math.max(0.3, f.r || 1) * DEG,
      polys, bbox,
    });
  }
  return out;
}

function buildChina(raw) {
  const out = [];
  for (const f of raw.features || []) {
    if (!f.geometry) continue;
    const props = f.properties || {};
    const name = props.name || '';
    const polys = buildPolys(f.geometry);
    if (!polys.length) continue;
    const bbox = geomBBox(polys);
    let ctr = props.center || props.centroid;
    if (!ctr) ctr = [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2];
    const r = Math.max(bbox[2] - bbox[0], bbox[3] - bbox[1]) / 2;
    out.push({
      name, short: shortProv(name), ctr,
      cvec: vecFromLngLat(ctr[0], ctr[1]), rad: Math.max(0.2, r) * DEG, r,
      polys, bbox,
    });
  }
  return out;
}

function buildPrefs(raw) {
  const out = [];
  for (const f of raw.features || []) {
    const polys = buildPolys(f.g);
    if (!polys.length) continue;
    const bbox = geomBBox(polys);
    const ctr = f.ctr || [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2];
    out.push({
      a: f.a, n: f.n, s: f.s, p: f.p, pa: f.pa, c: f.c, ctr,
      cvec: vecFromLngLat(ctr[0], ctr[1]), rad: Math.max(0.05, f.r || 0.2) * DEG, r: f.r || 0.2,
      polys, bbox,
    });
  }
  return out;
}

function buildCounties(pref, raw) {
  const feats = [];
  for (const f of raw.features || []) {
    const polys = buildPolys(f.g);
    if (!polys.length) continue;
    const bbox = geomBBox(polys);
    const ctr = f.ctr || [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2];
    feats.push({
      a: f.a, n: f.n, s: f.s, ctr,
      cvec: vecFromLngLat(ctr[0], ctr[1]), rad: Math.max(0.03, f.r || 0.1) * DEG, r: f.r || 0.1,
      polys, bbox, pref,
    });
  }
  return feats;
}

function buildWorldAdm1(raw) {
  const out = [];
  for (const f of raw.features || []) {
    const polys = buildPolys(f.g);
    if (!polys.length) continue;
    const bbox = geomBBox(polys);
    const ctr = f.ctr || [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2];
    out.push({
      id: f.id, iso: f.i || '', n: f.n, s: f.s || f.n, c: f.c || '', ctr,
      cvec: vecFromLngLat(ctr[0], ctr[1]), rad: Math.max(0.03, f.r || 0.1) * DEG, r: f.r || 0.1,
      polys, bbox,
    });
  }
  return out;
}

function buildWorldAdm2(raw) {
  const out = [];
  const iso = raw.i || '', country = raw.c || '';
  for (const f of raw.features || []) {
    const polys = buildPolys(f.g);
    if (!polys.length) continue;
    const bbox = geomBBox(polys);
    const ctr = f.ctr || [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2];
    out.push({
      id: f.id, iso, country, n: f.n, s: f.s || f.n, p: f.p || '', ctr,
      cvec: vecFromLngLat(ctr[0], ctr[1]), rad: Math.max(0.008, f.r || 0.04) * DEG, r: f.r || 0.04,
      polys, bbox,
    });
  }
  return out;
}

// ── asset loaders ────────────────────────────────────────────
async function loadAssets() {
  const jobs = [];
  if (!_world) jobs.push(fetch('/assets/world.json').then((r) => r.json()).then((d) => { if (!_world) _world = buildWorld(d); }));
  if (!_china) jobs.push(fetch('/assets/china.json').then((r) => r.json()).then((d) => { if (!_china) _china = buildChina(d); }));
  if (!_cities) jobs.push(fetch('/assets/cities.json').then((r) => r.json()).then((d) => { if (!_cities) _cities = d.cities || []; }));
  if (jobs.length) await Promise.all(jobs);
  return { world: _world, china: _china, cities: _cities };
}

export async function getCitiesData() {
  if (!_cities) await loadAssets();
  return _cities;
}

function loadPrefectures() {
  if (_prefs) return Promise.resolve(_prefs);
  if (!_prefsPromise) {
    _prefsPromise = fetch('/assets/prefectures.json')
      .then((r) => r.json())
      .then((d) => { _prefs = buildPrefs(d); return _prefs; })
      .catch((err) => { _prefsPromise = null; throw err; });
  }
  return _prefsPromise;
}

function loadCountyData(pref) {
  const key = pref.a;
  const hit = _countyCache.get(key);
  if (hit) return Promise.resolve(hit);
  if (_countyPromises.has(key)) return _countyPromises.get(key);
  const p = fetch(`/assets/counties/${key}.json`)
    .then((r) => { if (!r.ok) throw new Error('no county data'); return r.json(); })
    .then((d) => {
      const feats = buildCounties(pref, d);
      const entry = { state: feats.length ? 'ok' : 'empty', features: feats };
      _countyCache.set(key, entry);
      _countyPromises.delete(key);
      return entry;
    })
    .catch(() => {
      const entry = { state: 'empty', features: [] };
      _countyCache.set(key, entry);
      _countyPromises.delete(key);
      return entry;
    });
  _countyPromises.set(key, p);
  return p;
}

function loadWorldAdmin1() {
  if (_worldAdm1) return Promise.resolve(_worldAdm1);
  if (!_worldAdm1Promise) {
    _worldAdm1Promise = fetch('/assets/world_admin1.json')
      .then((r) => { if (!r.ok) throw new Error('no admin1 data'); return r.json(); })
      .then((d) => {
        _worldAdm1 = buildWorldAdm1(d);
        _worldAdm2Has = new Set(d.c2 || []);
        return _worldAdm1;
      })
      .catch(() => { _worldAdm1 = []; _worldAdm2Has = new Set(); return _worldAdm1; });
  }
  return _worldAdm1Promise;
}

function loadWorldAdmin2(iso) {
  const hit = _worldAdm2Cache.get(iso);
  if (hit) return Promise.resolve(hit);
  if (_worldAdm2Promises.has(iso)) return _worldAdm2Promises.get(iso);
  const p = fetch(`/assets/world_admin2/${iso}.json`)
    .then((r) => { if (!r.ok) throw new Error('no admin2 data'); return r.json(); })
    .then((d) => {
      const feats = buildWorldAdm2(d);
      const entry = { state: feats.length ? 'ok' : 'empty', features: feats };
      _worldAdm2Cache.set(iso, entry);
      _worldAdm2Promises.delete(iso);
      return entry;
    })
    .catch(() => {
      const entry = { state: 'empty', features: [] };
      _worldAdm2Cache.set(iso, entry);
      _worldAdm2Promises.delete(iso);
      return entry;
    });
  _worldAdm2Promises.set(iso, p);
  return p;
}

// ── globe map ────────────────────────────────────────────────
export class ChinaMap {
  constructor(container, opts = {}) {
    this.container = container;
    this.opts = opts;
    this.lon = DEFAULT_LON; this.lat = DEFAULT_LAT; this.z = DEFAULT_Z;
    this.cw = 0; this.ch = 0; this.R = 200; this.dpr = 1;
    this.world = null; this.provinces = null; this.prefs = null;
    this._prefLoading = false;
    this.cam = null; this.pal = null; this._theme = '';
    this.selectedId = null; this.showRoute = true; this.showWishes = true;
    this.data = { cities: [], wishes: [] };
    this.markerEntries = []; this.popup = null;
    this.hover = null; this._downHit = null;
    this._countyByPref = new Map();   // prefAdcode -> county features (loaded)
    this._loadingCounty = new Set();
    this.visitedProv = new Set();
    this.visitedPref = new Map(); this.wishPref = new Map(); this.selPref = new Set();
    this.visitedCounty = new Map(); this.wishCounty = new Map(); this.selCounty = new Set();
    this._allLoadedCounties = [];
    this.worldAdm1 = null; this._worldAdm1Loading = false;
    this._worldAdm1ByIso = new Map();
    this._worldAdm2ByIso = new Map();
    this._loadingWorldAdm2 = new Set();
    this._loadedWorldAdm2 = [];
    this.visitedW1 = new Map(); this.wishW1 = new Map(); this.selW1 = new Set();
    this.visitedW2 = new Map(); this.wishW2 = new Map(); this.selW2 = new Set();
    this._routeLL = [];
    this._lastLevel = ''; this._lastZ = -1;
    this._raf = 0; this._inertiaRaf = 0; this._velX = 0; this._velY = 0;
    this._drag = null; this._pointers = new Map(); this._pinch = null;
    this._lastHoverCheck = 0;
    this._mo = null;
  }

  async init() {
    const { world, china } = await loadAssets();
    this.world = world;
    this.provinces = china;
    const canvas = document.createElement('canvas');
    canvas.className = 'globe-canvas';
    this.container.appendChild(canvas);
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');

    const tip = document.createElement('div');
    tip.className = 'pref-tip';
    this.container.appendChild(tip);
    this.tipEl = tip;

    const markers = document.createElement('div');
    markers.className = 'markers';
    this.container.appendChild(markers);
    this.markersEl = markers;

    this._bindEvents();
    this.resize();
    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(this.container);
    try {
      this._mo = new MutationObserver(() => this._scheduleDraw());
      this._mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    } catch (e) { /* ignore */ }
    this._notify();
    setTimeout(() => { this._ensurePrefs().catch(() => {}); }, 400);
  }

  resize() {
    const r = this.container.getBoundingClientRect();
    if (!r.width || !r.height) return;
    this.cw = r.width; this.ch = r.height;
    this.R = Math.min(this.cw, this.ch) * 0.40;
    this.dpr = Math.min(2, window.devicePixelRatio || 1);
    if (this.canvas) {
      this.canvas.width = Math.max(1, Math.round(this.cw * this.dpr));
      this.canvas.height = Math.max(1, Math.round(this.ch * this.dpr));
    }
    this._scheduleDraw();
  }

  // ── view state ─────────────────────────────────────────────
  level() {
    if (this.z < 1.8) return 'globe';
    if (this.z < PREF_Z) return 'province';
    if (this.z < COUNTY_Z) return 'prefecture';
    return 'county';
  }

  _scheduleDraw() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => { this._raf = 0; this._draw(); });
  }

  _notify() {
    const lv = this.level();
    if (lv !== this._lastLevel || Math.abs(this.z - this._lastZ) > 0.0005) {
      this._lastLevel = lv; this._lastZ = this.z;
      this.container.dataset.level = lv;
      this.container.dataset.z = this.z.toFixed(2);
      if (this.opts.onViewChange) this.opts.onViewChange({ z: this.z, level: lv, lon: this.lon, lat: this.lat });
    }
  }

  _afterChange() {
    this._notify();
    this._scheduleDraw();
  }

  _setCenter(lng, lat) {
    this.lon = normLon(lng);
    this.lat = clamp(lat, -MAX_LAT, MAX_LAT);
  }

  _rotateByPixels(dx, dy) {
    const kpx = this.R * this.z;
    if (!kpx) return;
    const cosLat = Math.max(0.18, Math.cos(this.lat * DEG));
    this.lon = normLon(this.lon - (dx / (kpx * cosLat)) / DEG);
    this.lat = clamp(this.lat + (dy / kpx) / DEG, -MAX_LAT, MAX_LAT);
  }

  zoomAt(mx, my, factor) {
    const nz = clamp(this.z * factor, 1, MAX_Z);
    if (Math.abs(nz - this.z) < 1e-4) return;
    this._stopInertia();
    const kOld = this.R * this.z;
    if (this.cam && kOld > 0) {
      const dx = mx - this.cam.cx, dyUp = this.cam.cy - my;
      const rOld = Math.hypot(dx, dyUp) / kOld;
      if (rOld > 1e-4 && rOld < 1) {
        const geo = this._unproject(mx, my);
        if (geo) {
          // Exact north-up orthographic anchor: find the new centre so that the
          // geographic point under the cursor keeps the same screen offset.
          const P = vecFromLngLat(geo[0], geo[1]);
          const kN = this.R * nz;
          let u = dx / kN, v = dyUp / kN;
          const rr = Math.hypot(u, v);
          if (rr >= 0.999) { u *= 0.999 / rr; v *= 0.999 / rr; }
          const w = Math.sqrt(Math.max(0, 1 - u * u - v * v));
          const Rxy = Math.hypot(P[0], P[1]);
          if (Rxy > 1e-6) {
            const lng2 = Math.atan2(P[1], P[0]) - Math.asin(clamp(u / Rxy, -1, 1));
            const A = Math.sqrt(Math.max(0, Rxy * Rxy - u * u));
            const L2 = A * A + P[2] * P[2];
            const cp = (A * w + P[2] * v) / L2;
            const sp = (P[2] * w - A * v) / L2;
            const lat2 = Math.atan2(sp, cp);
            this._setCenter(lng2 / DEG, lat2 / DEG);
          }
        }
      }
    }
    this.z = nz;
    this._clearHover();
    this._afterChange();
  }

  zoomIn() { this.zoomAt(this.cw / 2, this.ch / 2, 1.5); }
  zoomOut() { this.zoomAt(this.cw / 2, this.ch / 2, 1 / 1.5); }

  reset() {
    this._stopInertia();
    this.lon = DEFAULT_LON; this.lat = DEFAULT_LAT; this.z = DEFAULT_Z;
    this._clearHover();
    this._afterChange();
  }

  zoomToLevel(target) {
    const sel = this.data.cities.find((c) => c.id === this.selectedId);
    this._stopInertia();
    if (target === 'globe') { this.reset(); return; }
    if (target === 'province') {
      this.z = PROVINCE_Z;
      if (sel && sel.lng != null) this._setCenter(sel.lng, sel.lat); else this._setCenter(105, 35);
    } else if (target === 'prefecture') {
      if (sel && sel.lng != null) { this.z = FOCUS_Z; this._setCenter(sel.lng, sel.lat); }
      else this.z = PREF_VIEW_Z;
    } else if (target === 'county') {
      this.z = COUNTY_VIEW_Z;
      if (sel && sel.lng != null) this._setCenter(sel.lng, sel.lat);
    } else if (typeof target === 'number') {
      this.z = clamp(target, 1, MAX_Z);
    }
    this._clearHover();
    this._afterChange();
  }

  focusCity(id) {
    const m = this.markerEntries.find((x) => x.id === id && !x.wish);
    if (!m) return;
    this._stopInertia();
    this.z = Math.max(this.z, FOCUS_Z);
    this._setCenter(m.lng, m.lat);
    this._clearHover();
    this._afterChange();
  }

  /** Center the globe on any geographic point (lng/lat in degrees), optionally setting zoom. */
  focusLngLat(lng, lat, z) {
    this._stopInertia();
    if (z != null) this.z = clamp(z, 1, MAX_Z);
    this._setCenter(lng, lat);
    this._clearHover();
    this._afterChange();
  }

  // ── projection helpers ─────────────────────────────────────
  _projectLL(cam, lng, lat) {
    const lam = lng * DEG, phi = lat * DEG, cp = Math.cos(phi), sp = Math.sin(phi);
    const wx = cp * Math.cos(lam), wy = cp * Math.sin(lam), wz = sp;
    const x = cam.m00 * wx + cam.m01 * wy + cam.m02 * wz;
    const y = cam.m10 * wx + cam.m11 * wy + cam.m12 * wz;
    const zz = cam.m20 * wx + cam.m21 * wy + cam.m22 * wz;
    return [cam.cx + cam.k * x, cam.cy - cam.k * y, zz];
  }

  _projectVec(cam, wx, wy, wz) {
    const x = cam.m00 * wx + cam.m01 * wy + cam.m02 * wz;
    const y = cam.m10 * wx + cam.m11 * wy + cam.m12 * wz;
    const zz = cam.m20 * wx + cam.m21 * wy + cam.m22 * wz;
    return [cam.cx + cam.k * x, cam.cy - cam.k * y, zz];
  }

  /** Public helper (also used by tests): screen position of a geographic point. */
  project(lng, lat) {
    if (!this.cam) return null;
    const p = this._projectLL(this.cam, lng, lat);
    return { x: p[0], y: p[1], z: p[2], front: p[2] > 0 };
  }

  _unproject(sx, sy) {
    const cam = this.cam;
    if (!cam || !cam.k) return null;
    const u = (sx - cam.cx) / cam.k, v = (cam.cy - sy) / cam.k;
    const r2 = u * u + v * v;
    if (r2 > 1) return null;
    const w = Math.sqrt(Math.max(0, 1 - r2));
    const sl = Math.sin(this.lon * DEG), cl = Math.cos(this.lon * DEG);
    const sp = Math.sin(this.lat * DEG), cp = Math.cos(this.lat * DEG);
    const wx = u * (-sl) + v * (-sp * cl) + w * (cp * cl);
    const wy = u * cl + v * (-sp * sl) + w * (cp * sl);
    const wz = v * cp + w * sp;
    return lngLatFromVec(wx, wy, wz);
  }

  // ── layers / states ────────────────────────────────────────
  async _ensurePrefs() {
    if (this.prefs || this._prefLoading) return;
    this._prefLoading = true;
    try {
      this.prefs = await loadPrefectures();
      this._computeStates();
      this._scheduleDraw();
    } finally {
      this._prefLoading = false;
    }
  }

  async _ensureWorldAdm1() {
    if (this.worldAdm1 || this._worldAdm1Loading) return;
    this._worldAdm1Loading = true;
    try {
      const list = await loadWorldAdmin1();
      this.worldAdm1 = list;
      this._worldAdm1ByIso = new Map();
      for (const f of list) {
        let arr = this._worldAdm1ByIso.get(f.iso);
        if (!arr) { arr = []; this._worldAdm1ByIso.set(f.iso, arr); }
        arr.push(f);
      }
      this._computeStates();
      this._scheduleDraw();
    } finally {
      this._worldAdm1Loading = false;
    }
  }

  _countryAt(lng, lat) {
    if (!this.world) return null;
    for (const f of this.world) {
      if (!f.iso) continue;
      if (this._pointInFeature(f, lng, lat)) return f;
    }
    return null;
  }

  _adm1ForPoint(lng, lat) {
    if (!this._worldAdm1ByIso.size) return null;
    const cf = this._countryAt(lng, lat);
    if (!cf) return null;
    const list = this._worldAdm1ByIso.get(cf.iso);
    if (!list || !list.length) return null;
    for (const f of list) if (this._pointInFeature(f, lng, lat)) return f;
    let best = null, bd = Infinity;
    const cosLat = Math.cos(lat * DEG);
    for (const f of list) {
      const d = Math.hypot((f.ctr[0] - lng) * cosLat, f.ctr[1] - lat);
      if (d < bd) { bd = d; best = f; }
    }
    return best && bd < 0.5 ? best : null;
  }

  _adm2ForPoint(lng, lat) {
    if (!this._worldAdm2ByIso.size) return null;
    const cf = this._countryAt(lng, lat);
    if (!cf) return null;
    const list = this._worldAdm2ByIso.get(cf.iso);
    if (!list || !list.length) return null;
    for (const f of list) if (this._pointInFeature(f, lng, lat)) return f;
    let best = null, bd = Infinity;
    const cosLat = Math.cos(lat * DEG);
    for (const f of list) {
      const d = Math.hypot((f.ctr[0] - lng) * cosLat, f.ctr[1] - lat);
      if (d < bd) { bd = d; best = f; }
    }
    return best && bd < 0.12 ? best : null;
  }

  _ensureWorldAdm2ForView() {
    if (!this.worldAdm1 || !this.worldAdm1.length || !this.cam || !_worldAdm2Has.size) return;
    const C = this.cam.cvec;
    const lim = Math.min(Math.PI, this.thetaV + 0.02);
    const cands = [];
    const seen = new Set();
    const addIso = (iso, pri, dist) => {
      if (!iso || !_worldAdm2Has.has(iso) || seen.has(iso)) return;
      if (this._worldAdm2ByIso.has(iso) || this._loadingWorldAdm2.has(iso)) return;
      seen.add(iso);
      cands.push({ iso, pri, dist });
    };
    for (const f of this.world) {
      if (!f.iso || !_worldAdm2Has.has(f.iso)) continue;
      const dot = clamp(C[0] * f.cvec[0] + C[1] * f.cvec[1] + C[2] * f.cvec[2], -1, 1);
      const ang = Math.acos(dot);
      if (ang > lim + Math.min(f.rad, 0.35)) continue;
      addIso(f.iso, 0, ang);
    }
    const cLL = lngLatFromVec(C[0], C[1], C[2]);
    const cf = this._countryAt(cLL[0], cLL[1]);
    if (cf) addIso(cf.iso, 2, 0);
    const sel = this.data.cities.find((c) => c.id === this.selectedId);
    if (sel && sel.lng != null && sel.lat != null) {
      const sf = this._countryAt(sel.lng, sel.lat);
      if (sf) addIso(sf.iso, 3, 0);
    }
    cands.sort((a, b) => b.pri - a.pri || a.dist - b.dist);
    for (const c of cands.slice(0, 3)) this._loadWorldAdm2(c.iso);
  }

  _loadWorldAdm2(iso) {
    this._loadingWorldAdm2.add(iso);
    loadWorldAdmin2(iso).then((entry) => {
      this._loadingWorldAdm2.delete(iso);
      this._worldAdm2ByIso.set(iso, entry.features);
      for (const f of entry.features) this._loadedWorldAdm2.push(f);
      this._computeStates();
      this._scheduleDraw();
    });
  }

  _prefsForPlace(place) {
    const feats = this.prefs;
    if (!feats || !feats.length) return [];
    const nm = String(place.name || place.title || '').trim();
    const prov = String(place.province || '').trim();
    const list = _cities || [];
    let code = null;
    if (nm) {
      const cands = list.filter((c) => c.short === nm || c.name === nm);
      const hit = cands.find((c) => c.province === prov) || cands[0];
      if (hit) code = hit.adcode;
      else {
        const n2 = nm.replace(/(特别行政区|自治州|自治县|自治旗|地区|新区|林区|盟|市|区|县|旗)$/g, '');
        const hit2 = list.find((c) => c.short === n2 && (!prov || c.province === prov)) || list.find((c) => c.short === n2);
        if (hit2) code = hit2.adcode;
      }
    }
    if (code != null) {
      const byC = feats.filter((f) => f.c === code);
      if (byC.length) return byC;
      const byA = feats.filter((f) => f.a === code);
      if (byA.length) return byA;
    }
    // fallback: nearest prefecture centroid (custom / manually typed / county-level names)
    if (place.lng != null && place.lat != null) {
      let best = null, bd = Infinity;
      const cosLat = Math.cos(place.lat * DEG);
      for (const f of feats) {
        const d = Math.hypot((f.ctr[0] - place.lng) * cosLat, f.ctr[1] - place.lat);
        if (d < bd) { bd = d; best = f; }
      }
      if (best && bd < 1.6) return [best];
    }
    return [];
  }

  _countiesForPlace(place) {
    const list = this._allLoadedCounties;
    if (!list || !list.length) return [];
    const nm = String(place.name || place.title || '').trim();
    if (!nm) return [];
    const prov = String(place.province || '').trim();
    const n2 = nm.replace(/(特别行政区|自治州|自治县|自治旗|地区|新区|林区|盟|市|区|县|旗)$/g, '');
    const match = (f) => f.s === nm || f.n === nm || f.s === n2;
    let hits = prov ? list.filter((f) => match(f) && f.pref.p === prov) : [];
    if (!hits.length) hits = list.filter(match);
    if (!hits.length) return [];
    if (hits.length > 1 && place.lng != null && place.lat != null) {
      const cosLat = Math.cos(place.lat * DEG);
      hits.sort((a, b) => Math.hypot((a.ctr[0] - place.lng) * cosLat, a.ctr[1] - place.lat) - Math.hypot((b.ctr[0] - place.lng) * cosLat, b.ctr[1] - place.lat));
    }
    return [hits[0]];
  }

  _computeStates() {
    this.visitedProv = new Set();
    this.visitedPref = new Map(); this.wishPref = new Map();
    this.visitedCounty = new Map(); this.wishCounty = new Map();
    for (const c of this.data.cities) if (c.province) this.visitedProv.add(c.province);
    for (const c of this.data.cities) {
      for (const f of this._prefsForPlace(c)) if (!this.visitedPref.has(f.a)) this.visitedPref.set(f.a, c);
    }
    if (this.showWishes) {
      for (const w of this.data.wishes) {
        if (w.kind !== 'city' || w.done) continue;
        for (const f of this._prefsForPlace(w)) {
          if (!this.visitedPref.has(f.a) && !this.wishPref.has(f.a)) this.wishPref.set(f.a, w);
        }
      }
    }
    this._allLoadedCounties = [];
    for (const feats of this._countyByPref.values()) for (const f of feats) this._allLoadedCounties.push(f);
    if (this._allLoadedCounties.length) {
      for (const c of this.data.cities) {
        for (const f of this._countiesForPlace(c)) if (!this.visitedCounty.has(f.a)) this.visitedCounty.set(f.a, c);
      }
      if (this.showWishes) {
        for (const w of this.data.wishes) {
          if (w.kind !== 'city' || w.done) continue;
          for (const f of this._countiesForPlace(w)) {
            if (!this.visitedCounty.has(f.a) && !this.wishCounty.has(f.a)) this.wishCounty.set(f.a, w);
          }
        }
      }
    }
    this.visitedW1 = new Map(); this.wishW1 = new Map();
    this.visitedW2 = new Map(); this.wishW2 = new Map();
    const chinaProvs = new Set((this.provinces || []).map((p) => p.name));
    const isForeign = (c) => c && c.lng != null && c.lat != null && !chinaProvs.has(String(c.province || ''));
    if (this.worldAdm1 && this.worldAdm1.length) {
      for (const c of this.data.cities) {
        if (!isForeign(c)) continue;
        const f = this._adm1ForPoint(c.lng, c.lat);
        if (f && !this.visitedW1.has(f.id)) this.visitedW1.set(f.id, c);
      }
      if (this.showWishes) {
        for (const w of this.data.wishes) {
          if (w.kind !== 'city' || w.done || !isForeign(w)) continue;
          const f = this._adm1ForPoint(w.lng, w.lat);
          if (f && !this.visitedW1.has(f.id) && !this.wishW1.has(f.id)) this.wishW1.set(f.id, w);
        }
      }
    }
    if (this._worldAdm2ByIso.size) {
      for (const c of this.data.cities) {
        if (!isForeign(c)) continue;
        const f = this._adm2ForPoint(c.lng, c.lat);
        if (f && !this.visitedW2.has(f.id)) this.visitedW2.set(f.id, c);
      }
      if (this.showWishes) {
        for (const w of this.data.wishes) {
          if (w.kind !== 'city' || w.done || !isForeign(w)) continue;
          const f = this._adm2ForPoint(w.lng, w.lat);
          if (f && !this.visitedW2.has(f.id) && !this.wishW2.has(f.id)) this.wishW2.set(f.id, w);
        }
      }
    }
    this.selPref = new Set();
    this.selCounty = new Set();
    this.selW1 = new Set();
    this.selW2 = new Set();
    const sel = this.data.cities.find((c) => c.id === this.selectedId);
    if (sel) {
      for (const f of this._prefsForPlace(sel)) this.selPref.add(f.a);
      for (const f of this._countiesForPlace(sel)) this.selCounty.add(f.a);
      if (isForeign(sel)) {
        const f1 = this._adm1ForPoint(sel.lng, sel.lat);
        if (f1) this.selW1.add(f1.id);
        const f2 = this._adm2ForPoint(sel.lng, sel.lat);
        if (f2) this.selW2.add(f2.id);
      }
    }
  }

  _featureVisible(f, cam) {
    const C = cam.cvec;
    const lim = this.thetaV + f.rad + 0.06;
    if (lim >= Math.PI) return true;
    const dot = C[0] * f.cvec[0] + C[1] * f.cvec[1] + C[2] * f.cvec[2];
    return dot >= Math.cos(lim) - 0.02;
  }

  _prefHasCounties(f) {
    return f.a === f.c && !SKIP_COUNTY_PROVINCES.has(f.p);
  }

  _ensureCountiesForView() {
    if (!this.prefs || !this.cam) return;
    const C = this.cam.cvec;
    const lim = Math.min(Math.PI, this.thetaV + 0.035);
    const cands = [];
    const add = (f, pri) => {
      if (!f || !this._prefHasCounties(f)) return;
      if (this._countyByPref.has(f.a) || this._loadingCounty.has(f.a)) return;
      if (cands.some((c) => c.f === f)) return;
      const dot = clamp(C[0] * f.cvec[0] + C[1] * f.cvec[1] + C[2] * f.cvec[2], -1, 1);
      cands.push({ f, pri, dist: Math.acos(dot) });
    };
    // prefectures whose centroid is inside the viewport cone
    for (const f of this.prefs) {
      const dot = clamp(C[0] * f.cvec[0] + C[1] * f.cvec[1] + C[2] * f.cvec[2], -1, 1);
      if (Math.acos(dot) > lim) continue;
      add(f, 0);
    }
    // prefecture under the view center (handles large prefectures whose centroid is off-screen)
    const cLL = lngLatFromVec(C[0], C[1], C[2]);
    for (const f of this.prefs) {
      if (this._prefHasCounties(f) && this._pointInFeature(f, cLL[0], cLL[1])) add(f, 2);
    }
    // selected city's prefecture always gets county boundaries
    const sel = this.data.cities.find((c) => c.id === this.selectedId);
    if (sel) for (const f of this._prefsForPlace(sel)) add(f, 3);
    cands.sort((a, b) => b.pri - a.pri || a.dist - b.dist);
    for (const c of cands.slice(0, 4)) {
      const f = c.f;
      this._loadingCounty.add(f.a);
      loadCountyData(f).then((entry) => {
        this._loadingCounty.delete(f.a);
        this._countyByPref.set(f.a, entry.features);
        this._computeStates();
        this._scheduleDraw();
      });
    }
  }

  // ── drawing: path tracing with horizon clipping ────────────
  _traceRing(ctx, ring, cam) {
    const v = ring.v, n = v.length / 3;
    const { cx, cy, k, m00, m01, m02, m10, m11, m12, m20, m21, m22 } = cam;
    let any = false;
    let started = false;
    let px = 0, py = 0, pz = 0;
    for (let i = 0; i < n; i++) {
      const wx = v[i * 3], wy = v[i * 3 + 1], wz = v[i * 3 + 2];
      const x = m00 * wx + m01 * wy + m02 * wz;
      const y = m10 * wx + m11 * wy + m12 * wz;
      const zz = m20 * wx + m21 * wy + m22 * wz;
      if (i === 0) {
        px = x; py = y; pz = zz;
        if (zz >= 0) { ctx.moveTo(cx + k * x, cy - k * y); started = true; any = true; }
        continue;
      }
      if (zz >= 0) {
        if (!started) {
          if (pz < 0) {
            const t = pz / (pz - zz);
            let ix = px + (x - px) * t, iy = py + (y - py) * t;
            const len = Math.hypot(ix, iy) || 1;
            ctx.moveTo(cx + k * ix / len, cy - k * iy / len);
            any = true;
          } else {
            ctx.moveTo(cx + k * x, cy - k * y);
            any = true;
          }
          started = true;
        } else if (pz < 0) {
          const t = pz / (pz - zz);
          let ix = px + (x - px) * t, iy = py + (y - py) * t;
          const len = Math.hypot(ix, iy) || 1;
          ctx.lineTo(cx + k * ix / len, cy - k * iy / len);
        }
        ctx.lineTo(cx + k * x, cy - k * y);
      } else if (started && pz >= 0) {
        const t = pz / (pz - zz);
        let ix = px + (x - px) * t, iy = py + (y - py) * t;
        const len = Math.hypot(ix, iy) || 1;
        ctx.lineTo(cx + k * ix / len, cy - k * iy / len);
        ctx.closePath();
        started = false;
      }
      px = x; py = y; pz = zz;
    }
    if (started) ctx.closePath();
    return any;
  }

  _traceFeature(ctx, polys, cam) {
    let any = false;
    for (const poly of polys) for (const ring of poly) {
      if (this._traceRing(ctx, ring, cam)) any = true;
    }
    return any;
  }

  // ── drawing: scene ─────────────────────────────────────────
  _syncPalette() {
    const theme = document.documentElement.dataset.theme || 'rose';
    if (this._theme === theme && this.pal) return;
    const cs = getComputedStyle(document.documentElement);
    const v = (name, fb) => (cs.getPropertyValue(name).trim() || fb);
    this.pal = {
      ocean1: v('--map-ocean1', '#FBE6F2'), ocean2: v('--map-ocean2', '#FDEBE7'), ocean3: v('--map-ocean3', '#FFF3EA'),
      land: v('--map-prov', '#FFFBF8'), landLine: v('--map-prov-line', '#E8C3CC'),
      visited: v('--map-visited', '#FFD2DA'), visitedLine: v('--map-visited-line', '#EE7F9C'),
      visitedSoft: v('--map-visited-soft', '#FFF0F3'),
      prefLine: v('--map-pref-line', '#EDD0D6'), wishFill: v('--map-wish-fill', '#F5E9FB'), wish: v('--map-wish', '#C7A2D6'),
      prefHover: v('--map-pref-hover', '#FFDDE6'), prefSel: v('--map-pref-sel', '#FFB0C3'), prefSelLine: v('--map-pref-sel-line', '#F0507A'),
      label: v('--map-label', '#5A2A3A'), halo: v('--map-halo', '#FFFDF9'), route: v('--map-route', '#F0507A'),
      rose: v('--rose', '#F0507A'), roseDeep: v('--rose-deep', '#E23C68'),
    };
    this._theme = theme;
  }

  _draw() {
    const ctx = this.ctx;
    if (!ctx || !this.cw || !this.ch) return;
    const cw = this.cw, ch = this.ch;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);
    this._syncPalette();
    const P = this.pal;
    const R = this.R, z = this.z, k = R * z;
    const cx = cw / 2, cy = ch / 2;
    const lam0 = this.lon * DEG, phi0 = this.lat * DEG;
    const sl = Math.sin(lam0), cl = Math.cos(lam0), sp = Math.sin(phi0), cp = Math.cos(phi0);
    const cam = {
      cx, cy, k,
      m00: -sl, m01: cl, m02: 0,
      m10: -sp * cl, m11: -sp * sl, m12: cp,
      m20: cp * cl, m21: cp * sl, m22: sp,
      cvec: [cp * cl, cp * sl, sp],
    };
    this.cam = cam;
    const sinV = Math.min(1, Math.hypot(cw, ch) / 2 / k);
    this.thetaV = sinV >= 1 ? Math.PI : Math.asin(sinV);

    this._drawGlobeBase(ctx, cam, P);
    if (this.world) this._drawWorld(ctx, cam, P);
    if (this.provinces) this._drawProvinces(ctx, cam, P);
    if (z >= WORLD_ADM1_Z) {
      if (!this.worldAdm1) this._ensureWorldAdm1();
      else if (this.worldAdm1.length) {
        this._drawWorldAdm1(ctx, cam, P);
        this._drawWorldOutlines(ctx, cam, P);
      }
    }
    if (this.prefs && z >= PREF_Z) this._drawPrefs(ctx, cam, P);
    if (z >= COUNTY_Z) {
      this._drawCounties(ctx, cam, P);
      this._drawWorldAdm2(ctx, cam, P);
    }
    if (this.showRoute && this._routeLL.length > 1) this._drawRoute(ctx, cam, P);
    this._drawLabels(ctx, cam, P);
    this._drawMarkers(cam);
    this._updatePopup();
    this._notify();
    if (z >= COUNTY_Z) {
      this._ensureCountiesForView();
      this._ensureWorldAdm2ForView();
    }
  }

  _drawGlobeBase(ctx, cam, P) {
    const { cx, cy, k } = cam;
    // soft atmosphere halo
    const halo = ctx.createRadialGradient(cx, cy, k * 0.96, cx, cy, k * 1.14);
    halo.addColorStop(0, withAlpha(P.rose, 0.18));
    halo.addColorStop(0.55, withAlpha(P.rose, 0.07));
    halo.addColorStop(1, withAlpha(P.rose, 0));
    ctx.beginPath(); ctx.arc(cx, cy, k * 1.14, 0, TAU); ctx.fillStyle = halo; ctx.fill();
    // ocean sphere
    const g = ctx.createRadialGradient(cx - k * 0.34, cy - k * 0.38, k * 0.08, cx, cy, k);
    g.addColorStop(0, P.ocean1); g.addColorStop(0.55, P.ocean2); g.addColorStop(1, P.ocean3);
    ctx.beginPath(); ctx.arc(cx, cy, k, 0, TAU); ctx.fillStyle = g; ctx.fill();
    // spherical shading
    const sh = ctx.createRadialGradient(cx - k * 0.32, cy - k * 0.36, k * 0.2, cx, cy, k);
    sh.addColorStop(0, 'rgba(255,255,255,0.20)');
    sh.addColorStop(0.5, 'rgba(255,255,255,0)');
    sh.addColorStop(0.86, 'rgba(90,30,55,0.05)');
    sh.addColorStop(1, 'rgba(70,20,45,0.20)');
    ctx.fillStyle = sh; ctx.fill();
    // graticule
    if (this.z < 26) {
      ctx.save();
      ctx.strokeStyle = withAlpha(P.landLine, 0.45);
      ctx.lineWidth = 0.7;
      ctx.beginPath();
      for (let lon = -180; lon < 180; lon += 15) {
        let started = false;
        for (let lat = -80; lat <= 80; lat += 4) {
          const p = this._projectLL(cam, lon, lat);
          if (p[2] >= 0) {
            if (!started) { ctx.moveTo(p[0], p[1]); started = true; } else ctx.lineTo(p[0], p[1]);
          } else started = false;
        }
      }
      for (let lat = -60; lat <= 60; lat += 15) {
        let started = false;
        for (let lon = -180; lon <= 180; lon += 6) {
          const p = this._projectLL(cam, lon, lat);
          if (p[2] >= 0) {
            if (!started) { ctx.moveTo(p[0], p[1]); started = true; } else ctx.lineTo(p[0], p[1]);
          } else started = false;
        }
      }
      ctx.stroke();
      ctx.restore();
    }
    // rim
    ctx.beginPath(); ctx.arc(cx, cy, k, 0, TAU);
    ctx.strokeStyle = withAlpha(P.landLine, 0.95); ctx.lineWidth = 1.1; ctx.stroke();
  }

  _drawWorld(ctx, cam, P) {
    ctx.lineJoin = 'round';
    for (const f of this.world) {
      if (!this._featureVisible(f, cam)) continue;
      ctx.beginPath();
      if (!this._traceFeature(ctx, f.polys, cam)) continue;
      ctx.fillStyle = P.land;
      ctx.fill('evenodd');
      ctx.strokeStyle = P.landLine;
      ctx.lineWidth = this.z < 3 ? 0.7 : 0.95;
      ctx.stroke();
    }
  }

  _drawProvinces(ctx, cam, P) {
    ctx.lineJoin = 'round';
    const prefOn = this.z >= PREF_Z;
    for (const f of this.provinces) {
      if (!this._featureVisible(f, cam)) continue;
      ctx.beginPath();
      if (!this._traceFeature(ctx, f.polys, cam)) continue;
      const vis = !!f.name && this.visitedProv.has(f.name);
      ctx.fillStyle = vis ? (prefOn ? P.visitedSoft : P.visited) : P.land;
      ctx.fill('evenodd');
      ctx.strokeStyle = vis ? P.visitedLine : P.landLine;
      ctx.lineWidth = vis ? 1.2 : 0.9;
      ctx.stroke();
    }
  }

  _drawPrefs(ctx, cam, P) {
    if (!this.prefs) return;
    const countyOn = this.z >= COUNTY_Z;
    const base = [], special = [];
    for (const f of this.prefs) {
      if (!this._featureVisible(f, cam)) continue;
      const visited = this.visitedPref.has(f.a);
      const wish = !visited && this.wishPref.has(f.a);
      const selected = this.selPref.has(f.a);
      const hovered = this.hover && this.hover.layer === 'prefecture' && this.hover.f === f;
      (visited || wish || selected || hovered ? special : base).push(f);
    }
    ctx.lineJoin = 'round';
    for (const pass of [base, special]) {
      for (const f of pass) {
        const visited = this.visitedPref.has(f.a);
        const wish = !visited && this.wishPref.has(f.a);
        const selected = this.selPref.has(f.a);
        const hovered = this.hover && this.hover.layer === 'prefecture' && this.hover.f === f;
        const hasCounties = countyOn && this._countyByPref.has(f.a) && this._countyByPref.get(f.a).length > 0;
        ctx.beginPath();
        if (!this._traceFeature(ctx, f.polys, cam)) continue;
        let fill = null, stroke = P.prefLine, lw = 0.8, dash = null;
        if (selected) { fill = P.prefSel; stroke = P.prefSelLine; lw = 1.8; }
        else if (hovered) { fill = P.prefHover; stroke = P.rose; lw = 1.6; }
        else if (visited) { fill = hasCounties ? null : P.visited; stroke = P.visitedLine; lw = 1.1; }
        else if (wish) { fill = hasCounties ? null : P.wishFill; stroke = P.wish; lw = 1.2; dash = [5, 3.5]; }
        if (fill) { ctx.fillStyle = fill; ctx.fill('evenodd'); }
        if (dash) ctx.setLineDash(dash);
        ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke();
        if (dash) ctx.setLineDash([]);
      }
    }
  }

  _drawCounties(ctx, cam, P) {
    if (!this._countyByPref.size) return;
    const base = [], special = [];
    for (const feats of this._countyByPref.values()) {
      for (const f of feats) {
        if (!this._featureVisible(f, cam)) continue;
        const visited = this.visitedCounty.has(f.a);
        const wish = !visited && this.wishCounty.has(f.a);
        const selected = this.selCounty.has(f.a);
        const hovered = this.hover && this.hover.layer === 'county' && this.hover.f === f;
        (visited || wish || selected || hovered ? special : base).push(f);
      }
    }
    ctx.lineJoin = 'round';
    for (const pass of [base, special]) {
      for (const f of pass) {
        const visited = this.visitedCounty.has(f.a);
        const wish = !visited && this.wishCounty.has(f.a);
        const selected = this.selCounty.has(f.a);
        const hovered = this.hover && this.hover.layer === 'county' && this.hover.f === f;
        ctx.beginPath();
        if (!this._traceFeature(ctx, f.polys, cam)) continue;
        let fill = null, stroke = P.prefLine, lw = 0.8, dash = null;
        if (selected) { fill = P.prefSel; stroke = P.prefSelLine; lw = 1.8; }
        else if (hovered) { fill = P.prefHover; stroke = P.rose; lw = 1.6; }
        else if (visited) { fill = P.visited; stroke = P.visitedLine; lw = 1.1; }
        else if (wish) { fill = P.wishFill; stroke = P.wish; lw = 1.1; dash = [4, 3]; }
        if (fill) { ctx.fillStyle = fill; ctx.fill('evenodd'); }
        if (dash) ctx.setLineDash(dash);
        ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke();
        if (dash) ctx.setLineDash([]);
      }
    }
  }

  _drawWorldOutlines(ctx, cam, P) {
    if (!this.world) return;
    ctx.lineJoin = 'round';
    for (const f of this.world) {
      if (f.iso === 'CHN') continue;
      if (!this._featureVisible(f, cam)) continue;
      ctx.beginPath();
      if (!this._traceFeature(ctx, f.polys, cam)) continue;
      ctx.strokeStyle = P.landLine;
      ctx.lineWidth = this.z < 3 ? 0.9 : 1.15;
      ctx.stroke();
    }
  }

  _drawWorldAdm1(ctx, cam, P) {
    if (!this.worldAdm1 || !this.worldAdm1.length) return;
    const countyOn = this.z >= COUNTY_Z;
    const base = [], special = [];
    for (const f of this.worldAdm1) {
      if (!this._featureVisible(f, cam)) continue;
      const visited = this.visitedW1.has(f.id);
      const wish = !visited && this.wishW1.has(f.id);
      const selected = this.selW1.has(f.id);
      const hovered = this.hover && this.hover.layer === 'world-admin1' && this.hover.f === f;
      (visited || wish || selected || hovered ? special : base).push(f);
    }
    ctx.lineJoin = 'round';
    for (const pass of [base, special]) {
      for (const f of pass) {
        const visited = this.visitedW1.has(f.id);
        const wish = !visited && this.wishW1.has(f.id);
        const selected = this.selW1.has(f.id);
        const hovered = this.hover && this.hover.layer === 'world-admin1' && this.hover.f === f;
        const sub = countyOn && this._worldAdm2ByIso.has(f.iso) && (this._worldAdm2ByIso.get(f.iso) || []).length > 0;
        ctx.beginPath();
        if (!this._traceFeature(ctx, f.polys, cam)) continue;
        let fill = P.land, stroke = P.prefLine, lw = 0.75, dash = null;
        if (selected) { fill = P.prefSel; stroke = P.prefSelLine; lw = 1.8; }
        else if (hovered) { fill = P.prefHover; stroke = P.rose; lw = 1.5; }
        else if (visited) { fill = sub ? null : P.visited; stroke = P.visitedLine; lw = 1.05; }
        else if (wish) { fill = sub ? null : P.wishFill; stroke = P.wish; lw = 1.15; dash = [5, 3.5]; }
        if (fill) { ctx.fillStyle = fill; ctx.fill('evenodd'); }
        if (dash) ctx.setLineDash(dash);
        ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke();
        if (dash) ctx.setLineDash([]);
      }
    }
  }

  _drawWorldAdm2(ctx, cam, P) {
    if (!this._loadedWorldAdm2.length) return;
    const base = [], special = [];
    for (const f of this._loadedWorldAdm2) {
      if (!this._featureVisible(f, cam)) continue;
      const visited = this.visitedW2.has(f.id);
      const wish = !visited && this.wishW2.has(f.id);
      const selected = this.selW2.has(f.id);
      const hovered = this.hover && this.hover.layer === 'world-county' && this.hover.f === f;
      (visited || wish || selected || hovered ? special : base).push(f);
    }
    ctx.lineJoin = 'round';
    for (const pass of [base, special]) {
      for (const f of pass) {
        const visited = this.visitedW2.has(f.id);
        const wish = !visited && this.wishW2.has(f.id);
        const selected = this.selW2.has(f.id);
        const hovered = this.hover && this.hover.layer === 'world-county' && this.hover.f === f;
        ctx.beginPath();
        if (!this._traceFeature(ctx, f.polys, cam)) continue;
        let fill = null, stroke = P.prefLine, lw = 0.75, dash = null;
        if (selected) { fill = P.prefSel; stroke = P.prefSelLine; lw = 1.8; }
        else if (hovered) { fill = P.prefHover; stroke = P.rose; lw = 1.6; }
        else if (visited) { fill = P.visited; stroke = P.visitedLine; lw = 1.05; }
        else if (wish) { fill = P.wishFill; stroke = P.wish; lw = 1.05; dash = [4, 3]; }
        if (fill) { ctx.fillStyle = fill; ctx.fill('evenodd'); }
        if (dash) ctx.setLineDash(dash);
        ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke();
        if (dash) ctx.setLineDash([]);
      }
    }
  }

  _buildRoute() {
    const ordered = [...this.data.cities].filter((c) => c.lng != null && c.lat != null)
      .sort((a, b) => (a.date || '').localeCompare(b.date || '') || a.id - b.id);
    const pts = [];
    for (let i = 0; i < ordered.length - 1; i++) {
      const a = vecFromLngLat(ordered[i].lng, ordered[i].lat);
      const b = vecFromLngLat(ordered[i + 1].lng, ordered[i + 1].lat);
      const ang = Math.acos(clamp(a[0] * b[0] + a[1] * b[1] + a[2] * b[2], -1, 1));
      const steps = Math.max(6, Math.ceil(ang / (4 * DEG)));
      for (let s = 0; s <= steps; s++) {
        if (i > 0 && s === 0) continue;
        const v = slerpVec(a, b, s / steps);
        pts.push(lngLatFromVec(v[0], v[1], v[2]));
      }
    }
    this._routeLL = pts;
  }

  _drawRoute(ctx, cam, P) {
    const pts = this._routeLL;
    const trace = () => {
      ctx.beginPath();
      let started = false, px = 0, py = 0, pz = 0;
      for (let i = 0; i < pts.length; i++) {
        const p = this._projectLL(cam, pts[i][0], pts[i][1]);
        const x = p[0], y = p[1], zz = p[2];
        if (i === 0) {
          px = x; py = y; pz = zz;
          if (zz >= 0) { ctx.moveTo(x, y); started = true; }
          continue;
        }
        if (zz >= 0) {
          if (!started) {
            if (pz < 0) { const t = pz / (pz - zz); ctx.moveTo(px + (x - px) * t, py + (y - py) * t); }
            else ctx.moveTo(x, y);
            started = true;
          } else if (pz < 0) {
            const t = pz / (pz - zz);
            ctx.lineTo(px + (x - px) * t, py + (y - py) * t);
          }
          ctx.lineTo(x, y);
        } else if (started && pz >= 0) {
          const t = pz / (pz - zz);
          ctx.lineTo(px + (x - px) * t, py + (y - py) * t);
          started = false;
        }
        px = x; py = y; pz = zz;
      }
    };
    ctx.save();
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    trace(); ctx.strokeStyle = withAlpha(P.halo, 0.85); ctx.lineWidth = 5; ctx.setLineDash([]); ctx.stroke();
    trace(); ctx.strokeStyle = P.route; ctx.lineWidth = 2.4; ctx.setLineDash([8, 7]); ctx.stroke();
    ctx.restore();
  }

  _drawLabels(ctx, cam, P) {
    const placed = [];
    const k = cam.k, z = this.z;
    const put = (text, sx, sy, font, fill, alpha) => {
      if (!text) return false;
      if (sx < -40 || sy < -20 || sx > this.cw + 40 || sy > this.ch + 20) return false;
      ctx.font = font;
      const w = ctx.measureText(text).width;
      const size = parseFloat(font.match(/(\d+(?:\.\d+)?)px/)[1]) + 4;
      const rect = [sx - w / 2 - 2, sy - size / 2, sx + w / 2 + 2, sy + size / 2];
      for (const r of placed) {
        if (rect[0] < r[2] && rect[2] > r[0] && rect[1] < r[3] && rect[3] > r[1]) return false;
      }
      placed.push(rect);
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.lineJoin = 'round';
      ctx.lineWidth = 3; ctx.strokeStyle = P.halo; ctx.strokeText(text, sx, sy);
      ctx.fillStyle = fill; ctx.fillText(text, sx, sy);
      ctx.restore();
      return true;
    };
    const FONT = '600 11.5px "Microsoft YaHei", "PingFang SC", sans-serif';
    const FONT_B = '800 12.5px "Microsoft YaHei", "PingFang SC", sans-serif';

    // 1) country names at global scale
    if (z < 2.6 && this.world) {
      const fade = clamp((2.6 - z) / 0.6, 0, 1);
      const cands = [];
      for (const f of this.world) {
        if (!f.n || !this._featureVisible(f, cam)) continue;
        if (f.k > 4 && k * f.rad < 16) continue;
        const p = this._projectLL(cam, f.ctr[0], f.ctr[1]);
        if (p[2] < 0.12) continue;
        cands.push({ f, p, size: k * f.rad });
      }
      cands.sort((a, b) => b.size - a.size);
      for (const c of cands.slice(0, 80)) {
        if (c.size < 14) continue;
        put(c.f.n, c.p[0], c.p[1], '600 11px "Microsoft YaHei", "PingFang SC", sans-serif', P.label, 0.78 * fade);
      }
    }

    // 2) province names when zoomed into China
    if (z >= 1.8 && z < PREF_LABEL_Z + 2 && this.provinces) {
      const fade = z < PREF_LABEL_Z ? 1 : clamp((PREF_LABEL_Z + 2 - z) / 2, 0, 1);
      const cands = [];
      for (const f of this.provinces) {
        if (!f.short || !this._featureVisible(f, cam)) continue;
        const size = k * f.rad;
        if (size < 17) continue;
        const p = this._projectLL(cam, f.ctr[0], f.ctr[1]);
        if (p[2] < 0.1) continue;
        cands.push({ f, p, size });
      }
      cands.sort((a, b) => b.size - a.size);
      for (const c of cands) {
        const vis = this.visitedProv.has(c.f.name);
        put(c.f.short, c.p[0], c.p[1], FONT, vis ? P.visitedLine : P.label, 0.82 * fade);
      }
    }

    // 2b) foreign first-level names (states / provinces / prefectures)
    if (z >= WORLD_ADM1_LABEL_Z && this.worldAdm1 && this.worldAdm1.length) {
      const fadeOut = z >= COUNTY_LABEL_Z ? clamp((COUNTY_LABEL_Z + 1.5 - z) / 1.5, 0, 1) : 1;
      if (fadeOut > 0.02) {
        const cands = [];
        for (const f of this.worldAdm1) {
          if (!this._featureVisible(f, cam)) continue;
          const size = k * f.rad;
          const selected = this.selW1.has(f.id);
          const hovered = this.hover && this.hover.layer === 'world-admin1' && this.hover.f === f;
          const visited = this.visitedW1.has(f.id);
          const wish = !visited && this.wishW1.has(f.id);
          const special = selected || hovered || visited || wish;
          if (!special && size < 22) continue;
          if (special && size < 9) continue;
          const p = this._projectLL(cam, f.ctr[0], f.ctr[1]);
          if (p[2] < 0.08) continue;
          let pr = 12 + Math.min(size, 60) * 0.1;
          if (selected || hovered) pr = 105;
          else if (visited) pr = 55;
          else if (wish) pr = 50;
          cands.push({ f, p, pr, selected, hovered, visited, wish });
        }
        cands.sort((a, b) => b.pr - a.pr);
        for (const c of cands) {
          const bold = c.selected || c.hovered;
          const fill = bold ? P.roseDeep : c.visited ? P.visitedLine : c.wish ? P.wish : P.label;
          put(c.f.s || c.f.n, c.p[0], c.p[1], bold ? FONT_B : FONT, fill, (bold ? 1 : 0.86) * fadeOut);
        }
      }
    }

    // 3) prefecture names
    if (z >= PREF_LABEL_Z && this.prefs) {
      const cands = [];
      for (const f of this.prefs) {
        if (!this._featureVisible(f, cam)) continue;
        const size = k * f.rad;
        const selected = this.selPref.has(f.a);
        const hovered = this.hover && this.hover.layer === 'prefecture' && this.hover.f === f;
        const visited = this.visitedPref.has(f.a);
        const wish = !visited && this.wishPref.has(f.a);
        const special = selected || hovered || visited || wish;
        if (!special && size < 21) continue;
        if (special && size < 10) continue;
        const p = this._projectLL(cam, f.ctr[0], f.ctr[1]);
        if (p[2] < 0.08) continue;
        let pr = 10 + Math.min(size, 60) * 0.1;
        if (selected || hovered) pr = 100;
        else if (visited) pr = 50;
        else if (wish) pr = 45;
        cands.push({ f, p, pr, selected, hovered, visited, wish });
      }
      cands.sort((a, b) => b.pr - a.pr);
      for (const c of cands) {
        const bold = c.selected || c.hovered;
        const fill = bold ? P.roseDeep : c.visited ? P.visitedLine : c.wish ? P.wish : P.label;
        put(c.f.s || c.f.n, c.p[0], c.p[1], bold ? FONT_B : FONT, fill, bold ? 1 : 0.86);
      }
    }

    // 4) county names (China counties + foreign second-level divisions)
    const countyLabelList = this._allLoadedCounties.concat(this._loadedWorldAdm2);
    if (z >= COUNTY_LABEL_Z && countyLabelList.length) {
      const cands = [];
      for (const f of countyLabelList) {
        if (!this._featureVisible(f, cam)) continue;
        const isW = !!f.iso;
        const size = k * f.rad;
        const selected = isW ? this.selW2.has(f.id) : this.selCounty.has(f.a);
        const hovered = this.hover && this.hover.layer === (isW ? 'world-county' : 'county') && this.hover.f === f;
        const visited = isW ? this.visitedW2.has(f.id) : this.visitedCounty.has(f.a);
        const wish = !visited && (isW ? this.wishW2.has(f.id) : this.wishCounty.has(f.a));
        const special = selected || hovered || visited || wish;
        if (!special && size < 16) continue;
        if (special && size < 8) continue;
        const p = this._projectLL(cam, f.ctr[0], f.ctr[1]);
        if (p[2] < 0.08) continue;
        let pr = 20 + Math.min(size, 60) * 0.1;
        if (selected || hovered) pr = 110;
        else if (visited) pr = 60;
        else if (wish) pr = 55;
        cands.push({ f, p, pr, selected, hovered, visited, wish });
      }
      cands.sort((a, b) => b.pr - a.pr);
      for (const c of cands) {
        const bold = c.selected || c.hovered;
        const fill = bold ? P.roseDeep : c.visited ? P.visitedLine : c.wish ? P.wish : P.label;
        put(c.f.s || c.f.n, c.p[0], c.p[1], bold ? FONT_B : FONT, fill, bold ? 1 : 0.88);
      }
    }
  }

  _drawMarkers(cam) {
    const ms = clamp(0.5 + 0.16 * (this.z - 1), 0.55, 1);
    this.container.classList.toggle('lowzoom', this.z < 2.2);
    for (const m of this.markerEntries) {
      const p = this._projectVec(cam, m.wx, m.wy, m.wz);
      if (p[2] <= 0.02 || p[0] < -50 || p[1] < -50 || p[0] > this.cw + 50 || p[1] > this.ch + 50) {
        if (m.el.style.display !== 'none') m.el.style.display = 'none';
        continue;
      }
      if (m.el.style.display === 'none') m.el.style.display = '';
      m.el.style.left = p[0].toFixed(1) + 'px';
      m.el.style.top = p[1].toFixed(1) + 'px';
      m.el.style.setProperty('--ms', ms.toFixed(2));
      m.sx = p[0]; m.sy = p[1];
    }
  }

  _updatePopup() {
    if (!this.popup) return;
    const m = this.markerEntries.find((x) => x.id === this.selectedId && !x.wish);
    if (!m || m.el.style.display === 'none') { this.popup.style.display = 'none'; return; }
    this.popup.style.display = '';
    const pw = 186;
    let left = m.sx + 20;
    if (left + pw > this.cw - 12) left = m.sx - pw - 20;
    left = Math.max(10, left);
    let top = m.sy - 66;
    top = Math.max(10, Math.min(this.ch - 70, top));
    this.popup.style.left = left + 'px';
    this.popup.style.top = top + 'px';
  }

  // ── hit testing & tooltips ─────────────────────────────────
  _pointInRing(ll, lng, lat) {
    let inside = false;
    const n = ll.length / 2;
    for (let i = 0, j = n - 1; i < n; j = i++) {
      const xi = ll[i * 2], yi = ll[i * 2 + 1], xj = ll[j * 2], yj = ll[j * 2 + 1];
      if (((yi > lat) !== (yj > lat)) && (lng < (xj - xi) * (lat - yi) / (yj - yi) + xi)) inside = !inside;
    }
    return inside;
  }

  _pointInFeature(f, lng, lat) {
    const b = f.bbox;
    if (lng < b[0] - 0.002 || lng > b[2] + 0.002 || lat < b[1] - 0.002 || lat > b[3] + 0.002) return false;
    for (const poly of f.polys) {
      let inPoly = false;
      for (const ring of poly) if (this._pointInRing(ring.ll, lng, lat)) inPoly = !inPoly;
      if (inPoly) return true;
    }
    return false;
  }

  _hitTest(sx, sy) {
    const ll = this._unproject(sx, sy);
    if (!ll) return null;
    const lng = ll[0], lat = ll[1];
    if (this.z >= COUNTY_Z && this._countyByPref.size) {
      for (const feats of this._countyByPref.values()) {
        for (const f of feats) if (this._pointInFeature(f, lng, lat)) return { layer: 'county', f };
      }
    }
    if (this.z >= PREF_Z && this.prefs) {
      for (const f of this.prefs) if (this._pointInFeature(f, lng, lat)) return { layer: 'prefecture', f };
    }
    if (this.z >= WORLD_ADM1_Z && this._worldAdm1ByIso.size) {
      const cf = this._countryAt(lng, lat);
      if (cf) {
        if (this.z >= COUNTY_Z) {
          const sub = this._worldAdm2ByIso.get(cf.iso);
          if (sub) for (const f of sub) if (this._pointInFeature(f, lng, lat)) return { layer: 'world-county', f };
        }
        const top = this._worldAdm1ByIso.get(cf.iso);
        if (top) for (const f of top) if (this._pointInFeature(f, lng, lat)) return { layer: 'world-admin1', f };
      }
    }
    return null;
  }

  _statusOf(hit) {
    if (hit.layer === 'county') {
      if (this.visitedCounty.has(hit.f.a)) return { kind: 'visited', city: this.visitedCounty.get(hit.f.a) };
      if (this.wishCounty.has(hit.f.a)) return { kind: 'wish', wish: this.wishCounty.get(hit.f.a) };
      return { kind: 'none' };
    }
    if (hit.layer === 'world-county') {
      if (this.visitedW2.has(hit.f.id)) return { kind: 'visited', city: this.visitedW2.get(hit.f.id) };
      if (this.wishW2.has(hit.f.id)) return { kind: 'wish', wish: this.wishW2.get(hit.f.id) };
      return { kind: 'none' };
    }
    if (hit.layer === 'world-admin1') {
      if (this.visitedW1.has(hit.f.id)) return { kind: 'visited', city: this.visitedW1.get(hit.f.id) };
      if (this.wishW1.has(hit.f.id)) return { kind: 'wish', wish: this.wishW1.get(hit.f.id) };
      return { kind: 'none' };
    }
    if (this.visitedPref.has(hit.f.a)) return { kind: 'visited', city: this.visitedPref.get(hit.f.a) };
    if (this.wishPref.has(hit.f.a)) return { kind: 'wish', wish: this.wishPref.get(hit.f.a) };
    return { kind: 'none' };
  }

  _showTip(hit, sx, sy) {
    if (!this.tipEl) return;
    const f = hit.f;
    const st = this._statusOf(hit);
    const cls = st.kind === 'visited' ? 'visited' : st.kind === 'wish' ? 'wish' : 'none';
    const where = hit.layer === 'county' ? `${f.pref.p} · ${f.pref.n}`
      : hit.layer === 'world-county' ? `${f.country} · ${f.p}`
      : hit.layer === 'world-admin1' ? f.c
      : f.p;
    const sub = st.kind === 'visited' ? `${where} · 已点亮`
      : st.kind === 'wish' ? `${where} · 愿望清单`
      : `${where} · 还没点亮`;
    const act = st.kind === 'visited' ? '点击查看这段回忆'
      : st.kind === 'wish' ? '点击点亮这个地方'
      : '点击记录这段回忆';
    this.tipEl.className = 'pref-tip show ' + cls;
    this.tipEl.innerHTML = `<b>${escapeHtml(f.n)}</b><small>${escapeHtml(sub)}</small><em>${act}</em>`;
    this._moveTip(sx, sy);
  }

  _moveTip(sx, sy) {
    if (!this.tipEl) return;
    const tw = this.tipEl.offsetWidth || 150, th = this.tipEl.offsetHeight || 58;
    let x = sx + 16, y = sy + 16;
    if (x + tw > this.cw - 8) x = sx - tw - 12;
    if (y + th > this.ch - 8) y = sy - th - 12;
    this.tipEl.style.left = Math.max(8, x) + 'px';
    this.tipEl.style.top = Math.max(8, y) + 'px';
  }

  _updateHover(sx, sy) {
    if (this._drag) { this._clearHover(); return; }
    const hit = this._hitTest(sx, sy);
    if (!hit) { this._clearHover(); return; }
    if (!this.hover || this.hover.layer !== hit.layer || this.hover.f !== hit.f) {
      this.hover = hit;
      this._showTip(hit, sx, sy);
      this._scheduleDraw();
    } else {
      this._moveTip(sx, sy);
    }
  }

  _clearHover() {
    if (this.tipEl) this.tipEl.className = 'pref-tip';
    if (this.hover) {
      this.hover = null;
      this._scheduleDraw();
    }
  }

  _activateHit(hit) {
    const f = hit.f;
    const st = this._statusOf(hit);
    if (st.kind === 'visited') {
      if (this.opts.onSelectCity) this.opts.onSelectCity(st.city.id);
    } else if (st.kind === 'wish') {
      if (this.opts.onWishClick) this.opts.onWishClick(st.wish);
    } else if (hit.layer === 'county') {
      if (this.opts.onPickCounty) {
        this.opts.onPickCounty({
          name: f.s || f.n, fullName: f.n, parent: f.pref.n, province: f.pref.p,
          lng: f.ctr[0], lat: f.ctr[1], adcode: f.a,
        });
      }
    } else if (hit.layer === 'world-county') {
      if (this.opts.onPickCounty) {
        this.opts.onPickCounty({
          name: f.s || f.n, fullName: f.n, parent: f.p, province: `${f.country} · ${f.p}`,
          lng: f.ctr[0], lat: f.ctr[1], adcode: f.id,
        });
      }
    } else if (hit.layer === 'world-admin1') {
      if (this.opts.onPickPrefecture) {
        this.opts.onPickPrefecture({
          name: f.s || f.n, fullName: f.n, province: f.c, lng: f.ctr[0], lat: f.ctr[1], adcode: f.id,
        });
      }
    } else if (this.opts.onPickPrefecture) {
      this.opts.onPickPrefecture({
        name: f.s || f.n, fullName: f.n, province: f.p, lng: f.ctr[0], lat: f.ctr[1], adcode: f.c,
      });
    }
  }

  // ── pointer / wheel interaction ────────────────────────────
  _bindEvents() {
    const el = this.container;
    el.addEventListener('pointerdown', (e) => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      if (e.target.closest('.marker') || e.target.closest('.map-popup')) return;
      this._pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (this._pointers.size === 2) {
        const pts = [...this._pointers.values()];
        this._drag = null;
        el.classList.remove('dragging');
        this._pinch = { d: Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1 };
        return;
      }
      if (this._pointers.size > 2) return;
      this._stopInertia();
      const r = el.getBoundingClientRect();
      const sx = e.clientX - r.left, sy = e.clientY - r.top;
      this._downHit = this._hitTest(sx, sy);
      this._drag = { id: e.pointerId, x: e.clientX, y: e.clientY, moved: 0, t: performance.now(), vx: 0, vy: 0 };
      el.classList.add('dragging');
      this._clearHover();
      try { el.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    });

    el.addEventListener('pointermove', (e) => {
      if (this._pointers.has(e.pointerId)) this._pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (this._pinch && this._pointers.size >= 2) {
        const pts = [...this._pointers.values()];
        const d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
        if (d > 0) {
          const r = el.getBoundingClientRect();
          const mx = (pts[0].x + pts[1].x) / 2 - r.left, my = (pts[0].y + pts[1].y) / 2 - r.top;
          this.zoomAt(mx, my, d / this._pinch.d);
        }
        this._pinch.d = d;
        return;
      }
      if (!this._drag || e.pointerId !== this._drag.id) {
        if (e.target.closest && (e.target.closest('.marker') || e.target.closest('.map-popup'))) { this._clearHover(); return; }
        const now = performance.now();
        if (now - this._lastHoverCheck > 45) {
          this._lastHoverCheck = now;
          const r = el.getBoundingClientRect();
          this._updateHover(e.clientX - r.left, e.clientY - r.top);
        }
        return;
      }
      const dx = e.clientX - this._drag.x, dy = e.clientY - this._drag.y;
      this._drag.x = e.clientX; this._drag.y = e.clientY;
      this._drag.moved += Math.abs(dx) + Math.abs(dy);
      this._rotateByPixels(dx, dy);
      const now = performance.now();
      const dt = Math.max(1, now - this._drag.t);
      this._drag.t = now;
      this._drag.vx = this._drag.vx * 0.6 + (dx / dt) * 0.4;
      this._drag.vy = this._drag.vy * 0.6 + (dy / dt) * 0.4;
      this._scheduleDraw();
    });

    const end = (e) => {
      this._pointers.delete(e.pointerId);
      if (this._pinch) {
        if (this._pointers.size < 2) this._pinch = null;
        return;
      }
      const drag = this._drag;
      if (!drag || e.pointerId !== drag.id) return;
      this._drag = null;
      el.classList.remove('dragging');
      try { el.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      if (e.type === 'pointerup' && drag.moved < 6 && this._downHit) {
        const hit = this._downHit;
        this._downHit = null;
        // Defer activation until the browser has finished dispatching the synthetic
        // click for this gesture. Opening a modal synchronously here lets that same
        // click land on the freshly inserted .modal-backdrop and close it instantly.
        setTimeout(() => this._activateHit(hit), 30);
        return;
      }
      this._downHit = null;
      if (e.type === 'pointerup' && Math.hypot(drag.vx, drag.vy) > 0.12) {
        this._velX = drag.vx; this._velY = drag.vy;
        this._startInertia();
      }
    };
    el.addEventListener('pointerup', end);
    el.addEventListener('pointercancel', end);
    el.addEventListener('pointerleave', () => { if (!this._drag) this._clearHover(); });

    el.addEventListener('wheel', (e) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const factor = Math.exp(-e.deltaY * 0.0019);
      this.zoomAt(e.clientX - r.left, e.clientY - r.top, factor);
    }, { passive: false });

    el.addEventListener('dblclick', (e) => {
      if (e.target.closest('.marker')) return;
      const r = el.getBoundingClientRect();
      this.zoomAt(e.clientX - r.left, e.clientY - r.top, 1.9);
    });
  }

  _startInertia() {
    if (this._inertiaRaf) return;
    let last = performance.now();
    const step = (now) => {
      const dt = Math.min(34, now - last); last = now;
      if (!this._velX && !this._velY) { this._inertiaRaf = 0; return; }
      const decay = Math.pow(0.92, dt / 16.7);
      this._rotateByPixels(this._velX * dt, this._velY * dt);
      this._velX *= decay; this._velY *= decay;
      this._draw();
      if (Math.hypot(this._velX, this._velY) < 0.02) { this._velX = 0; this._velY = 0; this._inertiaRaf = 0; return; }
      this._inertiaRaf = requestAnimationFrame(step);
    };
    this._inertiaRaf = requestAnimationFrame(step);
  }

  _stopInertia() {
    this._velX = 0; this._velY = 0;
    if (this._inertiaRaf) { cancelAnimationFrame(this._inertiaRaf); this._inertiaRaf = 0; }
  }

  // ── data ───────────────────────────────────────────────────
  setData({ cities, wishes, selectedId, showRoute, showWishes }) {
    this.data = { cities: cities || [], wishes: wishes || [] };
    this.selectedId = selectedId || null;
    if (showRoute !== undefined) this.showRoute = showRoute;
    if (showWishes !== undefined) this.showWishes = showWishes;

    this._computeStates();
    this._buildRoute();

    // markers
    this.markersEl.innerHTML = '';
    this.markerEntries = [];
    const addMarker = (item, isWish) => {
      if (item.lng == null || item.lat == null) return;
      const w = vecFromLngLat(item.lng, item.lat);
      const el = document.createElement('div');
      el.className = 'marker' + (isWish ? ' wish' : '') + (item.id === this.selectedId && !isWish ? ' selected' : '');
      el.dataset.id = item.id;
      let tip = '';
      if (!isWish) {
        const cover = (item.photos || [])[0];
        const thumb = cover ? `<img src="/media/thumbs/${cover.thumb}" alt="">` : '';
        const cap = cover && cover.caption ? cover.caption : `${(item.photos || []).length} 张照片`;
        tip = `<div class="mtip">${thumb}<div><b>${escapeHtml(item.name)}</b><small>${escapeHtml((item.date || '').replace(/-/g, '.'))} · ${escapeHtml(cap)}</small></div></div>`;
      }
      el.innerHTML = `<svg viewBox="0 0 24 24"><path class="h" d="${HEART}"/></svg>
        <span class="mlabel">${escapeHtml(isWish ? item.title + ' · 想去' : item.name)}</span>${tip}`;
      el.addEventListener('click', (e) => {
        e.stopPropagation();
        if (isWish) { if (this.opts.onWishClick) this.opts.onWishClick(item); }
        else if (this.opts.onSelectCity) this.opts.onSelectCity(item.id);
      });
      this.markersEl.appendChild(el);
      this.markerEntries.push({ el, lng: item.lng, lat: item.lat, wx: w[0], wy: w[1], wz: w[2], id: item.id, wish: isWish });
    };
    for (const c of this.data.cities) addMarker(c, false);
    if (this.showWishes) {
      for (const w of this.data.wishes) if (w.kind === 'city' && !w.done) addMarker(w, true);
    }

    // popup
    if (this.popup) this.popup.remove();
    this.popup = null;
    const sel = this.data.cities.find((c) => c.id === this.selectedId);
    if (sel) {
      const cover = (sel.photos || [])[0];
      const img = cover ? `<img src="/media/thumbs/${cover.thumb}" alt="">` : `<div class="ph-fallback"></div>`;
      const pop = document.createElement('div');
      pop.className = 'map-popup';
      pop.innerHTML = `${img}<div><b>${escapeHtml(sel.name)} · ${escapeHtml((sel.date || '').replace(/-/g, '.'))}</b><small>${(sel.photos || []).length} 张照片 · 心动 ${sel.rating} 颗</small></div>`;
      this.container.appendChild(pop);
      this.popup = pop;
    }
    this._scheduleDraw();
  }
}
