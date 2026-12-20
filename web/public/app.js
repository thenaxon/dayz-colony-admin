import { initHistory } from './history.js';
import {
  initI18n,
  t,
  setLanguage,
  getLocale,
  hasTranslation,
  onLanguageChange,
  translateResult,
  formatNumber,
  formatDateTime,
} from './i18n.js';

const POLL_MS = 2000;
const MAP_NOTICE_STORAGE = 'mapNoticeDismissed';

const state = {
  players: [],
  selectedKey: null,
  scriptAllowed: false,
  online: false,
  places: [],
  sortedPlaces: [],
  items: [],
  hour: null,
  minute: null,
  maxPlayers: null,
  world: null,
  worldSize: null,
  hasImage: false,
  mapVersion: '',
  mapSignature: null,
  publicInfo: null,
  logEntries: [],
  bannerState: null,
};

const $ = (id) => document.getElementById(id);

const loginView = $('login-view');
const appView = $('app-view');
const loginForm = $('login-form');
const loginPassword = $('login-password');
const loginError = $('login-error');
const loginTitle = $('login-title');
const appTitle = $('app-title');
const banner = $('banner');
const mapNotice = $('map-notice');
const mapNoticeText = $('map-notice-text');
const mapNoticeClose = $('map-notice-close');
const coords = $('coords');
const pickHint = $('pick-hint');
const pickHintText = $('pick-hint-text');
const sidebar = $('sidebar');
const sheetToggle = $('sheet-toggle');
const playerListEl = $('player-list');
const noPlayersEl = $('no-players');
const emptySelection = $('empty-selection');
const selectedPanel = $('selected-panel');
const selectedName = $('selected-name');
const selectedMeta = $('selected-meta');
const logList = $('log-list');
const dialog = $('confirm-dialog');
const confirmForm = $('confirm-form');
const confirmTitle = $('confirm-title');
const confirmText = $('confirm-text');
const confirmFields = $('confirm-fields');
const confirmCancel = $('confirm-cancel');
const confirmOk = $('confirm-ok');
const toastEl = $('toast');

let map = null;
let mapReady = false;
let baseLayer = null;
let historyCtl = null;
let pollTimer = null;
let appActive = false;
let toastTimer = null;
let toastState = null;
let loginErrorState = null;
let rafId = null;
let dialogState = null;
let pickMode = null;
let lastCoords = { x: null, z: null };
let gridStep = 1000;
let mapZoomShift = 0;
let mapMaxZoom = 2;
const playerMarkers = new Map();
const playerButtons = new Map();
const gridLabels = [];

const scriptControlIds = [
  'tp-submit', 'tp-pick', 'tp-player-use', 'tp-place-use',
  'give-btn', 'heal-btn', 'ground-spawn', 'ground-pick',
  'notify-send',
  'tp-x', 'tp-z', 'tp-player', 'tp-place', 'give-item', 'give-count', 'give-mode',
  'notify-text', 'ground-x', 'ground-z', 'ground-item', 'ground-count',
];

function playerKey(p) {
  return p._key;
}

function assignPlayerKeys(players) {
  const used = new Map();
  return players.map((p) => {
    if (!p || typeof p !== 'object') return null;
    let base;
    if (typeof p.uid === 'string' && p.uid) base = p.uid;
    else if (Number.isInteger(p.rconId)) base = `rcon:${p.rconId}`;
    else base = `name:${p.name || '?'}`;
    const n = used.get(base) || 0;
    used.set(base, n + 1);
    return { ...p, _key: n === 0 ? base : `${base}#${n + 1}` };
  }).filter(Boolean);
}

function categoryLabel(cat) {
  const key = `category.${String(cat || '').toLowerCase()}`;
  return hasTranslation(key) ? t(key) : '';
}

function worldValid() {
  return (
    typeof state.world === 'string' &&
    state.world.length > 0 &&
    typeof state.worldSize === 'number' &&
    Number.isFinite(state.worldSize) &&
    state.worldSize > 0
  );
}

function applyServerName() {
  const name = state.publicInfo && state.publicInfo.serverName ? state.publicInfo.serverName : 'DayZ Admin';
  document.title = name;
  if (loginTitle) loginTitle.textContent = name;
  if (appTitle) appTitle.textContent = name;
}

function updateLanguageButtons() {
  const lang = document.documentElement.lang || 'en';
  for (const btn of document.querySelectorAll('.lang-btn')) {
    const on = btn.dataset.lang === lang;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  }
}

function formatClock(hour, minute) {
  if (!Number.isInteger(hour) || !Number.isInteger(minute)) return '–:–';
  try {
    const d = new Date(2000, 0, 1, hour, minute, 0);
    return new Intl.DateTimeFormat(getLocale(), {
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }).format(d);
  } catch {
    return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
  }
}

function updateHeaderMeta() {
  const max = Number.isInteger(state.maxPlayers) ? formatNumber(state.maxPlayers) : '–';
  $('server-meta').textContent = t('header.serverTime', {
    time: formatClock(state.hour, state.minute),
    players: formatNumber(state.players.length),
    max,
  });
}

function setBannerKey(key, params = {}) {
  state.bannerState = key ? { type: 'key', key, params } : null;
  renderBanner();
}

function setBannerResult(data, fallbackKey) {
  state.bannerState = data ? { type: 'result', data, fallbackKey } : null;
  renderBanner();
}

function renderBanner() {
  if (!state.bannerState) {
    banner.hidden = true;
    banner.textContent = '';
    return;
  }
  banner.hidden = false;
  if (state.bannerState.type === 'result') {
    banner.textContent = translateResult(state.bannerState.data, t(state.bannerState.fallbackKey || 'banner.serverOffline'));
  } else if (state.bannerState.type === 'keyMessage') {
    banner.textContent = t(state.bannerState.key, { message: t(state.bannerState.messageKey) });
  } else {
    banner.textContent = t(state.bannerState.key, state.bannerState.params || {});
  }
}

function renderToast() {
  if (!toastState) {
    toastEl.hidden = true;
    return;
  }
  let text = '';
  if (toastState.type === 'key') text = t(toastState.key, toastState.params || {});
  else if (toastState.type === 'result') {
    text = translateResult(toastState.data, toastState.fallbackKey ? t(toastState.fallbackKey) : '');
  } else {
    text = toastState.text || '';
  }
  toastEl.textContent = text;
  toastEl.classList.toggle('warn', !!toastState.isWarn);
  toastEl.hidden = false;
}

function scheduleToastHide() {
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastState = null;
    renderToast();
  }, 4000);
}

function showToastKey(key, params = {}, isWarn = false) {
  toastState = { type: 'key', key, params, isWarn };
  renderToast();
  scheduleToastHide();
}

function showToastResult(data, fallbackKey, isWarn = false) {
  toastState = { type: 'result', data, fallbackKey, isWarn };
  renderToast();
  scheduleToastHide();
}

