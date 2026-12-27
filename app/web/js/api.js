// Tiny fetch wrapper for the local API
const NET_ERR = '连接已断开，请关闭窗口后重新打开「恋爱日志」';
function isOfflineNow() {
  return typeof navigator !== 'undefined' && navigator.onLine === false;
}
function apiError(message, extra = {}) {
  const err = new Error(message);
  Object.assign(err, extra);
  return err;
}
function failFrom(res, data, fallback) {
  const msg = (data && data.error) || `${fallback} (${res.status})`;
  const off = !!(data && data.offline) || isOfflineNow();
  throw apiError(msg, off ? { offline: true, network: true } : {});
}
async function safeFetch(url, opts) {
  try {
    return await fetch(url, opts);
  } catch (e) {
    if (isOfflineNow()) throw apiError('现在没有网络连接，联网后再试一次', { offline: true, network: true });
    throw apiError(NET_ERR, { network: true });
  }
}
async function jsonReq(path, body) {
  const res = await safeFetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  let data = null;
  try { data = await res.json(); } catch (e) { data = { ok: false, error: '返回数据异常' }; }
  if (!res.ok || !data.ok) failFrom(res, data, '请求失败');
  return data;
}
async function getJson(path, errMsg = '加载失败') {
  const res = await safeFetch(path);
  let data;
  try { data = await res.json(); } catch (e) { throw apiError(isOfflineNow() ? '现在没有网络连接，联网后再试一次' : NET_ERR, { network: true }); }
  if (!res.ok || !data.ok) failFrom(res, data, errMsg);
  return data;
}

