// v1.8 offline outbox: queue daily answers, notes, moments and photos while offline,
// then replay them (idempotently) when the network returns. Stored in IndexedDB so
// photo blobs and pending items survive a reload / closing the browser tab.
const DB_NAME = 'olu-outbox';
const STORE = 'items';
let _dbPromise = null;
let _flushing = false;

function openDb() {
  if (_dbPromise) return _dbPromise;
  _dbPromise = new Promise((resolve, reject) => {
    try {
      if (!('indexedDB' in window)) { reject(new Error('indexedDB unavailable')); return; }
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE, { keyPath: 'id', autoIncrement: true });
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('outbox open failed'));
    } catch (e) { reject(e); }
  });
  return _dbPromise;
}

function tx(mode, fn) {
  return openDb().then((db) => new Promise((resolve, reject) => {
    let result;
    let t;
    try {
      t = db.transaction(STORE, mode);
      const req = fn(t.objectStore(STORE));
      if (req) req.onsuccess = () => { result = req.result; };
      t.oncomplete = () => resolve(result);
      t.onerror = () => reject(t.error || new Error('outbox failed'));
      t.onabort = () => reject(t.error || new Error('outbox aborted'));
    } catch (e) { reject(e); }
  }));
}

export function uid(prefix = 'c') {
  try {
    if (window.crypto && typeof crypto.randomUUID === 'function') return prefix + '-' + crypto.randomUUID();
  } catch (e) { /* fall through */ }
  return prefix + '-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
}

export async function enqueue(kind, payload = {}, blob = null) {
  const item = { kind, payload, blob: blob || null, createdAt: Date.now(), tries: 0, error: '' };
  return tx('readwrite', (s) => s.add(item));
}

export async function all() {
  try { return (await tx('readonly', (s) => s.getAll())) || []; } catch (e) { return []; }
}

export async function count() {
  try { return (await tx('readonly', (s) => s.count())) || 0; } catch (e) { return 0; }
}

export async function remove(id) {
  try { await tx('readwrite', (s) => s.delete(Number(id))); } catch (e) { /* ignore */ }
}

export async function clear() {
  try { await tx('readwrite', (s) => s.clear()); } catch (e) { /* ignore */ }
}

async function patch(id, values) {
  try {
    const item = await tx('readonly', (s) => s.get(id));
    if (!item) return;
    Object.assign(item, values);
    await tx('readwrite', (s) => s.put(item));
  } catch (e) { /* ignore */ }
}

function sendItem(it) {
  const p = it.payload || {};
  if (it.kind === 'daily') {
    return fetch('/api/daily/answer', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ author: p.author, text: p.text, date: p.date, qid: p.qid }),
    });
  }
  if (it.kind === 'note' || it.kind === 'moment') {
    const url = it.kind === 'note' ? '/api/note/save' : '/api/moment/save';
    return fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(p),
    });
  }
  if (it.kind === 'photo') {
    const q = new URLSearchParams({
      city: String(p.cityId || 0), caption: p.caption || '', name: p.name || '', client: p.clientId || '',
    });
    return fetch('/api/photo/upload?' + q.toString(), {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: it.blob,
    });
  }
  return Promise.reject(new Error('unknown outbox item: ' + it.kind));
}

export async function flush() {
  if (_flushing) return { uploaded: 0, remaining: await count(), failed: 0, busy: true };
  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    return { uploaded: 0, remaining: await count(), failed: 0, offline: true };
  }
  _flushing = true;
  let uploaded = 0;
  let failed = 0;
  let stopped = false;
  try {
    const items = await all();
    for (const it of items) {
      let res;
      try {
        res = await sendItem(it);
      } catch (e) {
        stopped = true; // network dropped again: keep the rest for the next try
        break;
      }
      if (res && res.ok) {
        await remove(it.id);
        uploaded += 1;
        continue;
      }
      let msg = '';
      try { const j = await res.json(); msg = j && j.error ? j.error : ''; } catch (e) { msg = ''; }
      if (res && res.status >= 500) { stopped = true; break; } // temporary server trouble: retry later
      failed += 1;
      await patch(it.id, { tries: (it.tries || 0) + 1, error: msg || `上传失败 (${res ? res.status : '?'})` });
    }
  } finally {
    _flushing = false;
  }
  return { uploaded, remaining: await count(), failed, stopped };
}