function showToastText(text, isWarn = false) {
  toastState = { type: 'text', text, isWarn };
  renderToast();
  scheduleToastHide();
}

function renderLoginError() {
  if (!loginErrorState) {
    loginError.textContent = '';
    return;
  }
  if (loginErrorState.type === 'result') {
    loginError.textContent = translateResult(loginErrorState.data, t('error.loginFailed'));
  } else if (loginErrorState.type === 'key') {
    loginError.textContent = t(loginErrorState.key);
  } else {
    loginError.textContent = loginErrorState.text || '';
  }
}

async function request(path, options = {}) {
  const opts = { credentials: 'same-origin', ...options, headers: { ...(options.headers || {}) } };
  if (opts.body !== undefined && typeof opts.body !== 'string') {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch {
    const err = new Error(t('error.network'));
    err.key = 'error.network';
    throw err;
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (res.status === 401) {
    showLogin();
    const err = new Error(t('error.loginRequired'));
    err.status = 401;
    err.key = 'error.loginRequired';
    throw err;
  }
  if (!res.ok || (data && data.ok === false)) {
    const message = translateResult(data, '') || t('error.requestFailed');
    const err = new Error(message);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function showLogin() {
  stopPolling();
  appView.hidden = true;
  loginView.hidden = false;
  loginErrorState = null;
  renderLoginError();
  loginPassword.value = '';
  loginPassword.focus();
}

function stopPolling() {
  appActive = false;
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function scheduleNextPoll(delay = POLL_MS) {
  if (!appActive) return;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = setTimeout(pollTick, delay);
}

async function pollTick() {
  pollTimer = null;
  if (!appActive || document.hidden) return;
  await refreshState();
  if (appActive && !document.hidden) scheduleNextPoll(POLL_MS);
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  } else if (appActive) {
    scheduleNextPoll(0);
  }
});

function showApp() {
  loginView.hidden = true;
  appView.hidden = false;
  if (!mapReady) initMap();
  loadMapInfo();
  setTimeout(() => {
    if (map) map.invalidateSize();
    if (worldValid()) fitWorldToVisible();
  }, 0);
  loadItems();
  loadLog();
  stopPolling();
  appActive = true;
  scheduleNextPoll(0);
}

loginForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  loginErrorState = null;
  renderLoginError();
  const password = loginPassword.value;
  try {
    const res = await fetch('/api/login', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
    const data = await res.json().catch(() => null);
    if (!res.ok || !data || data.ok === false) {
      if (data && typeof data === 'object' && (data.code || data.message)) {
        loginErrorState = { type: 'result', data };
      } else {
        loginErrorState = { type: 'key', key: 'error.loginFailed' };
      }
      renderLoginError();
      return;
    }
    loginPassword.value = '';
    showApp();
  } catch {
    loginErrorState = { type: 'key', key: 'error.network' };
    renderLoginError();
  }
});

$('logout-btn').addEventListener('click', async () => {
  try {
    await fetch('/api/logout', { method: 'POST', credentials: 'same-origin' });
  } catch {
    // End the local session anyway.
  }
  showLogin();
});

sheetToggle.addEventListener('click', () => {
  const open = sidebar.classList.toggle('open');
  sheetToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
});

function initMap() {
  mapReady = true;
  map = L.map('map', {
    crs: L.CRS.Simple,
    minZoom: -6,
    maxZoom: 2,
    attributionControl: false,
    zoomSnap: 0.5,
  });
  baseLayer = L.layerGroup().addTo(map);
  renderCoords(null, null);
  renderMapNotice();

  map.on('mousemove', (e) => {
    if (!worldValid()) {
      renderCoords(null, null);
      return;
    }
    lastCoords = { x: Math.round(e.latlng.lng), z: Math.round(e.latlng.lat) };
    renderCoords(lastCoords.x, lastCoords.z);
  });
  map.on('mouseout', () => {
    lastCoords = { x: null, z: null };
    renderCoords(null, null);
  });
  map.on('click', onMapClick);
  map.on('zoomend', () => {
    updatePlaceVisibility();
    updateGridLabels();
  });

  historyCtl = initHistory({ map, showLogin, getVisibleRect });
}

function computeGridStep(size) {
  const raw = size / 12;
  if (!(raw > 0)) return 1;
  const pow = Math.pow(10, Math.floor(Math.log10(raw)));
  const candidates = [1, 2, 5, 10].map((m) => m * pow);
  let best = candidates[0];
  for (const c of candidates) {
    if (c <= raw) best = c;
  }
  return Math.max(1, best);
}

function addGridLabel(latlng, axis, value) {
  const content = document.createElement('span');
  content.textContent = `${axis} ${formatNumber(value)}`;
  const marker = L.marker(latlng, {
    icon: L.divIcon({ className: 'grid-label', html: content, iconSize: [0, 0], iconAnchor: [0, 0] }),
    interactive: false,
    keyboard: false,
  }).addTo(baseLayer);
  gridLabels.push({ marker, content, axis, value });
}

function updateGridLabelsText() {
  for (const g of gridLabels) {
    g.content.textContent = `${g.axis} ${formatNumber(g.value)}`;
  }
}

function updateGridLabels() {
  if (!map) return;
  updateGridLabelsText();
  const spacing = gridStep * Math.pow(2, map.getZoom());
  let factor = 1;
  for (const candidate of [1, 2, 5, 10, 20]) {
    factor = candidate;
    if (spacing * candidate >= 72) break;
  }
  for (const g of gridLabels) {
    let visible = true;
    if (factor > 1 && gridStep > 0) {
      const index = Math.round(g.value / gridStep);
      visible = index % factor === 0;
    }
    g.content.style.display = visible ? '' : 'none';
  }
}

function rebuildBaseMap() {
  if (!map || !baseLayer) return;
  baseLayer.clearLayers();
  gridLabels.length = 0;
  clearPlaceMarkers();
  populatePlaceSelect();
  if (!worldValid()) {
    try {
      map.setMaxBounds(null);
    } catch {
      // Ignore an invalid bounds reset.
    }
    renderMapNotice();
    return;
  }
  const size = state.worldSize;
  const scale = Math.ceil(Math.log2(size));
  mapZoomShift = scale - 14;
  const minZoom = 8 - scale;
  const maxZoom = 16 - scale;
  mapMaxZoom = maxZoom;
  map.setMinZoom(minZoom);
  map.setMaxZoom(maxZoom);
  map.setMaxBounds([[-size, -size], [2 * size, 2 * size]]);
  gridStep = computeGridStep(size);

  if (state.hasImage) {
    const url = `/api/map/image${state.mapVersion ? `?v=${encodeURIComponent(state.mapVersion)}` : ''}`;
    L.imageOverlay(url, [[0, 0], [size, size]], { interactive: false }).addTo(baseLayer);
  }

  const values = new Set([0, size]);
  for (let v = gridStep; v < size; v += gridStep) values.add(Math.round(v * 1000) / 1000);
  const gridValues = [...values].sort((a, b) => a - b);
  for (const v of gridValues) {
    L.polyline([[0, v], [size, v]], { color: '#4a5a4a', weight: 1, opacity: 0.4, interactive: false }).addTo(baseLayer);
    L.polyline([[v, 0], [v, size]], { color: '#4a5a4a', weight: 1, opacity: 0.4, interactive: false }).addTo(baseLayer);
  }
  const offset = Math.min(gridStep * 0.26, size * 0.26);
  for (const v of gridValues) {
    addGridLabel([offset, v], 'x', v);
    addGridLabel([v, offset], 'z', v);
  }
  updateGridLabels();
  updatePlaceVisibility();
  renderMapNotice();
  fitWorldToVisible();
}

function mapNoticeSignature() {
  if (!worldValid()) return 'unknown';
  return `${state.world}|${state.worldSize}`;
}

function readDismissedMapNotice() {
  try {
    return localStorage.getItem(MAP_NOTICE_STORAGE) || '';
  } catch {
    return '';
  }
}

function dismissMapNotice() {
  try {
    localStorage.setItem(MAP_NOTICE_STORAGE, mapNoticeSignature());
  } catch {
    // Storage may be unavailable in private mode.
  }
}

function clearDismissedMapNotice() {
  try {
    localStorage.removeItem(MAP_NOTICE_STORAGE);
  } catch {
    // Storage may be unavailable in private mode.
  }
}

function renderMapNotice() {
  if (!mapNotice || !mapNoticeText) return;
  let key = null;
  if (!worldValid()) key = 'map.worldUnknown';
  else if (!state.hasImage) key = 'map.noImage';
  if (!key || readDismissedMapNotice() === mapNoticeSignature()) {
    mapNotice.hidden = true;
    mapNoticeText.textContent = '';
    return;
  }
  mapNotice.hidden = false;
  mapNoticeText.textContent = t(key);
}

if (mapNoticeClose) {
  mapNoticeClose.addEventListener('click', () => {
    dismissMapNotice();
    renderMapNotice();
  });
}

async function loadMapInfo() {
  let data;
  try {
    data = await request('/api/map');
  } catch {
    return;
  }
  if (!data || typeof data !== 'object') return;
  const world = typeof data.world === 'string' && data.world.trim() ? data.world.trim() : null;
  const size =
    typeof data.worldSize === 'number' && Number.isFinite(data.worldSize) && data.worldSize > 0
      ? data.worldSize
      : null;
  const valid = !!(world && size);
  const hasImage = valid && data.hasImage === true;
  const version = typeof data.version === 'string' ? data.version : '';
  const signature = valid ? `${world}|${size}|${hasImage ? 1 : 0}|${version}` : 'unknown';
  if (signature === state.mapSignature) return;
  const hadWorld = worldValid();
  const previousWorldSignature = hadWorld ? `${state.world}|${state.worldSize}` : null;
  const nextWorldSignature = valid ? `${world}|${size}` : null;
  if (previousWorldSignature && previousWorldSignature !== nextWorldSignature) {
    clearDismissedMapNotice();
  }
  state.mapSignature = signature;
  state.world = valid ? world : null;
  state.worldSize = valid ? size : null;
  state.hasImage = hasImage;
  state.mapVersion = valid ? version : '';
  if (!mapReady) return;
  if (hadWorld) historyCtl?.resetForWorld?.();
  rebuildBaseMap();
  if (valid) loadPlaces();
}

function getVisibleRect() {
  if (!map) return { left: 0, top: 0, right: 0, bottom: 0 };
  const rect = map.getContainer().getBoundingClientRect();
  const sb = sidebar.getBoundingClientRect();
  let left = 0;
  let top = 0;
  let right = rect.width;
  let bottom = rect.height;
  if (window.matchMedia('(max-width: 820px)').matches) {
    const sheetHeight = sidebar.offsetHeight || sb.height;
    const open = sidebar.classList.contains('open');
    const sheetTop = open ? rect.height - sheetHeight : rect.height - 48;
    if (sheetTop > 0 && sheetTop < rect.height) bottom = Math.min(bottom, sheetTop);
  } else {
    const sheetLeft = sb.left - rect.left;
    if (sheetLeft > 0 && sheetLeft < rect.width) right = Math.min(right, sheetLeft);
  }
  if (right - left < 80) right = rect.width;
  if (bottom - top < 80) bottom = rect.height;
  return { left, top, right, bottom };
}

function fitWorldToVisible() {
  if (!map || !worldValid()) return;
  const vis = getVisibleRect();
  const size = map.getSize();
  const rightPad = Math.max(0, Math.round(size.x - vis.right));
  const bottomPad = Math.max(0, Math.round(size.y - vis.bottom));
  map.fitBounds([[0, 0], [state.worldSize, state.worldSize]], {
    paddingTopLeft: [0, 0],
    paddingBottomRight: [rightPad, bottomPad],
  });
}

function centerOnPlayer(p) {
  if (!map || !Number.isFinite(p.x) || !Number.isFinite(p.z)) return;
  const zoom = Math.max(map.getZoom(), -2);
  const vis = getVisibleRect();
  const desired = L.point((vis.left + vis.right) / 2, (vis.top + vis.bottom) / 2);
  const size = map.getSize();
  const centerPx = L.point(size.x / 2, size.y / 2);
  const proj = map.project(L.latLng(p.z, p.x), zoom);
  const center = map.unproject(proj.add(centerPx.subtract(desired)), zoom);
  map.setView(center, zoom, { animate: true });
}

function renderCoords(x, z) {
  if (x === null || x === undefined || z === null || z === undefined) {
    coords.textContent = t('map.coordsEmpty');
  } else {
    coords.textContent = t('map.coords', { x: formatNumber(x), z: formatNumber(z) });
  }
}

function clearPlaceMarkers() {
  for (const place of state.places) {
    if (place.marker) {
      try {
        place.marker.remove();
      } catch {
        // The base layer may already have removed the marker.
      }
    }
  }
  state.places = [];
  state.sortedPlaces = [];
}

async function loadPlaces() {
  if (!worldValid()) {
    clearPlaceMarkers();
    populatePlaceSelect();
    return;
  }
  const signature = state.mapSignature;
  try {
    const res = await fetch('/api/map/places', { credentials: 'same-origin' });
    if (res.status === 401) {
      showLogin();
      return;
    }
    if (!res.ok) {
      clearPlaceMarkers();
      populatePlaceSelect();
      return;
    }
    const data = await res.json();
    if (signature !== state.mapSignature) return;
    if (!Array.isArray(data)) {
      clearPlaceMarkers();
      populatePlaceSelect();
      return;
    }
    clearPlaceMarkers();
    state.places = data
      .filter((p) => p && typeof p.name === 'string' && p.name.trim() && Number.isFinite(p.x) && Number.isFinite(p.z))
      .map((p) => ({
        name: p.name.trim(),
        type: typeof p.type === 'string' ? p.type : '',
        x: p.x,
        z: p.z,
      }));
    for (const place of state.places) {
      const safeType = place.type.replace(/[^A-Za-z0-9_-]/g, '');
      const marker = L.marker([place.z, place.x], {
        icon: L.divIcon({
          className: `place-label type-${safeType}`,
          html: '<span></span>',
          iconSize: [0, 0],
          iconAnchor: [0, 0],
        }),
        interactive: false,
        keyboard: false,
      }).addTo(baseLayer);
      const el = marker.getElement();
      if (el) el.textContent = place.name;
      place.marker = marker;
    }
    state.sortedPlaces = [...state.places].sort((a, b) => a.name.localeCompare(b.name, getLocale()));
    updatePlaceVisibility();
    populatePlaceSelect();
  } catch {
    if (signature !== state.mapSignature) return;
    clearPlaceMarkers();
    populatePlaceSelect();
  }
}

function placeMinZoom(type) {
  const tType = String(type || '').toLowerCase();
  const offset = mapMaxZoom - 2;
  if (tType === 'hill' || tType === 'viewpoint') return -1 + offset;
  if (tType === 'capital' || tType === 'city' || tType === 'town') return -6 + offset;
  if (tType === 'village' || tType === 'local' || tType === 'marine' || tType === 'ruin' || tType === 'railroadstation') {
    return -4 + offset;
  }
  return -3 + offset;
}

function updatePlaceVisibility() {
  if (!map) return;
  const z = map.getZoom();
  for (const place of state.places) {
    if (!place.marker) continue;
    const el = place.marker.getElement();
    if (el) el.style.display = z >= placeMinZoom(place.type) ? '' : 'none';
  }
}

function populatePlaceSelect() {
  const select = $('tp-place');
  const prev = select.value;
  select.textContent = '';
  const empty = document.createElement('option');
  empty.value = '';
  empty.textContent = t('live.placeEmpty');
  select.appendChild(empty);
  state.sortedPlaces.forEach((place, index) => {
    const opt = document.createElement('option');
    opt.value = String(index);
    opt.textContent = place.name;
    select.appendChild(opt);
  });
  if (prev && Number(prev) < state.sortedPlaces.length) select.value = prev;
}

function onMapClick(e) {
  if (!pickMode) return;
  if (!worldValid()) {
    showToastKey('map.worldUnknown', {}, true);
    stopPick();
    return;
  }
  const x = Math.round(e.latlng.lng * 10) / 10;
  const z = Math.round(e.latlng.lat * 10) / 10;
  const mode = pickMode;
  stopPick();
  if (!coordsInWorld(x, z)) {
    showToastKey('map.coordOutOfRange', { max: state.worldSize }, true);
    return;
  }
  if (mode === 'teleport') {
    $('tp-x').value = x;
    $('tp-z').value = z;
    openTeleportConfirm();
  } else if (mode === 'ground') {
    $('ground-x').value = x;
    $('ground-z').value = z;
    showToastKey('map.positionChosen', { x, z });
  }
}

function coordsInWorld(x, z) {
  return (
    worldValid() &&
    Number.isFinite(x) &&
    Number.isFinite(z) &&
    x >= 0 &&
    x <= state.worldSize &&
    z >= 0 &&
    z <= state.worldSize
  );
}

async function loadItems() {
  try {
    const res = await fetch('/api/items', { credentials: 'same-origin' });
    if (res.status === 401) {
      showLogin();
      return;
    }
    if (!res.ok) return;
    const data = await res.json();
    if (!Array.isArray(data)) return;
    state.items = data
      .filter((it) => it && typeof it.name === 'string' && it.name)
      .map((it) => ({ name: it.name, category: typeof it.category === 'string' ? it.category : '' }))
      .sort((a, b) => a.name.localeCompare(b.name));
  } catch {
    // An empty suggestion list is fine.
  }
}

function findItem(name) {
  const exact = state.items.find((it) => it.name === name);
  if (exact) return exact;
  const lower = name.toLowerCase();
  return state.items.find((it) => it.name.toLowerCase() === lower) || null;
}

function setupItemSuggestions(input, listEl) {
  let suggestions = [];
  let activeIndex = -1;
  let suppressFocus = false;

  function close() {
    suggestions = [];
    activeIndex = -1;
    listEl.hidden = true;
    listEl.textContent = '';
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }

  function highlight() {
    const items = [...listEl.children];
    items.forEach((el, i) => el.classList.toggle('active', i === activeIndex));
    const cur = items[activeIndex];
    if (cur) {
      cur.scrollIntoView({ block: 'nearest' });
      input.setAttribute('aria-activedescendant', cur.id);
    } else {
      input.removeAttribute('aria-activedescendant');
    }
  }

  function selectItem(item) {
    suppressFocus = true;
    input.value = item.name;
    close();
    if (document.activeElement !== input) input.focus();
    suppressFocus = false;
  }

  function update() {
    const q = input.value.trim().toLowerCase();
    if (!q) {
      close();
      return;
    }
    const exact = [];
    const wordStart = [];
    const partial = [];
    for (const it of state.items) {
      const lower = it.name.toLowerCase();
      if (lower === q) exact.push(it);
      else if (lower.startsWith(q) || lower.split(/[^a-z0-9]+/).some((w) => w.startsWith(q))) wordStart.push(it);
      else if (lower.includes(q)) partial.push(it);
    }
    suggestions = [...exact, ...wordStart, ...partial].slice(0, 20);
    activeIndex = suggestions.length ? 0 : -1;
    listEl.textContent = '';
    if (suggestions.length === 0) {
      const li = document.createElement('li');
      li.className = 'suggest-empty';
      li.textContent = t('suggestions.empty');
      listEl.appendChild(li);
    } else {
      suggestions.forEach((it, idx) => {
        const li = document.createElement('li');
        li.id = `${listEl.id}-${idx}`;
        li.setAttribute('role', 'option');
        li.classList.toggle('active', idx === activeIndex);
        const nameEl = document.createElement('span');
        nameEl.className = 'suggest-name';
        nameEl.textContent = it.name;
        const cat = categoryLabel(it.category);
        li.appendChild(nameEl);
        if (cat) {
          const catEl = document.createElement('span');
          catEl.className = 'suggest-cat';
          catEl.textContent = cat;
          li.appendChild(catEl);
        }
        li.addEventListener('mousedown', (e) => {
          e.preventDefault();
          selectItem(it);
        });
        li.addEventListener('mouseenter', () => {
          activeIndex = idx;
          highlight();
        });
        listEl.appendChild(li);
      });
    }
    listEl.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    highlight();
  }

  input.addEventListener('input', update);
  input.addEventListener('focus', () => {
    if (!suppressFocus) update();
  });
  input.addEventListener('blur', () => {
    setTimeout(() => {
      if (document.activeElement !== input) close();
    }, 0);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (!suggestions.length && input.value.trim()) update();
      if (suggestions.length) {
        e.preventDefault();
        const dir = e.key === 'ArrowDown' ? 1 : -1;
        activeIndex = (activeIndex + dir + suggestions.length) % suggestions.length;
        highlight();
      }
    } else if (e.key === 'Enter') {
      if (!listEl.hidden && activeIndex >= 0 && suggestions[activeIndex]) {
        e.preventDefault();
        selectItem(suggestions[activeIndex]);
      }
    } else if (e.key === 'Escape') {
      if (!listEl.hidden) {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    } else if (e.key === 'Tab') {
      close();
    }
  });
  document.addEventListener('mousedown', (e) => {
    if (!listEl.hidden && !input.contains(e.target) && !listEl.contains(e.target)) close();
  });

  return {
    getValue: () => input.value.trim(),
    setValue: (v) => {
      input.value = v;
      close();
    },
    close,
  };
}

const giveItemCtl = setupItemSuggestions($('give-item'), $('give-suggestions'));
const groundItemCtl = setupItemSuggestions($('ground-item'), $('ground-suggestions'));

async function resolveItemName(controller) {
  const raw = controller.getValue();
  if (!raw) {
    showToastKey('item.enter', {}, true);
    return null;
  }
  const match = findItem(raw);
  if (match) {
    controller.setValue(match.name);
    return match.name;
  }
  const values = await confirmDialog({
    titleKey: 'item.notFoundTitle',
    textKey: 'item.notFoundText',
    textParams: { item: raw },
    fields: [],
    okKey: 'item.useAnyway',
  });
  if (!values) return null;
  return raw;
}

async function refreshState() {
  let data;
  try {
    data = await request('/api/state');
  } catch (err) {
    if (!loginView.hidden) return;
    state.online = false;
    state.scriptAllowed = false;
    if (err && err.data) setBannerResult(err.data, 'banner.serverOffline');
    else if (err && err.key && err.key !== 'error.loginRequired') {
      state.bannerState = { type: 'keyMessage', key: 'banner.serverOfflineReason', messageKey: err.key };
      renderBanner();
    } else setBannerKey('banner.serverOffline');
    updateActionState();
    return;
  }
  if (!data || typeof data !== 'object') return;
  state.online = data.online === true;
  state.scriptAllowed = state.online && data.scriptActive === true;
  state.players = assignPlayerKeys(Array.isArray(data.players) ? data.players : []);
  state.hour = Number.isInteger(data.hour) ? data.hour : null;
  state.minute = Number.isInteger(data.minute) ? data.minute : null;
  state.maxPlayers = Number.isInteger(data.maxPlayers) ? data.maxPlayers : null;

  if (!state.online) {
    setBannerKey('banner.serverOffline');
  } else if (data.scriptActive !== true) {
    setBannerKey('banner.scriptInactive');
  } else {
    setBannerKey(null);
  }

  syncMarkers(state.players);
  renderPlayers(state.players);
  ensureSelection();
  updateActionState();
  loadMapInfo();
}

function num(v, digits = 0) {
  return typeof v === 'number' && Number.isFinite(v)
    ? formatNumber(v, { minimumFractionDigits: digits, maximumFractionDigits: digits })
    : '–';
}

function playerStatusText(p) {
  if (p.alive === 0) return t('status.dead');
  if (p.unconscious) return t('status.unconscious');
  return '';
}

function syncMarkers(players) {
  const seen = new Set();
  for (const p of players) {
    const key = playerKey(p);
    seen.add(key);
    const hasPos = Number.isFinite(p.x) && Number.isFinite(p.z);
    let entry = playerMarkers.get(key);
    if (!hasPos) {
      if (entry) {
        entry.marker.remove();
        playerMarkers.delete(key);
      }
      continue;
    }
    if (!entry) {
      const marker = L.marker([p.z, p.x], {
        icon: L.divIcon({
          className: 'player-icon',
          html: '<div class="player-pin"><span class="player-dir"></span><span class="player-dot"></span><span class="player-label"><span class="player-label-name"></span><span class="player-label-state"></span></span></div>',
          iconSize: [0, 0],
          iconAnchor: [0, 0],
        }),
        keyboard: false,
        title: p.name || key,
      }).addTo(map);
      marker.on('click', () => selectPlayer(key));
      const root = marker.getElement();
      const pin = root ? root.querySelector('.player-pin') : null;
      entry = {
        marker,
        pin,
        dirEl: root ? root.querySelector('.player-dir') : null,
        nameEl: root ? root.querySelector('.player-label-name') : null,
        stateEl: root ? root.querySelector('.player-label-state') : null,
        current: { x: p.x, z: p.z },
        target: { x: p.x, z: p.z },
        from: { x: p.x, z: p.z },
        start: null,
        duration: 1800,
      };
      playerMarkers.set(key, entry);
    } else {
      entry.from = { ...entry.current };
      entry.target = { x: p.x, z: p.z };
      entry.start = performance.now();
      ensureAnim();
    }
    if (entry.nameEl) entry.nameEl.textContent = p.name || key;
    const status = playerStatusText(p);
    if (entry.stateEl) entry.stateEl.textContent = status;
    if (entry.dirEl) entry.dirEl.style.transform = `rotate(${Number.isFinite(p.dir) ? p.dir : 0}deg)`;
    if (entry.pin) {
      entry.pin.classList.toggle('dead', p.alive === 0);
      entry.pin.classList.toggle('unconscious', p.alive !== 0 && !!p.unconscious);
      entry.pin.classList.toggle('selected', key === state.selectedKey);
    }
  }
  for (const [key, entry] of playerMarkers) {
    if (!seen.has(key)) {
      entry.marker.remove();
      playerMarkers.delete(key);
    }
  }
}

function ensureAnim() {
  if (rafId === null) rafId = requestAnimationFrame(animStep);
}

function animStep(now) {
  let active = false;
  for (const entry of playerMarkers.values()) {
    if (entry.start === null) continue;
    const tFrac = Math.min(1, (now - entry.start) / entry.duration);
    const x = entry.from.x + (entry.target.x - entry.from.x) * tFrac;
    const z = entry.from.z + (entry.target.z - entry.from.z) * tFrac;
    entry.current = { x, z };
    entry.marker.setLatLng([z, x]);
    if (tFrac >= 1) {
      entry.start = null;
    } else {
      active = true;
    }
  }
  rafId = active ? requestAnimationFrame(animStep) : null;
}

function renderPlayers(players) {
  const seen = new Set();
  noPlayersEl.hidden = players.length > 0;
  const liveLabel = t('sidebar.liveLabel', { count: formatNumber(players.length) });
  sheetToggle.dataset.liveLabel = liveLabel;
  if (!appView.classList.contains('history-active')) sheetToggle.textContent = liveLabel;
  updateHeaderMeta();
  for (const p of players) {
    const key = playerKey(p);
    seen.add(key);
    let refs = playerButtons.get(key);
    if (!refs) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'player-item';
      const nameEl = document.createElement('span');
      nameEl.className = 'p-name';
      const statsEl = document.createElement('span');
      statsEl.className = 'p-stats';
      const stateEl = document.createElement('span');
      stateEl.className = 'p-state';
      btn.append(nameEl, statsEl, stateEl);
      btn.addEventListener('click', () => selectPlayer(key));
      refs = { btn, nameEl, statsEl, stateEl };
      playerButtons.set(key, refs);
    }
    refs.nameEl.textContent = p.name || key;
    const pingText = typeof p.ping === 'number' ? `${formatNumber(Math.round(p.ping))} ms` : '–';
    refs.statsEl.textContent = t('player.stats', {
      health: num(p.health),
      blood: num(p.blood),
      ping: pingText,
    });
    refs.stateEl.textContent = playerStatusText(p);
    refs.btn.classList.toggle('active', key === state.selectedKey);
    refs.btn.setAttribute('aria-pressed', key === state.selectedKey ? 'true' : 'false');
    playerListEl.appendChild(refs.btn);
  }
  for (const [key, refs] of playerButtons) {
    if (!seen.has(key)) {
      refs.btn.remove();
      playerButtons.delete(key);
    }
  }
}

function closeSelection() {
  if (!state.selectedKey) return;
  state.selectedKey = null;
  for (const refs of playerButtons.values()) {
    refs.btn.classList.remove('active');
    refs.btn.setAttribute('aria-pressed', 'false');
  }
  for (const entry of playerMarkers.values()) {
    if (entry.pin) entry.pin.classList.remove('selected');
  }
  renderSelected();
  updateActionState();
}

function selectPlayer(key) {
  if (state.selectedKey === key) {
    closeSelection();
    return;
  }
  state.selectedKey = key;
  for (const [id, refs] of playerButtons) {
    refs.btn.classList.toggle('active', id === key);
    refs.btn.setAttribute('aria-pressed', id === key ? 'true' : 'false');
  }
  for (const [id, entry] of playerMarkers) {
    if (entry.pin) entry.pin.classList.toggle('selected', id === key);
  }
  renderSelected();
  updateActionState();
  const p = state.players.find((x) => playerKey(x) === key);
  if (p) centerOnPlayer(p);
}

function ensureSelection() {
  if (state.selectedKey && !state.players.some((p) => playerKey(p) === state.selectedKey)) {
    state.selectedKey = null;
  }
  renderSelected();
}

function renderSelected() {
  const p = state.players.find((x) => playerKey(x) === state.selectedKey);
  if (!p) {
    selectedPanel.hidden = true;
    emptySelection.hidden = false;
    return;
  }
  emptySelection.hidden = true;
  selectedPanel.hidden = false;
  selectedName.textContent = p.name || playerKey(p);
  const status = playerStatusText(p);
  const pingText = typeof p.ping === 'number' ? `${formatNumber(Math.round(p.ping))} ms` : '–';
  const baseParams = { health: num(p.health), blood: num(p.blood), ping: pingText };
  selectedMeta.textContent = status
    ? t('player.statsWithStatus', { ...baseParams, status })
    : t('player.stats', baseParams);

  const tpPlayer = $('tp-player');
  const prevPlayer = tpPlayer.value;
  tpPlayer.textContent = '';
  const emptyOpt = document.createElement('option');
  emptyOpt.value = '';
  emptyOpt.textContent = t('live.playerEmpty');
  tpPlayer.appendChild(emptyOpt);
  for (const other of state.players) {
    if (!other || playerKey(other) === playerKey(p)) continue;
    if (!Number.isFinite(other.x) || !Number.isFinite(other.z)) continue;
    const opt = document.createElement('option');
    opt.value = playerKey(other);
    opt.textContent = other.name || playerKey(other);
    tpPlayer.appendChild(opt);
  }
  if (prevPlayer && [...tpPlayer.options].some((o) => o.value === prevPlayer)) {
    tpPlayer.value = prevPlayer;
  }
}

function updateActionState() {
  const allowed = state.scriptAllowed;
  for (const id of scriptControlIds) {
    const el = $(id);
    if (el) el.disabled = !allowed;
  }
  const p = state.players.find((x) => playerKey(x) === state.selectedKey);
  const canRcon = !!p && Number.isInteger(p.rconId);
  for (const id of ['kick-btn', 'ban-btn']) {
    const el = $(id);
    if (!el) continue;
    el.disabled = !canRcon;
    el.title = canRcon ? '' : t('player.noRcon');
  }
  $('tp-player-use').disabled = !allowed || !$('tp-player').value;
  $('tp-place-use').disabled = !allowed || $('tp-place').value === '';
  if (!allowed) {
    if (pickMode) pickMode = null;
    giveItemCtl.close();
    groundItemCtl.close();
  }
  updatePickUi();
}

function updatePickHint() {
  if (pickMode === 'teleport') pickHintText.textContent = t('map.pickHintTeleport');
  else if (pickMode === 'ground') pickHintText.textContent = t('map.pickHintGround');
  else pickHintText.textContent = t('map.pickHintDefault');
}

function updatePickUi() {
  pickHint.hidden = !pickMode;
  updatePickHint();
  if (map) map.getContainer().style.cursor = pickMode ? 'crosshair' : '';
}

function startPick(mode) {
  if (!state.scriptAllowed) return;
  if (!worldValid()) {
    showToastKey('map.worldUnknown', {}, true);
    return;
  }
  pickMode = mode;
  updatePickUi();
  if (window.matchMedia('(max-width: 820px)').matches) {
    sidebar.classList.remove('open');
    sheetToggle.setAttribute('aria-expanded', 'false');
  }
}

function stopPick() {
  pickMode = null;
  updatePickUi();
}

document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape' || e.defaultPrevented) return;
  if (dialog.open) return;
  if (pickMode) {
    e.preventDefault();
    stopPick();
    return;
  }
  if (state.selectedKey) {
    e.preventDefault();
    closeSelection();
  }
});