export const api = {
  async bootstrap() {
    const res = await safeFetch('/api/bootstrap');
    let data;
    try { data = await res.json(); } catch (e) { throw apiError(NET_ERR, { network: true }); }
    if (!data.ok) failFrom(res, data, '加载失败');
    return data;
  },
  async state() {
    const res = await safeFetch('/api/state');
    let data;
    try { data = await res.json(); } catch (e) { throw apiError(NET_ERR, { network: true }); }
    if (!data.ok) failFrom(res, data, '加载失败');
    return data.state;
  },
  unlock: (password) => jsonReq('/api/unlock', { password }),
  saveSettings: (payload) => jsonReq('/api/settings', payload),
  saveCity: (payload) => jsonReq('/api/city/save', payload),
  deleteCity: (id) => jsonReq('/api/city/delete', { id }),
  setRating: (id, rating) => jsonReq('/api/city/rating', { id, rating }),
  setCover: (cityId, photoId) => jsonReq('/api/city/cover', { cityId, photoId }),
  updatePhoto: (id, caption) => jsonReq('/api/photo/update', { id, caption }),
  deletePhoto: (id) => jsonReq('/api/photo/delete', { id }),
  async uploadPhoto(cityId, file, caption = '', clientId = '') {
    const buf = await file.arrayBuffer();
    const url = `/api/photo/upload?city=${cityId}&caption=${encodeURIComponent(caption)}&name=${encodeURIComponent(file.name || '')}`
      + (clientId ? `&client=${encodeURIComponent(clientId)}` : '');
    const res = await safeFetch(url, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: buf });
    let data;
    try { data = await res.json(); } catch (e) { throw apiError(NET_ERR, { network: true }); }
    if (!res.ok || !data.ok) failFrom(res, data, '照片上传失败');
    return data;
  },
  saveAnniversary: (payload) => jsonReq('/api/anniversary/save', payload),
  deleteAnniversary: (id) => jsonReq('/api/anniversary/delete', { id }),
  saveWish: (payload) => jsonReq('/api/wish/save', payload),
  setWishDone: (id, done, extra = {}) => jsonReq('/api/wish/done', { id, done, ...extra }),
  deleteWish: (id) => jsonReq('/api/wish/delete', { id }),
  dailyAnswer: (author, text, extra = {}) => jsonReq('/api/daily/answer', { author, text, ...extra }),
  skipDaily: () => jsonReq('/api/daily/skip', {}),
  saveMoment: (payload) => jsonReq('/api/moment/save', payload),
  deleteMoment: (id) => jsonReq('/api/moment/delete', { id }),
  savePlan: (payload) => jsonReq('/api/plan/save', payload),
  setPlanDone: (id, done, note = '') => jsonReq('/api/plan/done', { id, done, note }),
  deletePlan: (id) => jsonReq('/api/plan/delete', { id }),
  async search(q) {
    const res = await safeFetch('/api/search?q=' + encodeURIComponent(q || ''));
    let data;
    try { data = await res.json(); } catch (e) { throw new Error(NET_ERR); }
    if (!data.ok) throw new Error(data.error || '搜索失败');
    return data.results || [];
  },
  async wrapped(year) {
    const res = await safeFetch('/api/wrapped' + (year ? '?year=' + encodeURIComponent(year) : ''));
    let data;
    try { data = await res.json(); } catch (e) { throw new Error(NET_ERR); }
    if (!data.ok) throw new Error(data.error || '加载失败');
    return data.wrapped;
  },
  testNotify: () => jsonReq('/api/notify/test', {}),
  syncNow: () => jsonReq('/api/sync/now', {}),
  syncBrowse: () => jsonReq('/api/sync/browse', {}),
  syncE2ee: (action, passphrase) => jsonReq('/api/sync/e2ee', { action, passphrase }),
  webdavTest: () => jsonReq('/api/sync/webdav/test', {}),
  syncConflicts: () => getJson('/api/sync/conflicts', '读取同步冲突失败'),
  resolveConflict: (id, choice, fields = {}) => jsonReq('/api/sync/conflict/resolve', { id, choice, fields }),
  syncDiagnostics: () => getJson('/api/sync/diagnostics', '读取同步诊断失败'),
  cloudBackupList: () => getJson('/api/cloud-backup/list', '读取云端备份失败'),
  cloudBackupNow: () => jsonReq('/api/cloud-backup/now', {}),
  cloudBackupRestore: (name) => jsonReq('/api/cloud-backup/restore', { name }),
  dailyHistory: () => getJson('/api/daily/history', '读取往期问答失败'),
  async syncStatus() {
    const res = await safeFetch('/api/sync/status');
    let data;
    try { data = await res.json(); } catch (e) { return { enabled: false, lastAt: '', summary: {} }; }
    return data && data.ok ? data : { enabled: false, lastAt: '', summary: {} };
  },
  exportBook: (year = null, opts = {}) => jsonReq('/api/book/export', { year, ...opts }),
  exportBookPdf: (year = null, opts = {}) => jsonReq('/api/book/pdf', { year, ...opts }),
  openBook: (path) => jsonReq('/api/book/open', { path }),
  saveNote: (payload) => jsonReq('/api/note/save', payload),
  deleteNote: (id) => jsonReq('/api/note/delete', { id }),
  replyNote: (id, author, text) => jsonReq('/api/note/reply', { id, author, text }),
  claimWish: (id, by) => jsonReq('/api/wish/claim', { id, by }),
  saveAsk: (asker, text) => jsonReq('/api/ask/save', { asker, text }),
  answerAsk: (id, author, text) => jsonReq('/api/ask/answer', { id, author, text }),
  deleteAsk: (id) => jsonReq('/api/ask/delete', { id }),
  drawBox: () => jsonReq('/api/box/draw', {}),
  answerBox: (round, author, text) => jsonReq('/api/box/answer', { round, author, text }),
  deleteBoxRound: (id) => jsonReq('/api/box/delete', { id }),
  pet: (action) => jsonReq('/api/pet', { action }),
  async trashList() {
    const res = await safeFetch('/api/trash/list');
    let data;
    try { data = await res.json(); } catch (e) { throw new Error(NET_ERR); }
    if (!data.ok) throw new Error(data.error || '读取回收站失败');
    return data;
  },
  restoreTrash: (id) => jsonReq('/api/trash/restore', { id }),
  deleteTrash: (id) => jsonReq('/api/trash/delete', { id }),
  emptyTrash: () => jsonReq('/api/trash/empty', {}),
  stripExif: () => jsonReq('/api/photos/strip-exif', {}),
  exportBackup: () => jsonReq('/api/backup/export', {}),
  makePoster: (template = 'classic', year = null) => jsonReq('/api/poster', { template, year }),
  openFolder: (target) => jsonReq('/api/open-folder', { target }),
  quit: () => jsonReq('/api/quit', {}),
  async windowInfo() {
    const res = await safeFetch('/api/window');
    let data;
    try { data = await res.json(); } catch (e) { return { managed: false, maximized: false }; }
    return data && data.ok ? data : { managed: false, maximized: false };
  },
  windowAction: (action) => jsonReq('/api/window', { action }),
  async importBackup(file) {
    const buf = await file.arrayBuffer();
    const res = await fetch('/api/import', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: buf });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || '导入失败');
    return data.state;
  },
};