$('pick-cancel').addEventListener('click', () => stopPick());
$('deselect-btn').addEventListener('click', closeSelection);

async function runAction(fn, fallbackKey) {
  try {
    const data = await fn();
    showToastResult(data, fallbackKey);
    refreshState();
    loadLog();
    return true;
  } catch (err) {
    if (err && err.data) showToastResult(err.data, fallbackKey, true);
    else if (err && err.key) showToastKey(err.key, {}, true);
    else showToastText(err && err.message ? err.message : t('toast.actionFailed'), true);
    return false;
  }
}

function selectedPlayer() {
  return state.players.find((x) => playerKey(x) === state.selectedKey) || null;
}

function parseCoord(id) {
  const v = Number.parseFloat($(id).value);
  return Number.isFinite(v) ? v : null;
}

$('tp-pick').addEventListener('click', () => startPick('teleport'));
$('ground-pick').addEventListener('click', () => startPick('ground'));

$('tp-player-use').addEventListener('click', () => {
  const key = $('tp-player').value;
  const other = state.players.find((x) => playerKey(x) === key);
  if (!other || !Number.isFinite(other.x) || !Number.isFinite(other.z)) {
    showToastKey('player.noPosition', {}, true);
    return;
  }
  $('tp-x').value = Math.round(other.x * 10) / 10;
  $('tp-z').value = Math.round(other.z * 10) / 10;
});

$('tp-place-use').addEventListener('click', () => {
  const raw = $('tp-place').value;
  const place = raw === '' ? null : state.sortedPlaces[Number(raw)];
  if (!place) {
    showToastKey('validation.placeNotFound', {}, true);
    return;
  }
  $('tp-x').value = place.x;
  $('tp-z').value = place.z;
});

$('tp-player').addEventListener('change', updateActionState);
$('tp-place').addEventListener('change', updateActionState);

async function openTeleportConfirm() {
  if (!state.scriptAllowed) return;
  const p = selectedPlayer();
  if (!p) return;
  if (typeof p.uid !== 'string' || !p.uid) {
    showToastKey('player.noUid', {}, true);
    return;
  }
  const x = parseCoord('tp-x');
  const z = parseCoord('tp-z');
  if (x === null || z === null) {
    showToastKey('validation.enterXZ', {}, true);
    return;
  }
  if (!worldValid()) {
    showToastKey('map.worldUnknown', {}, true);
    return;
  }
  if (!coordsInWorld(x, z)) {
    showToastKey('map.coordOutOfRange', { max: state.worldSize }, true);
    return;
  }
  const values = await confirmDialog({
    titleKey: 'dialog.teleport.title',
    textKey: 'dialog.teleport.text',
    textParams: { name: p.name || playerKey(p), x, z },
    fields: [],
    okKey: 'dialog.teleport.ok',
  });
  if (!values) return;
  runAction(
    () => request('/api/command', { method: 'POST', body: { type: 'teleport', uid: p.uid, x, z } }),
    'toast.teleportDone',
  );
}

$('tp-submit').addEventListener('click', openTeleportConfirm);

$('give-btn').addEventListener('click', async () => {
  if (!state.scriptAllowed) return;
  const p = selectedPlayer();
  if (!p) return;
  if (typeof p.uid !== 'string' || !p.uid) {
    showToastKey('player.noUid', {}, true);
    return;
  }
  const count = Number.parseInt($('give-count').value, 10);
  const mode = $('give-mode').value;
  if (!Number.isInteger(count) || count < 1 || count > 20) {
    showToastKey('validation.countRange', {}, true);
    return;
  }
  const item = await resolveItemName(giveItemCtl);
  if (!item) return;
  runAction(
    () => request('/api/command', { method: 'POST', body: { type: 'spawn', uid: p.uid, item, count, mode } }),
    'toast.itemGiven',
  );
});

$('heal-btn').addEventListener('click', () => {
  if (!state.scriptAllowed) return;
  const p = selectedPlayer();
  if (!p) return;
  if (typeof p.uid !== 'string' || !p.uid) {
    showToastKey('player.noUid', {}, true);
    return;
  }
  runAction(
    () => request('/api/command', { method: 'POST', body: { type: 'heal', uid: p.uid } }),
    'toast.healed',
  );
});

$('notify-send').addEventListener('click', () => {
  if (!state.scriptAllowed) return;
  const p = selectedPlayer();
  if (!p) return;
  if (typeof p.uid !== 'string' || !p.uid) {
    showToastKey('player.noUid', {}, true);
    return;
  }
  const text = $('notify-text').value.trim();
  if (!text) {
    showToastKey('validation.pleaseMessage', {}, true);
    return;
  }
  const uid = p.uid;
  const key = playerKey(p);
  runAction(
    () => request('/api/command', { method: 'POST', body: { type: 'notify', uid, text } }),
    'toast.messageSent',
  ).then((ok) => {
    if (ok && state.selectedKey === key) $('notify-text').value = '';
  });
});

$('kick-btn').addEventListener('click', async () => {
  const p = selectedPlayer();
  if (!p) return;
  if (!Number.isInteger(p.rconId)) {
    showToastKey('player.noRcon', {}, true);
    return;
  }
  const values = await confirmDialog({
    titleKey: 'dialog.kick.title',
    textKey: 'dialog.kick.text',
    textParams: { name: p.name || playerKey(p) },
    fields: [{ name: 'reason', labelKey: 'dialog.kick.reason', type: 'text', value: '' }],
    okKey: 'dialog.kick.ok',
  });
  if (!values) return;
  const rconId = p.rconId;
  const name = p.name || '';
  runAction(
    () => request('/api/kick', { method: 'POST', body: { rconId, name, reason: values.reason || '' } }),
    'toast.kicked',
  );
});

$('ban-btn').addEventListener('click', async () => {
  const p = selectedPlayer();
  if (!p) return;
  if (!Number.isInteger(p.rconId)) {
    showToastKey('player.noRcon', {}, true);
    return;
  }
  const values = await confirmDialog({
    titleKey: 'dialog.ban.title',
    textKey: 'dialog.ban.text',
    textParams: { name: p.name || playerKey(p) },
    fields: [
      { name: 'minutes', labelKey: 'dialog.ban.minutes', type: 'number', value: '0', min: 0, step: 1, required: true },
      { name: 'reason', labelKey: 'dialog.ban.reason', type: 'text', value: '' },
    ],
    okKey: 'dialog.ban.ok',
  });
  if (!values) return;
  const minutes = Number.parseInt(values.minutes, 10);
  if (!Number.isInteger(minutes) || minutes < 0) {
    showToastKey('validation.invalidDuration', {}, true);
    return;
  }
  const rconId = p.rconId;
  const name = p.name || '';
  runAction(
    () => request('/api/ban', { method: 'POST', body: { rconId, name, minutes, reason: values.reason || '' } }),
    'toast.banned',
  );
});

$('ground-spawn').addEventListener('click', async () => {
  if (!state.scriptAllowed) return;
  const x = parseCoord('ground-x');
  const z = parseCoord('ground-z');
  const count = Number.parseInt($('ground-count').value, 10);
  if (x === null || z === null) {
    showToastKey('validation.pleaseCoords', {}, true);
    return;
  }
  if (!worldValid()) {
    showToastKey('map.worldUnknown', {}, true);
    return;
  }
  if (!coordsInWorld(x, z)) {
    showToastKey('map.coordOutOfRange', { max: state.worldSize }, true);
    return;
  }
  if (!Number.isInteger(count) || count < 1 || count > 20) {
    showToastKey('validation.countRange', {}, true);
    return;
  }
  const item = await resolveItemName(groundItemCtl);
  if (!item) return;
  runAction(
    () => request('/api/command', { method: 'POST', body: { type: 'spawn', mode: 'ground', x, z, item, count } }),
    'toast.itemDropped',
  );
});

$('say-send').addEventListener('click', () => {
  const text = $('say-text').value.trim();
  if (!text) {
    showToastKey('validation.pleaseMessage', {}, true);
    return;
  }
  runAction(() => request('/api/say', { method: 'POST', body: { text } }), 'toast.messageSent').then((ok) => {
    if (ok) $('say-text').value = '';
  });
});

$('log-refresh').addEventListener('click', loadLog);

function actionLabel(action) {
  if (!action) return '?';
  const key = `action.${action}`;
  return hasTranslation(key) ? t(key) : action;
}

function renderLog() {
  logList.textContent = '';
  for (const entry of state.logEntries) {
    const li = document.createElement('li');
    if (entry && entry.ok === false) li.classList.add('log-fail');
    const time = document.createElement('span');
    time.className = 'log-time';
    let tsText = '';
    if (entry && entry.ts) {
      const d = new Date(entry.ts);
      tsText = Number.isNaN(d.getTime()) ? String(entry.ts) : formatDateTime(d);
    }
    time.textContent = `${tsText} · ${entry && entry.action ? actionLabel(entry.action) : '?'}`;
    const msg = document.createElement('span');
    msg.className = 'log-msg';
    msg.textContent = entry ? translateResult(entry, '') : '';
    li.append(time, msg);
    logList.appendChild(li);
  }
}

async function loadLog() {
  try {
    const data = await request('/api/log?limit=100');
    if (!Array.isArray(data)) return;
    state.logEntries = data;
    renderLog();
  } catch {
    // Keep the existing log.
  }
}

function cancelDialog() {
  if (!dialogState) return;
  const s = dialogState;
  dialogState = null;
  dialog.close();
  s.resolve(null);
}

dialog.addEventListener('cancel', (e) => {
  e.preventDefault();
  cancelDialog();
});

confirmCancel.addEventListener('click', cancelDialog);

confirmForm.addEventListener('submit', (e) => {
  e.preventDefault();
  if (!dialogState) return;
  if (!confirmForm.checkValidity()) {
    confirmForm.reportValidity();
    return;
  }
  const values = {};
  for (const field of dialogState.fields) {
    const input = confirmFields.querySelector(`[name="${field.name}"]`);
    values[field.name] = input ? input.value.trim() : '';
  }
  const s = dialogState;
  dialogState = null;
  dialog.close();
  s.resolve(values);
});

function renderConfirmDialog(buildFields) {
  if (!dialogState) return;
  confirmTitle.textContent = t(dialogState.titleKey, dialogState.titleParams || {});
  confirmText.textContent = dialogState.textKey
    ? t(dialogState.textKey, dialogState.textParams || {})
    : dialogState.text || '';
  confirmOk.textContent = t(dialogState.okKey || 'common.confirm');
  if (!buildFields) {
    for (const field of dialogState.fields) {
      const label = confirmFields.querySelector(`label[for="field-${field.name}"]`);
      if (label && label.firstChild) {
        label.firstChild.textContent = t(field.labelKey || field.label || field.name);
      }
    }
    return;
  }
  confirmFields.textContent = '';
  for (const field of dialogState.fields) {
    const id = `field-${field.name}`;
    const label = document.createElement('label');
    label.htmlFor = id;
    label.appendChild(document.createTextNode(t(field.labelKey || field.label || field.name)));
    const input = document.createElement('input');
    input.type = field.type || 'text';
    input.id = id;
    input.name = field.name;
    input.value = field.value ?? '';
    input.autocomplete = 'off';
    if (field.min !== undefined) input.min = String(field.min);
    if (field.step !== undefined) input.step = String(field.step);
    if (field.placeholder) input.placeholder = field.placeholder;
    if (field.required) input.required = true;
    label.appendChild(input);
    confirmFields.appendChild(label);
  }
}

function confirmDialog({ titleKey, titleParams, textKey, textParams, text, fields = [], okKey = 'common.confirm' }) {
  if (dialog.open) dialog.close();
  return new Promise((resolve) => {
    dialogState = { resolve, titleKey, titleParams, textKey, textParams, text, fields, okKey };
    renderConfirmDialog(true);
    dialog.showModal();
  });
}

function renderAllDynamic() {
  updateLanguageButtons();
  applyServerName();
  updateHeaderMeta();
  renderPlayers(state.players);
  ensureSelection();
  updateActionState();
  updatePickHint();
  renderCoords(lastCoords.x, lastCoords.z);
  updateGridLabels();
  updatePlaceVisibility();
  populatePlaceSelect();
  renderMapNotice();
  renderBanner();
  renderLog();
  renderToast();
  renderLoginError();
  if (dialogState && dialog.open) renderConfirmDialog(false);
  giveItemCtl.close();
  groundItemCtl.close();
}

function registerLanguageSwitches() {
  for (const btn of document.querySelectorAll('.lang-btn')) {
    btn.addEventListener('click', () => {
      setLanguage(btn.dataset.lang);
    });
  }
}

async function loadPublicInfo() {
  try {
    const res = await fetch('/api/public', { credentials: 'same-origin' });
    if (!res.ok) throw new Error('public info unavailable');
    const data = await res.json();
    const serverName =
      data && typeof data.serverName === 'string' && data.serverName.trim() ? data.serverName.trim() : 'DayZ Admin';
    const defaultLang =
      data && (data.defaultLang === 'en' || data.defaultLang === 'de' || data.defaultLang === 'auto')
        ? data.defaultLang
        : 'auto';
    const version = data && typeof data.version === 'string' ? data.version : '';
    state.publicInfo = { serverName, defaultLang, version };
  } catch {
    state.publicInfo = { serverName: 'DayZ Admin', defaultLang: 'auto', version: '' };
  }
  return state.publicInfo;
}

onLanguageChange(() => {
  renderAllDynamic();
});

registerLanguageSwitches();

(async function init() {
  const info = await loadPublicInfo();
  applyServerName();
  await initI18n({ defaultLang: info.defaultLang });
  updateLanguageButtons();
  applyServerName();
  renderAllDynamic();
  try {
    const res = await fetch('/api/session', { credentials: 'same-origin' });
    const data = await res.json().catch(() => null);
    if (res.ok && data && data.authenticated) showApp();
    else showLogin();
  } catch {
    showLogin();
  }
})();
