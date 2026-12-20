import {
  t,
  getLocale,
  hasTranslation,
  onLanguageChange,
  translateResult,
  formatNumber,
  baseObjectType,
  objectLabel,
} from './i18n.js';

export const PLAYER_COLORS = [
  '#0072B2',
  '#E69F00',
  '#009E73',
  '#D55E00',
  '#CC79A7',
  '#56B4E9',
  '#F0E442',
  '#FFFFFF',
];

export const UNKNOWN_COLOR = '#8b918d';

const CATEGORY_KINDS = {
  connections: ['connect', 'disconnect', 'unconscious', 'conscious'],
  combat: ['kill', 'hit_player', 'hit_infected', 'hit_other'],
  deaths: ['death'],
  building: ['build', 'unbuild'],
  other: ['other'],
};

const KIND_LABEL_KEYS = {
  connect: 'kind.connection',
  disconnect: 'kind.connection',
  unconscious: 'kind.unconscious',
  conscious: 'kind.unconscious',
  death: 'kind.death',
  kill: 'kind.combat',
  hit_player: 'kind.combat',
  hit_infected: 'kind.combat',
  hit_other: 'kind.combat',
  build: 'kind.build',
  unbuild: 'kind.build',
  other: 'kind.other',
};

const EVENT_PAGE = 100;
const TRACK_MAX_RANGE = 7 * 86400;
const CLUSTER_ZOOM_MAX = -2;
const CLUSTER_CELL = 60;
const GAP_SKIP = 300;
const TWO_HOURS = 7200;

export const PLAYBACK_SPEEDS = [10, 60, 300, 1800];

function num(v) {
  return typeof v === 'number' && Number.isFinite(v);
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

export function formatLocalWhen(ts, nowMs = Date.now(), withSeconds = false) {
  if (!num(ts)) return t('time.dash', {}, '–');
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return t('time.dash', {}, '–');
  const now = nowMs instanceof Date ? nowMs : new Date(nowMs);
  const dayStart = (dt) => new Date(dt.getFullYear(), dt.getMonth(), dt.getDate()).getTime();
  const dayDiff = Math.round((dayStart(now) - dayStart(d)) / 86400000);
  const locale = getLocale();
  let time;
  try {
    const opts = { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' };
    if (withSeconds) opts.second = '2-digit';
    time = new Intl.DateTimeFormat(locale, opts).format(d);
  } catch {
    time = withSeconds
      ? `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
      : `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }
  if (dayDiff === 0) return `${t('time.today', {}, 'today')} ${time}`;
  if (dayDiff === 1) return `${t('time.yesterday', {}, 'yesterday')} ${time}`;
  let date;
  try {
    date = new Intl.DateTimeFormat(locale, { day: '2-digit', month: '2-digit', year: 'numeric' }).format(d);
  } catch {
    date = `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}.${d.getFullYear()}`;
  }
  return `${date} ${time}`;
}

export function formatDuration(seconds) {
  if (!num(seconds) || seconds < 0) return t('time.dash', {}, '–');
  const s = Math.round(seconds);
  if (s < 60) return t('duration.second', { count: s }, `${s} s`);
  const m = Math.floor(s / 60);
  if (m < 60) return t('duration.minute', { count: m }, `${m} min`);
  const h = Math.floor(m / 60);
  const rm = m % 60;
  if (h < 24) {
    const hours = t('duration.hour', { count: h }, `${h} h`);
    return rm ? `${hours} ${t('duration.minute', { count: rm }, `${rm} min`)}` : hours;
  }
  const d = Math.floor(h / 24);
  const rh = h % 24;
  const days = t('duration.day', { count: d }, `${d} d`);
  return rh ? `${days} ${t('duration.hour', { count: rh }, `${rh} h`)}` : days;
}

export function shapeForStructure(s) {
  if (!s || typeof s !== 'object') return 'container';
  const type = typeof s.type === 'string' ? s.type.toLowerCase() : '';
  const label = typeof s.label === 'string' ? s.label.toLowerCase() : '';
  if (type) {
    if (type.includes('fence')) return 'fence';
    if (type.includes('tower')) return 'tower';
    if (type.includes('flag') || type.includes('territory')) return 'flag';
    if (type.includes('tent')) return 'tent';
    if (type.includes('stash') || type.includes('hide') || type.includes('underground')) return 'hide';
    return 'container';
  }
  if (label) {
    if (label.includes('fence')) return 'fence';
    if (label.includes('tower')) return 'tower';
    if (label.includes('flag')) return 'flag';
    if (label.includes('tent')) return 'tent';
    if (label.includes('stash') || label.includes('hide') || label.includes('underground')) return 'hide';
  }
  return 'container';
}

function structureTypeKey(s) {
  if (!s || typeof s !== 'object') return '';
  return baseObjectType(s.type || s.label || '');
}

export function filterBuilds(structures, { owner = '__all__', type = '__all__', showGone = false, showLoot = false } = {}) {
  if (!Array.isArray(structures)) return [];
  return structures.filter((s) => {
    if (!s) return false;
    if (s.loot === true && !showLoot) return false;
    if (s.status === 'gone' && !showGone) return false;
    if (owner === '__unknown__') {
      if (s.owner_uid) return false;
    } else if (owner !== '__all__' && s.owner_uid !== owner) {
      return false;
    }
    if (type !== '__all__' && structureTypeKey(s) !== baseObjectType(type)) return false;
    return true;
  });
}

export function splitSegments(points) {
  const segments = [];
  let current = [];
  for (const p of Array.isArray(points) ? points : []) {
    if (p === null || p === undefined) {
      if (current.length) {
        segments.push(current);
        current = [];
      }
      continue;
    }
    if (!Array.isArray(p) || p.length < 3) continue;
    const ts = Number(p[0]);
    const x = Number(p[1]);
    const z = Number(p[2]);
    if (!Number.isFinite(ts) || !Number.isFinite(x) || !Number.isFinite(z)) continue;
    if (current.length && ts < current[current.length - 1][0]) continue;
    current.push([ts, x, z]);
  }
  if (current.length) segments.push(current);
  return segments;
}

function lerpPoint(a, b, t) {
  if (t <= a[0]) return { x: a[1], z: a[2] };
  if (t >= b[0]) return { x: b[1], z: b[2] };
  const dt = b[0] - a[0];
  const f = dt > 0 ? (t - a[0]) / dt : 0;
  return { x: a[1] + (b[1] - a[1]) * f, z: a[2] + (b[2] - a[2]) * f };
}

export function sampleAtTime(points, t) {
  if (!num(t)) return null;
  for (const seg of splitSegments(points)) {
    const first = seg[0][0];
    const last = seg[seg.length - 1][0];
    if (t < first || t > last) continue;
    if (seg.length === 1) return { x: seg[0][1], z: seg[0][2], ts: t };
    let lo = 0;
    let hi = seg.length - 1;
    while (lo < hi - 1) {
      const mid = (lo + hi) >> 1;
      if (seg[mid][0] <= t) lo = mid;
      else hi = mid;
    }
    if (t <= seg[lo][0]) return { x: seg[lo][1], z: seg[lo][2], ts: t };
    const p = lerpPoint(seg[lo], seg[hi], t);
    return { x: p.x, z: p.z, ts: t };
  }
  return null;
}

export function splitTrackAt(points, t) {
  const past = [];
  const future = [];
  let position = null;
  if (!num(t)) return { past, future, position };
  for (const seg of splitSegments(points)) {
    const first = seg[0][0];
    const last = seg[seg.length - 1][0];
    if (last <= t) {
      past.push(seg.map((p) => [...p]));
      if (last === t) position = { x: seg[seg.length - 1][1], z: seg[seg.length - 1][2], ts: t };
      continue;
    }
    if (first > t) {
      future.push(seg.map((p) => [...p]));
      continue;
    }
    let idx = 0;
    while (idx < seg.length - 1 && seg[idx + 1][0] <= t) idx += 1;
    const a = seg[idx];
    const b = seg[idx + 1] || seg[idx];
    const p = lerpPoint(a, b, t);
    position = { x: p.x, z: p.z, ts: t };
    const pAst = seg.slice(0, idx + 1).map((q) => [...q]);
    if (t > a[0]) pAst.push([t, p.x, p.z]);
    if (pAst.length) past.push(pAst);
    const pFut = [];
    if (t < b[0]) {
      if (t === a[0]) pFut.push([a[0], a[1], a[2]]);
      else pFut.push([t, p.x, p.z]);
      pFut.push([b[0], b[1], b[2]]);
    }
    pFut.push(...seg.slice(idx + 2).map((q) => [...q]));
    if (pFut.length) future.push(pFut);
  }
  return { past, future, position };
}

export function tracksAtTime(tracks, t) {
  const out = [];
  for (const track of Array.isArray(tracks) ? tracks : []) {
    if (!track || typeof track.uid !== 'string') continue;
    const pos = sampleAtTime(track.points, t);
    if (!pos) continue;
    out.push({ uid: track.uid, name: track.name || track.uid, x: pos.x, z: pos.z });
  }
  return out;
}

export function clusterPoints(items, project, maxZoom, zoom, cellSize = CLUSTER_CELL) {
  if (!Array.isArray(items) || items.length === 0) return [];
  if (zoom > maxZoom) return items.map((item) => ({ items: [item] }));
  const cells = new Map();
  for (const item of items) {
    const pt = project(item);
    const key = `${Math.floor(pt.x / cellSize)}:${Math.floor(pt.y / cellSize)}`;
    let group = cells.get(key);
    if (!group) {
      group = [];
      cells.set(key, group);
    }
    group.push(item);
  }
  return [...cells.values()].map((group) => ({ items: group }));
}

export function trackTimeBounds(tracks) {
  let start = Infinity;
  let end = -Infinity;
  for (const track of Array.isArray(tracks) ? tracks : []) {
    if (!track || !Array.isArray(track.points)) continue;
    for (const seg of splitSegments(track.points)) {
      for (const p of seg) {
        if (p[0] < start) start = p[0];
        if (p[0] > end) end = p[0];
      }
    }
  }
  if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
  return { start, end };
}

export function defaultPlaybackSpeed(durationSeconds) {
  return num(durationSeconds) && durationSeconds > TWO_HOURS ? 300 : 60;
}

export function nextPlaybackTime(tracks, t, gapLimit = GAP_SKIP) {
  if (!num(t)) return null;
  let active = false;
  let prev = -Infinity;
  let next = Infinity;
  for (const track of Array.isArray(tracks) ? tracks : []) {
    if (!track || !Array.isArray(track.points)) continue;
    if (sampleAtTime(track.points, t)) active = true;
    for (const seg of splitSegments(track.points)) {
      for (const p of seg) {
        const ts = p[0];
        if (ts <= t) {
          if (ts > prev) prev = ts;
        } else if (ts < next) {
          next = ts;
        }
      }
    }
  }
  if (active || !Number.isFinite(next)) return null;
  if (!Number.isFinite(prev)) return next;
  return next - prev > gapLimit ? next : null;
}

export function initHistory(ctx) {
  if (!ctx || !ctx.map || !globalThis.L || initHistory._done) return;
  initHistory._done = true;
  const L = globalThis.L;
  const map = ctx.map;
  const $ = (id) => document.getElementById(id);
  const appView = $('app-view');
  const sidebar = $('sidebar');
  const sheetToggle = $('sheet-toggle');

  const els = {
    tabLive: $('tab-live'),
    tabLogbook: $('tab-logbook'),
    tabBuilds: $('tab-builds'),
    panelLive: $('panel-live'),
    panelLogbook: $('panel-logbook'),
    panelBuilds: $('panel-builds'),
    logbookNotice: $('logbook-notice'),
    logbookClose: $('logbook-close'),
    buildsNotice: $('builds-notice'),
    buildsClose: $('builds-close'),
    modeEvents: $('logbook-mode-events'),
    modeMoves: $('logbook-mode-moves'),
    eventsView: $('logbook-events-view'),
    movesView: $('logbook-moves-view'),
    search: $('logbook-search'),
    playersList: $('logbook-players'),
    selected: $('logbook-selected'),
    selectedName: $('logbook-selected-name'),
    selectedClear: $('logbook-selected-clear'),
    sessionsList: $('logbook-sessions'),
    filters: $('logbook-filters'),
    eventsList: $('logbook-events'),
    eventsEmpty: $('logbook-events-empty'),
    moreBtn: $('logbook-more'),
    movesFrom: $('moves-from'),
    movesTo: $('moves-to'),
    movesApply: $('moves-apply'),
    movesPlayers: $('moves-players'),
    movesSessions: $('moves-sessions'),
    movesInfo: $('moves-info'),
    quickButtons: document.querySelectorAll('[data-quick-range]'),
    buildsInfo: $('builds-info'),
    buildsLayerToggle: $('builds-layer-toggle'),
    buildsGoneToggle: $('builds-gone-toggle'),
    buildsLootToggle: $('builds-loot-toggle'),
    buildsOwner: $('builds-owner-filter'),
    buildsType: $('builds-type-filter'),
    buildsList: $('builds-list'),
    buildsEmpty: $('builds-empty'),
    timeline: $('history-timeline'),
    timelineTime: $('timeline-time'),
    timelineSlider: $('timeline-slider'),
    timelinePlay: $('timeline-play'),
    timelineSpeed: $('timeline-speed'),
    timelineClose: $('history-close'),
  };

  let activeTab = 'live';
  let logbookMode = 'events';
  let historyDisabled = false;

  let historyPlayers = [];
  let playersLoaded = false;
  let playerColors = new Map();
  const sessionsCache = new Map();

  let selectedUid = null;
  let events = [];
  let eventsHasMore = false;
  let eventsLastId = null;
  let eventsSeq = 0;
  let eventsInitialized = false;
  let activeEventKey = null;

  let rangeStart = null;
  let rangeEnd = null;
  let timelineStart = null;
  let timelineEnd = null;
  let selectedMoveUids = new Set();
  let trackData = [];
  let currentTime = null;
  let playing = false;
  let speed = 60;
  let speedUserChosen = false;
  let rafId = null;
  let lastFrame = 0;
  let lastRenderFrame = 0;
  let trackSeq = 0;
  let moveSessionsSeq = 0;
  let fitTimer = null;
  let fitRaf = null;

  let buildsData = null;
  let buildsScannedAt = null;
  let buildsLoaded = false;
  let buildsLayerVisible = false;

  let movesInfoState = null;
  let eventsEmptyState = { key: 'logbook.noEvents', params: {} };
  let logbookNoticeState = null;
  let buildsNoticeState = null;

  const highlightLayer = L.layerGroup().addTo(map);
  const trackBaseLayer = L.layerGroup().addTo(map);
  const trackProgressLayer = L.layerGroup().addTo(map);
  const trackMarkerLayer = L.layerGroup().addTo(map);
  const buildsLayer = L.layerGroup();
  const trackRenderer = L.canvas({ padding: 0.5 });

  function noticeText(state) {
    if (!state) return '';
    if (state.type === 'key') return t(state.key, state.params || {});
    if (state.type === 'result') {
      return translateResult(state.data, t(state.fallbackKey || 'logbook.loadFailed'));
    }
    return state.text || '';
  }

  function renderNotice(el, state, isError = false) {
    if (!el) return;
    el.hidden = !state;
    el.classList.toggle('error', isError && !!state);
    el.textContent = noticeText(state);
    el._noticeState = state;
    el._noticeIsError = isError;
  }

  function setLogbookNotice(state, isError = false) {
    logbookNoticeState = state;
    renderNotice(els.logbookNotice, state, isError);
  }

  function setBuildsNotice(state, isError = false) {
    buildsNoticeState = state;
    renderNotice(els.buildsNotice, state, isError);
  }

  function rerenderNotices() {
    renderNotice(els.logbookNotice, logbookNoticeState, els.logbookNotice ? els.logbookNotice._noticeIsError : false);
    renderNotice(els.buildsNotice, buildsNoticeState, els.buildsNotice ? els.buildsNotice._noticeIsError : false);
  }

  function clearNotices() {
    historyDisabled = false;
    setLogbookNotice(null);
    setBuildsNotice(null);
  }

  function handleError(err) {
    if (!err) return;
    if (err.status === 503) {
      historyDisabled = true;
      const state = { type: 'key', key: 'logbook.disabled' };
      setLogbookNotice(state, false);
      setBuildsNotice(state, false);
      return;
    }
    if (err.status === 401) return;
    let state;
    if (err.data && typeof err.data === 'object') {
      state = { type: 'result', data: err.data, fallbackKey: 'logbook.loadFailed' };
    } else if (err.key) {
      state = { type: 'key', key: err.key };
    } else {
      state = { type: 'text', text: err.message || t('logbook.loadFailed') };
    }
    if (activeTab === 'builds') setBuildsNotice(state, true);
    else setLogbookNotice(state, true);
  }

  async function apiGet(path) {
    let res;
    try {
      res = await fetch(path, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    } catch {
      const err = new Error(t('error.network'));
      err.status = 0;
      err.key = 'error.network';
      throw err;
    }
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (res.status === 401) {
      clearTracks();
      if (ctx.showLogin) ctx.showLogin();
      const err = new Error(t('error.loginRequired'));
      err.status = 401;
      err.key = 'error.loginRequired';
      throw err;
    }
    if (res.status === 503) {
      const err = new Error(translateResult(data, '') || t('logbook.historyOff'));
      err.status = 503;
      err.data = data;
      throw err;
    }
    if (!res.ok || (data && data.ok === false)) {
      const err = new Error(translateResult(data, '') || t('error.requestFailed'));
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function assignPlayerColors() {
    const sorted = [...historyPlayers].sort((a, b) => a.uid.localeCompare(b.uid));
    playerColors = new Map();
    sorted.forEach((p, i) => {
      playerColors.set(p.uid, PLAYER_COLORS[i % PLAYER_COLORS.length]);
    });
  }

  function colorForUid(uid) {
    if (!uid) return UNKNOWN_COLOR;
    return playerColors.get(uid) || UNKNOWN_COLOR;
  }

  function findPlayer(uid) {
    return historyPlayers.find((p) => p.uid === uid) || null;
  }

  function displayName(uid, fallback) {
    const p = findPlayer(uid);
    if (p && p.name) return p.name;
    return fallback || uid || t('player.unknown');
  }

  async function ensurePlayers(force = false) {
    if (playersLoaded && !force) return true;
    try {
      const data = await apiGet('/api/history/players');
      if (!Array.isArray(data)) throw new Error(t('error.invalidPlayerList'));
      historyPlayers = data
        .filter((p) => p && typeof p.uid === 'string' && p.uid && typeof p.name === 'string')
        .map((p) => ({
          uid: p.uid,
          name: p.name,
          names: Array.isArray(p.names) ? p.names.filter((n) => typeof n === 'string' && n) : [],
          firstSeen: num(p.firstSeen) ? p.firstSeen : null,
          lastSeen: num(p.lastSeen) ? p.lastSeen : null,
          sessions: Number.isInteger(p.sessions) ? p.sessions : 0,
          playSeconds: num(p.playSeconds) ? p.playSeconds : 0,
          deaths: Number.isInteger(p.deaths) ? p.deaths : 0,
          online: p.online === true,
        }));
      playersLoaded = true;
      assignPlayerColors();
      clearNotices();
      renderLogbookPlayers();
      renderMovePlayers();
      populateBuildOwnerFilter();
      renderBuildsList();
      if (buildsLayerVisible && activeTab === 'builds') renderBuildsMap();
      return true;
    } catch (err) {
      handleError(err);
      return false;
    }
  }

  function updateTabs() {
    const tabs = [
      ['live', els.tabLive, els.panelLive],
      ['logbook', els.tabLogbook, els.panelLogbook],
      ['builds', els.tabBuilds, els.panelBuilds],
    ];
    for (const [name, btn, panel] of tabs) {
      if (!btn || !panel) continue;
      const on = activeTab === name;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
      panel.hidden = !on;
    }
    if (appView) appView.classList.toggle('history-active', activeTab !== 'live');
    if (sheetToggle) {
      if (activeTab === 'logbook') sheetToggle.textContent = t('tabs.logbook');
      else if (activeTab === 'builds') sheetToggle.textContent = t('tabs.builds');
      else sheetToggle.textContent = sheetToggle.dataset.liveLabel || t('sidebar.title');
    }
  }

  function setTab(tab) {
    if (!['live', 'logbook', 'builds'].includes(tab)) return;
    activeTab = tab;
    highlightLayer.clearLayers();
    updateTabs();
    if (tab === 'live') {
      stopPlayback();
      clearTracks();
      highlightLayer.clearLayers();
      buildsLayerVisible = false;
      buildsLayer.remove();
      return;
    }
    if (tab === 'logbook') {
      updateBuildsLayer();
      ensurePlayers().then((ok) => {
        if (!ok) return;
        if (logbookMode === 'events') {
          loadEvents(true);
        } else {
          ensureMovesDefaults();
          renderMovePlayers();
          loadMoveSessions();
        }
      });
      return;
    }
    if (tab === 'builds') {
      stopPlayback();
      clearTracks();
      highlightLayer.clearLayers();
      if (els.buildsLayerToggle && !els.buildsLayerToggle.dataset.touched) {
        els.buildsLayerToggle.checked = true;
      }
      ensurePlayers().then((ok) => {
        if (!ok) return;
        loadBuilds();
        if (els.buildsLayerToggle && els.buildsLayerToggle.checked) {
          buildsLayerVisible = true;
          updateBuildsLayer();
        }
      });
    }
  }

  function setLogbookMode(mode) {
    highlightLayer.clearLayers();
    logbookMode = mode === 'moves' ? 'moves' : 'events';
    els.modeEvents.classList.toggle('active', logbookMode === 'events');
    els.modeMoves.classList.toggle('active', logbookMode === 'moves');
    els.eventsView.hidden = logbookMode !== 'events';
    els.movesView.hidden = logbookMode !== 'moves';
    if (logbookMode === 'moves') {
      ensurePlayers().then((ok) => {
        if (!ok) return;
        ensureMovesDefaults();
        renderMovePlayers();
        loadMoveSessions();
      });
    } else if (!eventsInitialized) {
      ensurePlayers().then((ok) => {
        if (ok) loadEvents(true);
      });
    }
  }

  function collapseSheetOnMobile() {
    let wasOpen = false;
    if (window.matchMedia('(max-width: 820px)').matches) {
      wasOpen = sidebar.classList.contains('open');
      sidebar.classList.remove('open');
      if (sheetToggle) sheetToggle.setAttribute('aria-expanded', 'false');
      updateTimelinePosition();
      setTimeout(updateTimelinePosition, 230);
    }
    return wasOpen;
  }

  function focusMapPoint(x, z, minZoom = -2) {
    if (!num(x) || !num(z)) return;
    const zoom = Math.max(map.getZoom(), minZoom);
    const rect = map.getContainer().getBoundingClientRect();
    const vis = ctx.getVisibleRect ? ctx.getVisibleRect() : { left: 0, top: 0, right: rect.width, bottom: rect.height };
    const desired = L.point((vis.left + vis.right) / 2, (vis.top + vis.bottom) / 2);
    const size = map.getSize();
    const centerPx = L.point(size.x / 2, size.y / 2);
    const proj = map.project(L.latLng(z, x), zoom);
    const center = map.unproject(proj.add(centerPx.subtract(desired)), zoom);
    map.setView(center, zoom, { animate: true });
  }

  function showPointMarker(x, z, color = '#d08a3e') {
    highlightLayer.clearLayers();
    L.circleMarker([z, x], {
      radius: 11,
      color,
      weight: 3,
      fillColor: color,
      fillOpacity: 0.15,
      interactive: false,
    }).addTo(highlightLayer);
  }

  function jumpToPoint(x, z, minZoom = -2) {
    collapseSheetOnMobile();
    focusMapPoint(x, z, minZoom);
    showPointMarker(x, z);
  }

  function renderLogbookPlayers() {
    if (!els.playersList) return;
    const q = els.search ? els.search.value.trim().toLowerCase() : '';
    els.playersList.textContent = '';
    const list = historyPlayers.filter((p) => {
      if (!q) return true;
      const names = [p.name, ...(p.names || [])].join(' ').toLowerCase();
      return names.includes(q);
    });
    if (!list.length) {
      const li = document.createElement('li');
      li.className = 'muted empty-item';
      li.textContent = historyPlayers.length ? t('logbook.noPlayersFound') : t('logbook.noPlayersInHistory');
      els.playersList.appendChild(li);
      return;
    }
    for (const p of list) {
      const li = document.createElement('li');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'log-player-item';
      btn.classList.toggle('active', p.uid === selectedUid);

      const head = document.createElement('span');
      head.className = 'log-player-head';
      const dot = document.createElement('span');
      dot.className = `status-dot ${p.online ? 'online' : 'offline'}`;
      dot.setAttribute('aria-hidden', 'true');
      const name = document.createElement('span');
      name.className = 'log-player-name';
      name.textContent = p.name;
      head.append(dot, name);

      const meta = document.createElement('span');
      meta.className = 'log-player-meta';
      const lastSeen = document.createElement('span');
      lastSeen.textContent = p.online
        ? t('logbook.lastSeenNow')
        : t('logbook.lastSeen', { when: formatLocalWhen(p.lastSeen) });
      const stats = document.createElement('span');
      stats.textContent = t('logbook.playerStats', {
        playTime: formatDuration(p.playSeconds),
        visits: t('logbook.visits', { count: p.sessions }),
      });
      meta.append(lastSeen, stats);

      btn.append(head, meta);
      btn.addEventListener('click', () => {
        selectedUid = selectedUid === p.uid ? null : p.uid;
        eventsLastId = null;
        renderLogbookPlayers();
        renderSelectedPlayer();
        if (selectedUid) {
          loadSessions(selectedUid);
          loadEvents(true);
        } else {
          els.sessionsList.textContent = '';
          loadEvents(true);
        }
      });
      li.appendChild(btn);
      els.playersList.appendChild(li);
    }
  }

  function renderSelectedPlayer() {
    if (!els.selected) return;
    if (!selectedUid) {
      els.selected.hidden = true;
      return;
    }
    const p = findPlayer(selectedUid);
    els.selected.hidden = false;
    els.selectedName.textContent = p ? p.name : selectedUid;
  }

  async function loadSessions(uid) {
    const target = els.sessionsList;
    if (!target) return;
    target.textContent = '';
    const loading = document.createElement('p');
    loading.className = 'muted small';
    loading.textContent = t('logbook.loadingSessions');
    target.appendChild(loading);
    try {
      let list = sessionsCache.get(uid);
      if (!list) {
        const data = await apiGet(`/api/history/sessions?uid=${encodeURIComponent(uid)}`);
        if (!Array.isArray(data)) throw new Error(t('error.invalidSessionList'));
        list = data
          .filter((s) => s && num(s.start) && num(s.end))
          .map((s) => ({
            start: s.start,
            end: s.end,
            seconds: num(s.seconds) ? s.seconds : Math.max(0, s.end - s.start),
            open: s.open === true,
          }));
        sessionsCache.set(uid, list);
      }
      if (selectedUid !== uid) return;
      target.textContent = '';
      if (!list.length) {
        const p = document.createElement('p');
        p.className = 'muted small';
        p.textContent = t('logbook.noSessions');
        target.appendChild(p);
        return;
      }
      for (const s of list.slice(0, 100)) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'session-item';
        const main = document.createElement('span');
        main.className = 'session-time';
        main.textContent = `${formatLocalWhen(s.start)} – ${s.open ? t('logbook.open') : formatLocalWhen(s.end)}`;
        const sub = document.createElement('span');
        sub.className = 'session-meta';
        sub.textContent = `${formatDuration(s.seconds)}${s.open ? ` · ${t('logbook.running')}` : ''} · ${t('logbook.showPath')}`;
        btn.append(main, sub);
        btn.addEventListener('click', () => showSessionTrack(uid, s));
        target.appendChild(btn);
      }
    } catch (err) {
      if (selectedUid !== uid) return;
      target.textContent = '';
      handleError(err);
    }
  }

  function selectedKinds() {
    const wanted = new Set();
    if (!els.filters) return [];
    for (const cb of els.filters.querySelectorAll('input[type="checkbox"]')) {
      if (!cb.checked) continue;
      const kinds = CATEGORY_KINDS[cb.value];
      if (kinds) kinds.forEach((k) => wanted.add(k));
    }
    return [...wanted];
  }

  function eventKey(e) {
    return `${e.id}:${e.ts}:${e.kind}`;
  }

  async function loadEvents(reset) {
    const seq = ++eventsSeq;
    if (reset) {
      events = [];
      eventsLastId = null;
      eventsHasMore = false;
      renderEvents();
    }
    const kinds = selectedKinds();
    if (!kinds.length) {
      events = [];
      eventsHasMore = false;
      eventsEmptyState = { key: 'logbook.noKinds', params: {} };
      renderEvents();
      return;
    }
    const params = new URLSearchParams();
    params.set('limit', String(EVENT_PAGE));
    if (selectedUid) params.set('uid', selectedUid);
    params.set('kinds', kinds.join(','));
    if (!reset && eventsLastId !== null) params.set('before', String(eventsLastId));
    try {
      const data = await apiGet(`/api/history/events?${params.toString()}`);
      if (seq !== eventsSeq) return;
      if (!Array.isArray(data)) throw new Error(t('error.invalidEventList'));
      const list = data
        .filter((e) => e && typeof e === 'object' && num(e.ts) && typeof e.kind === 'string')
        .map((e) => ({
          id: Number.isInteger(e.id) ? e.id : 0,
          ts: e.ts,
          kind: e.kind,
          code: typeof e.code === 'string' ? e.code : '',
          params: e.params && typeof e.params === 'object' ? { ...e.params } : {},
          uid: typeof e.uid === 'string' ? e.uid : null,
          name: typeof e.name === 'string' ? e.name : '',
          x: num(e.x) ? e.x : null,
          z: num(e.z) ? e.z : null,
          text: typeof e.text === 'string' ? e.text : '',
          other_uid: typeof e.other_uid === 'string' ? e.other_uid : null,
          other_name: typeof e.other_name === 'string' ? e.other_name : null,
          count: Number.isInteger(e.count) ? e.count : 0,
        }));
      if (reset) events = list;
      else events = events.concat(list);
      eventsInitialized = true;
      eventsEmptyState = { key: 'logbook.noEvents', params: {} };
      if (list.length) eventsLastId = list[list.length - 1].id || eventsLastId;
      eventsHasMore = data.length >= EVENT_PAGE;
      clearNotices();
      renderEvents();
    } catch (err) {
      if (seq !== eventsSeq) return;
      handleError(err);
    }
  }

  function kindLabel(kind) {
    const key = KIND_LABEL_KEYS[kind];
    if (key && hasTranslation(key)) return t(key);
    return kind;
  }

  function eventSentence(e) {
    const code = typeof e.code === 'string' ? e.code : '';
    if (code) {
      const params = { ...(e.params || {}) };
      if (params.object !== undefined) params.object = objectLabel(params.object, String(params.object));
      if (params.part !== undefined) params.part = objectLabel(params.part, String(params.part));
      if (params.distance !== undefined && params.distance !== null && Number.isFinite(Number(params.distance))) {
        params.distance = formatNumber(Number(params.distance));
      }
      if (params.other === undefined) {
        params.other = e.other_name || (e.other_uid ? displayName(e.other_uid) : '') || t('event.someone');
      }
      if (params.count === undefined && Number.isInteger(e.count)) params.count = e.count;
      let key = `event.${code}`;
      if (code === 'killed_by_player' && (params.distance === undefined || params.distance === null || params.distance === '')) {
        key = 'event.killed_by_player_no_distance';
      } else if (code === 'built' && (params.part === undefined || params.part === null || params.part === '')) {
        key = 'event.built_no_part';
      } else if (code === 'dismantled' && (params.part === undefined || params.part === null || params.part === '')) {
        key = 'event.dismantled_no_part';
      }
      if (hasTranslation(key)) return t(key, params);
    }
    return e.text || code || '';
  }

  function renderEvents() {
    if (!els.eventsList) return;
    els.eventsList.textContent = '';
    if (els.eventsEmpty) {
      els.eventsEmpty.hidden = events.length > 0;
      els.eventsEmpty.textContent = events.length ? '' : t(eventsEmptyState.key, eventsEmptyState.params || {});
    }
    if (els.moreBtn) els.moreBtn.hidden = !eventsHasMore;
    for (const e of events) {
      const li = document.createElement('li');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'event-item';
      const hasPos = num(e.x) && num(e.z);
      btn.classList.toggle('has-pos', hasPos);
      btn.classList.toggle('no-pos', !hasPos);
      btn.classList.toggle('active', activeEventKey === eventKey(e));
      if (!hasPos) btn.setAttribute('aria-disabled', 'true');

      const top = document.createElement('span');
      top.className = 'event-top';
      const time = document.createElement('span');
      time.className = 'event-time';
      time.textContent = formatLocalWhen(e.ts);
      const kind = document.createElement('span');
      kind.className = 'event-kind';
      kind.textContent = kindLabel(e.kind);
      top.append(time, kind);

      const body = document.createElement('span');
      body.className = 'event-body';
      const name = document.createElement('span');
      name.className = 'event-name';
      name.textContent = e.name || displayName(e.uid);
      body.appendChild(name);
      const text = document.createElement('span');
      text.className = 'event-text';
      text.textContent = eventSentence(e) || e.kind;
      body.appendChild(text);
      if (!hasPos) {
        const noPos = document.createElement('span');
        noPos.className = 'event-nopos';
        noPos.textContent = t('logbook.noPosition');
        body.appendChild(noPos);
      }

      btn.append(top, body);
      if (hasPos) {
        btn.addEventListener('click', () => {
          activeEventKey = eventKey(e);
          renderEvents();
          jumpToPoint(e.x, e.z, -1);
        });
      }
      li.appendChild(btn);
      els.eventsList.appendChild(li);
    }
  }

  function toInputValue(ts) {
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  function fromInputValue(value) {
    if (!value) return null;
    const ms = new Date(value).getTime();
    if (!Number.isFinite(ms)) return null;
    return Math.floor(ms / 1000);
  }

  function localDayStart(offsetDays = 0) {
    const now = new Date();
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offsetDays);
    return Math.floor(d.getTime() / 1000);
  }

  function quickRange(kind) {
    const now = Math.floor(Date.now() / 1000);
    if (kind === 'hour') return [now - 3600, now];
    if (kind === 'today') return [localDayStart(0), now];
    if (kind === 'yesterday') return [localDayStart(-1), localDayStart(0)];
    if (kind === 'day24') return [now - 86400, now];
    return [now - 86400, now];
  }

  function setRange(start, end) {
    rangeStart = start;
    rangeEnd = end;
    if (els.movesFrom) els.movesFrom.value = toInputValue(start);
    if (els.movesTo) els.movesTo.value = toInputValue(end);
  }

  function ensureMovesDefaults() {
    if (rangeStart === null || rangeEnd === null) {
      const [a, b] = quickRange('day24');
      setRange(a, b);
    }
    syncMovePlayers();
  }

  function syncMovePlayers() {
    if (!els.movesPlayers) return;
    const boxes = els.movesPlayers.querySelectorAll('input[type="checkbox"]');
    for (const box of boxes) {
      box.checked = selectedMoveUids.has(box.value);
    }
  }

  function renderMovePlayers() {
    if (!els.movesPlayers) return;
    els.movesPlayers.textContent = '';
    if (!historyPlayers.length) {
      const p = document.createElement('p');
      p.className = 'muted small';
      p.textContent = t('logbook.noPlayersInHistory');
      els.movesPlayers.appendChild(p);
      return;
    }
    const sorted = [...historyPlayers].sort((a, b) => a.name.localeCompare(b.name, getLocale()));
    for (const p of sorted) {
      const label = document.createElement('label');
      label.className = 'move-player';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.value = p.uid;
      box.checked = selectedMoveUids.has(p.uid);
      const swatch = document.createElement('span');
      swatch.className = 'color-swatch';
      swatch.style.background = colorForUid(p.uid);
      const name = document.createElement('span');
      name.className = 'move-player-name';
      name.textContent = p.name;
      label.append(box, swatch, name);
      box.addEventListener('change', () => {
        if (box.checked) selectedMoveUids.add(p.uid);
        else selectedMoveUids.delete(p.uid);
        loadMoveSessions();
        if (selectedMoveUids.size) loadTracks({ fitMap: box.checked });
        else {
          clearTracks();
          setMovesInfoKey('logbook.movesSelectPlayers');
        }
      });
      els.movesPlayers.appendChild(label);
    }
  }

  function renderMovesInfo() {
    if (!els.movesInfo) return;
    if (!movesInfoState) {
      els.movesInfo.textContent = '';
      return;
    }
    if (movesInfoState.type === 'moves') {
      els.movesInfo.textContent = t('logbook.movesInfo', {
        players: t('logbook.playerCount', { count: movesInfoState.count }),
        from: formatLocalWhen(movesInfoState.start),
        to: formatLocalWhen(movesInfoState.end),
      });
    } else if (movesInfoState.type === 'key') {
      els.movesInfo.textContent = t(movesInfoState.key, movesInfoState.params || {});
    } else {
      els.movesInfo.textContent = movesInfoState.text || '';
    }
  }

  function setMovesInfoKey(key, params = {}) {
    movesInfoState = { type: 'key', key, params };
    renderMovesInfo();
  }

  function setMovesInfoRange(count, start, end) {
    movesInfoState = { type: 'moves', count, start, end };
    renderMovesInfo();
  }

  function setMovesInfoText(text) {
    movesInfoState = { type: 'text', text };
    renderMovesInfo();
  }

  function cancelScheduledFit() {
    if (fitTimer !== null) {
      clearTimeout(fitTimer);
      fitTimer = null;
    }
    if (fitRaf !== null) {
      cancelAnimationFrame(fitRaf);
      fitRaf = null;
    }
  }

  function clearTracks() {
    stopPlayback();
    cancelScheduledFit();
    trackSeq += 1;
    trackData = [];
    timelineStart = null;
    timelineEnd = null;
    currentTime = null;
    playing = false;
    trackBaseLayer.clearLayers();
    trackProgressLayer.clearLayers();
    trackMarkerLayer.clearLayers();
    if (els.timeline) els.timeline.hidden = true;
    if (appView) appView.classList.remove('timeline-active');
  }

  function tracksWithData() {
    return trackData.filter((t) => Array.isArray(t.points) && t.points.some((p) => p !== null));
  }

  function fitTracksToMap() {
    const usable = tracksWithData();
    if (!usable.length || playing) return;
    const bounds = L.latLngBounds([]);
    for (const track of usable) {
      for (const seg of splitSegments(track.points)) {
        for (const p of seg) bounds.extend([p[2], p[1]]);
      }
    }
    if (!bounds.isValid()) return;
    const rect = map.getContainer().getBoundingClientRect();
    const vis = ctx.getVisibleRect
      ? ctx.getVisibleRect()
      : { left: 0, top: 0, right: rect.width, bottom: rect.height };
    const timelineHeight =
      els.timeline && !els.timeline.hidden ? els.timeline.getBoundingClientRect().height + 8 : 0;
    const padLeft = Math.max(14, vis.left + 14);
    const padTop = Math.max(14, vis.top + 14);
    const padRight = Math.max(14, rect.width - vis.right + 14);
    const padBottom = Math.max(14, rect.height - vis.bottom + timelineHeight + 14);
    map.fitBounds(bounds, {
      paddingTopLeft: [padLeft, padTop],
      paddingBottomRight: [padRight, padBottom],
      maxZoom: -1,
      animate: true,
    });
  }

  function scheduleTrackFit() {
    cancelScheduledFit();
    const run = () => {
      fitTimer = null;
      fitRaf = null;
      if (!playing && tracksWithData().length) fitTracksToMap();
    };
    if (window.matchMedia('(max-width: 820px)').matches) fitTimer = setTimeout(run, 240);
    else fitRaf = requestAnimationFrame(run);
  }

  async function loadTracks({ fitMap = true } = {}) {
    cancelScheduledFit();
    const uids = [...selectedMoveUids];
    if (!uids.length) {
      clearTracks();
      setMovesInfoKey('logbook.movesSelectPlayers');
      return;
    }
    if (!num(rangeStart) || !num(rangeEnd) || rangeEnd <= rangeStart) {
      setMovesInfoKey('logbook.invalidRange');
      return;
    }
    if (rangeEnd - rangeStart > TRACK_MAX_RANGE) {
      setMovesInfoKey('logbook.rangeTooLong');
      return;
    }
    const seq = ++trackSeq;
    const params = new URLSearchParams();
    params.set('from', String(Math.floor(rangeStart)));
    params.set('to', String(Math.floor(rangeEnd)));
    for (const uid of uids) params.append('uid', uid);
    try {
      const data = await apiGet(`/api/history/tracks?${params.toString()}`);
      if (seq !== trackSeq) return;
      const rawTracks = data && Array.isArray(data.tracks) ? data.tracks : [];
      trackData = rawTracks
        .filter((t) => t && typeof t.uid === 'string')
        .map((t) => ({
          uid: t.uid,
          name: typeof t.name === 'string' && t.name ? t.name : displayName(t.uid),
          points: Array.isArray(t.points) ? t.points : [],
        }));
      clearNotices();
      stopPlayback();
      trackBaseLayer.clearLayers();
      trackProgressLayer.clearLayers();
      trackMarkerLayer.clearLayers();
      const usable = tracksWithData();
      const bounds = trackTimeBounds(usable);
      if (!usable.length || !bounds) {
        timelineStart = null;
        timelineEnd = null;
        currentTime = null;
        if (els.timeline) els.timeline.hidden = true;
        if (appView) appView.classList.remove('timeline-active');
        setMovesInfoKey('logbook.noMovements');
        return;
      }
      timelineStart = bounds.start;
      timelineEnd = bounds.end;
      const duration = timelineEnd - timelineStart;
      if (!speedUserChosen) {
        speed = defaultPlaybackSpeed(duration);
        if (els.timelineSpeed) els.timelineSpeed.value = String(speed);
      }
      setMovesInfoRange(usable.length, timelineStart, timelineEnd);
      renderTrackBase();
      currentTime = timelineEnd;
      if (els.timelineSlider) {
        els.timelineSlider.min = String(Math.floor(timelineStart));
        els.timelineSlider.max = String(Math.floor(timelineEnd));
        els.timelineSlider.step = '1';
        els.timelineSlider.value = String(Math.floor(currentTime));
      }
      if (els.timeline) els.timeline.hidden = false;
      if (appView) appView.classList.add('timeline-active');
      updateTimelinePosition();
      updateTimelineUi(true);
      if (fitMap) scheduleTrackFit();
    } catch (err) {
      if (seq !== trackSeq) return;
      handleError(err);
    }
  }

  async function loadMoveSessions() {
    if (!els.movesSessions) return;
    const uids = [...selectedMoveUids];
    const seq = ++moveSessionsSeq;
    els.movesSessions.textContent = '';
    if (!uids.length) return;
    try {
      const lists = await Promise.all(
        uids.map(async (uid) => {
          const data = await apiGet(`/api/history/sessions?uid=${encodeURIComponent(uid)}`);
          return Array.isArray(data) ? data.map((s) => ({ ...s, uid })) : [];
        }),
      );
      if (seq !== moveSessionsSeq) return;
      const all = [];
      for (const s of lists.flat()) {
        if (!s || !num(s.start) || !num(s.end)) continue;
        const start = s.start;
        const end = num(s.end) ? s.end : Math.floor(Date.now() / 1000);
        if (num(rangeStart) && num(rangeEnd) && (end < rangeStart || start > rangeEnd)) continue;
        all.push({
          uid: s.uid,
          start,
          end,
          seconds: num(s.seconds) ? s.seconds : Math.max(0, end - start),
          open: s.open === true,
        });
      }
      all.sort((a, b) => b.start - a.start);
      if (!all.length) {
        const p = document.createElement('p');
        p.className = 'muted small';
        p.textContent = t('logbook.noSessionsInRange');
        els.movesSessions.appendChild(p);
        return;
      }
      const head = document.createElement('p');
      head.className = 'muted small';
      head.textContent = t('logbook.chooseSession');
      els.movesSessions.appendChild(head);
      for (const s of all.slice(0, 40)) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'session-item';
        const main = document.createElement('span');
        main.className = 'session-time';
        main.textContent = `${displayName(s.uid)} · ${formatLocalWhen(s.start)} – ${s.open ? t('logbook.open') : formatLocalWhen(s.end)}`;
        const sub = document.createElement('span');
        sub.className = 'session-meta';
        sub.textContent = `${formatDuration(s.seconds)}${s.open ? ` · ${t('logbook.running')}` : ''}`;
        btn.append(main, sub);
        btn.addEventListener('click', () => showSessionTrack(s.uid, s));
        els.movesSessions.appendChild(btn);
      }
    } catch (err) {
      if (seq !== moveSessionsSeq) return;
      handleError(err);
    }
  }

  function showSessionTrack(uid, session) {
    const now = Math.floor(Date.now() / 1000);
    let start = session.start;
    let end = session.open ? now : session.end;
    if (!num(end) || end <= start) end = Math.max(now, start + 60);
    const player = findPlayer(uid);
    collapseSheetOnMobile();
    selectedMoveUids = new Set([uid]);
    setTab('logbook');
    setLogbookMode('moves');
    if (els.movesFrom) els.movesFrom.value = toInputValue(start);
    if (els.movesTo) els.movesTo.value = toInputValue(end);
    rangeStart = start;
    rangeEnd = end;
    syncMovePlayers();
    const p = findPlayer(uid);
    if (p && els.movesInfo) {
      setMovesInfoKey('logbook.sessionOf', { name: p.name });
    }
    loadTracks({ fitMap: true });
    loadMoveSessions();
  }

  function renderTrackBase() {
    trackBaseLayer.clearLayers();
    trackProgressLayer.clearLayers();
    trackMarkerLayer.clearLayers();
    for (const track of tracksWithData()) {
      const color = colorForUid(track.uid);
      const segments = splitSegments(track.points);
      for (const seg of segments) {
        if (seg.length >= 2) {
          const latlngs = seg.map((p) => [p[2], p[1]]);
          L.polyline(latlngs, {
            color,
            weight: 2.5,
            opacity: 0.4,
            interactive: false,
            renderer: trackRenderer,
          }).addTo(trackBaseLayer);
        }
        const first = seg[0];
        const last = seg[seg.length - 1];
        L.circleMarker([first[2], first[1]], {
          radius: 4.5,
          color,
          weight: 2,
          fillColor: '#141a17',
          fillOpacity: 1,
          interactive: false,
        }).addTo(trackBaseLayer);
        L.circleMarker([last[2], last[1]], {
          radius: 4.5,
          color,
          weight: 2,
          fillColor: color,
          fillOpacity: 1,
          interactive: false,
        }).addTo(trackBaseLayer);
      }
    }
  }

  function renderTrackProgress() {
    trackProgressLayer.clearLayers();
    trackMarkerLayer.clearLayers();
    if (!num(currentTime)) return;
    for (const track of tracksWithData()) {
      const color = colorForUid(track.uid);
      const split = splitTrackAt(track.points, currentTime);
      for (const seg of split.past) {
        if (seg.length < 2) continue;
        L.polyline(
          seg.map((p) => [p[2], p[1]]),
          {
            color,
            weight: 4,
            opacity: 0.95,
            interactive: false,
            renderer: trackRenderer,
          },
        ).addTo(trackProgressLayer);
      }
      if (split.position) {
        const content = document.createElement('span');
        content.className = 'hist-pin-content';
        const dot = document.createElement('span');
        dot.className = 'hist-pin-dot';
        dot.style.background = color;
        dot.style.borderColor = '#101511';
        const nameEl = document.createElement('span');
        nameEl.className = 'hist-pin-name';
        nameEl.textContent = track.name || displayName(track.uid);
        content.append(dot, nameEl);
        const marker = L.marker([split.position.z, split.position.x], {
          icon: L.divIcon({
            className: 'hist-pin',
            html: content,
            iconSize: [0, 0],
            iconAnchor: [0, 0],
          }),
          interactive: false,
          keyboard: false,
        });
        marker.addTo(trackMarkerLayer);
      }
    }
  }

  function updateTimelineUi(renderMap = true) {
    if (!num(currentTime)) return;
    if (els.timelineTime) els.timelineTime.textContent = formatLocalWhen(currentTime, Date.now(), true);
    if (els.timelineSlider) els.timelineSlider.value = String(Math.floor(currentTime));
    if (els.timelinePlay) els.timelinePlay.textContent = playing ? t('logbook.pause') : t('logbook.play');
    if (renderMap) renderTrackProgress();
  }

  function updateTimelinePosition() {
    if (!els.timeline || els.timeline.hidden) return;
    const rect = map.getContainer().getBoundingClientRect();
    const vis = ctx.getVisibleRect
      ? ctx.getVisibleRect()
      : { left: 0, top: 0, right: rect.width, bottom: rect.height };
    const gap = window.matchMedia('(max-width: 820px)').matches ? 4 : 8;
    const left = Math.max(8, vis.left + 8);
    const width = Math.max(220, vis.right - vis.left - 16);
    const bottom = Math.max(4, rect.height - vis.bottom + gap);
    els.timeline.style.left = `${Math.round(left)}px`;
    els.timeline.style.width = `${Math.round(width)}px`;
    els.timeline.style.bottom = `${Math.round(bottom)}px`;
  }

  function stopPlayback() {
    playing = false;
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    if (els.timelinePlay) els.timelinePlay.textContent = t('logbook.play');
  }

  function finishPlayback() {
    currentTime = timelineEnd;
    playing = false;
    if (els.timelineSlider) els.timelineSlider.value = String(Math.floor(currentTime));
    if (els.timelineTime) els.timelineTime.textContent = formatLocalWhen(currentTime, Date.now(), true);
    if (els.timelinePlay) els.timelinePlay.textContent = t('logbook.play');
    renderTrackProgress();
    rafId = null;
  }

  function playbackTick(now) {
    if (!playing) return;
    if (!num(timelineStart) || !num(timelineEnd) || timelineEnd <= timelineStart) {
      finishPlayback();
      return;
    }
    const dt = Math.min(1, Math.max(0, (now - lastFrame) / 1000));
    lastFrame = now;
    currentTime += dt * speed;
    if (currentTime >= timelineEnd) {
      finishPlayback();
      return;
    }
    const jump = nextPlaybackTime(tracksWithData(), currentTime, GAP_SKIP);
    if (jump !== null && jump > currentTime) {
      currentTime = jump;
      if (currentTime >= timelineEnd) {
        finishPlayback();
        return;
      }
    }
    if (els.timelineSlider) els.timelineSlider.value = String(Math.floor(currentTime));
    if (els.timelineTime) els.timelineTime.textContent = formatLocalWhen(currentTime, Date.now(), true);
    if (now - lastRenderFrame >= 80) {
      lastRenderFrame = now;
      renderTrackProgress();
    }
    rafId = requestAnimationFrame(playbackTick);
  }

  function togglePlay() {
    if (!tracksWithData().length || !num(timelineStart) || !num(timelineEnd)) return;
    if (playing) {
      stopPlayback();
      updateTimelineUi(false);
      return;
    }
    const sheetWasOpen = collapseSheetOnMobile();
    if (!num(currentTime) || currentTime >= timelineEnd) currentTime = timelineStart;
    if (sheetWasOpen) fitTracksToMap();
    playing = true;
    lastFrame = performance.now();
    lastRenderFrame = 0;
    if (els.timelinePlay) els.timelinePlay.textContent = t('logbook.pause');
    updateTimelineUi(true);
    rafId = requestAnimationFrame(playbackTick);
  }

  function populateBuildOwnerFilter() {
    if (!els.buildsOwner) return;
    const prev = els.buildsOwner.value || '__all__';
    els.buildsOwner.textContent = '';
    const all = document.createElement('option');
    all.value = '__all__';
    all.textContent = t('builds.allOwners');
    els.buildsOwner.appendChild(all);
    const sorted = [...historyPlayers].sort((a, b) => a.name.localeCompare(b.name, getLocale()));
    for (const p of sorted) {
      const opt = document.createElement('option');
      opt.value = p.uid;
      opt.textContent = p.name;
      els.buildsOwner.appendChild(opt);
    }
    const unknown = document.createElement('option');
    unknown.value = '__unknown__';
    unknown.textContent = t('builds.unknownOwner');
    els.buildsOwner.appendChild(unknown);
    els.buildsOwner.value = [...els.buildsOwner.options].some((o) => o.value === prev) ? prev : '__all__';
  }

  function populateBuildTypeFilter() {
    if (!els.buildsType) return;
    const prev = els.buildsType.value || '__all__';
    const showLoot = els.buildsLootToggle ? els.buildsLootToggle.checked : false;
    const types = new Map();
    for (const s of buildsData || []) {
      if (s.loot === true && !showLoot) continue;
      const key = structureTypeKey(s);
      if (!key) continue;
      if (!types.has(key)) types.set(key, objectLabel(s.type, s.label || key));
    }
    els.buildsType.textContent = '';
    const all = document.createElement('option');
    all.value = '__all__';
    all.textContent = t('builds.allTypes');
    els.buildsType.appendChild(all);
    for (const [key, label] of [...types.entries()].sort((a, b) => a[1].localeCompare(b[1], getLocale()))) {
      const opt = document.createElement('option');
      opt.value = key;
      opt.textContent = label;
      els.buildsType.appendChild(opt);
    }
    els.buildsType.value = [...els.buildsType.options].some((o) => o.value === prev) ? prev : '__all__';
  }

  async function loadBuilds(force = false) {
    if (buildsLoaded && !force) {
      renderBuildsInfo();
      populateBuildTypeFilter();
      renderBuildsList();
      if (buildsLayerVisible) renderBuildsMap();
      return;
    }
    try {
      const data = await apiGet('/api/history/builds');
      if (!data || typeof data !== 'object' || !Array.isArray(data.structures)) {
        throw new Error(t('error.invalidBuildList'));
      }
      buildsScannedAt = num(data.scannedAt) ? data.scannedAt : null;
      buildsData = data.structures
        .filter((s) => s && num(s.x) && num(s.z))
        .map((s) => ({
          type: typeof s.type === 'string' ? s.type : '',
          label: typeof s.label === 'string' ? s.label : '',
          x: s.x,
          z: s.z,
          owner_uid: typeof s.owner_uid === 'string' && s.owner_uid ? s.owner_uid : null,
          owner_name: typeof s.owner_name === 'string' && s.owner_name ? s.owner_name : null,
          builtAt: num(s.builtAt) ? s.builtAt : null,
          status: ['present', 'gone', 'unknown'].includes(s.status) ? s.status : 'unknown',
          loot: s.loot === true,
        }));
      buildsLoaded = true;
      clearNotices();
      renderBuildsInfo();
      populateBuildOwnerFilter();
      populateBuildTypeFilter();
      renderBuildsList();
      if (buildsLayerVisible) renderBuildsMap();
    } catch (err) {
      handleError(err);
    }
  }

  function renderBuildsInfo() {
    if (!els.buildsInfo) return;
    if (buildsScannedAt === null) {
      els.buildsInfo.textContent = t('builds.notScanned');
    } else {
      els.buildsInfo.textContent = t('builds.lastScanned', { when: formatLocalWhen(buildsScannedAt) });
    }
  }

  function ownerText(s) {
    if (s.owner_name) return s.owner_name;
    if (s.owner_uid) return displayName(s.owner_uid);
    return t('builds.unknownOwnerText');
  }

  function structureLabel(s) {
    if (!s) return t('builds.defaultName');
    return objectLabel(s.type, s.label || t('builds.defaultName')) || t('builds.defaultName');
  }

  function buildTitle(s) {
    return `${structureLabel(s)} · ${ownerText(s)}${s.status === 'gone' ? ` · ${t('builds.gone')}` : ''}`;
  }

  function getFilteredBuilds() {
    if (!Array.isArray(buildsData)) return [];
    return filterBuilds(buildsData, {
      owner: els.buildsOwner ? els.buildsOwner.value : '__all__',
      type: els.buildsType ? els.buildsType.value : '__all__',
      showGone: els.buildsGoneToggle ? els.buildsGoneToggle.checked : false,
      showLoot: els.buildsLootToggle ? els.buildsLootToggle.checked : false,
    });
  }

  function renderBuildsList() {
    if (!els.buildsList) return;
    const list = getFilteredBuilds();
    els.buildsList.textContent = '';
    if (els.buildsEmpty) els.buildsEmpty.hidden = list.length > 0;
    if (!list.length) {
      if (els.buildsEmpty) {
        if (!buildsLoaded) els.buildsEmpty.textContent = '';
        else if (!Array.isArray(buildsData) || buildsData.length === 0) {
          els.buildsEmpty.textContent = t('builds.empty');
        } else {
          els.buildsEmpty.textContent = t('builds.emptyFilter');
        }
      }
      return;
    }
    const sorted = [...list].sort((a, b) => (b.builtAt || 0) - (a.builtAt || 0));
    const MAX_BUILD_ROWS = 300;
    const shown = sorted.slice(0, MAX_BUILD_ROWS);
    for (const s of shown) {
      const li = document.createElement('li');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'build-item';
      if (s.status === 'gone') btn.classList.add('gone');
      if (s.loot) btn.classList.add('loot');
      const shape = document.createElement('span');
      shape.className = `bld-shape shape-${shapeForStructure(s)} build-item-shape`;
      shape.style.color = s.loot ? UNKNOWN_COLOR : s.owner_uid ? colorForUid(s.owner_uid) : UNKNOWN_COLOR;
      const body = document.createElement('span');
      body.className = 'build-item-body';
      const title = document.createElement('span');
      title.className = 'build-item-title';
      title.textContent = buildTitle(s);
      const meta = document.createElement('span');
      meta.className = 'build-item-meta';
      const built = s.builtAt !== null
        ? t('builds.builtAt', { when: formatLocalWhen(s.builtAt) })
        : t('builds.builtUnknown');
      meta.textContent = t('builds.itemMeta', {
        built,
        x: formatNumber(Math.round(s.x)),
        z: formatNumber(Math.round(s.z)),
      });
      body.append(title, meta);
      btn.append(shape, body);
      btn.addEventListener('click', () => {
        const color = s.owner_uid ? colorForUid(s.owner_uid) : UNKNOWN_COLOR;
        collapseSheetOnMobile();
        focusMapPoint(s.x, s.z, -1);
        showPointMarker(s.x, s.z, color);
      });
      li.appendChild(btn);
      els.buildsList.appendChild(li);
    }
    if (sorted.length > MAX_BUILD_ROWS) {
      const li = document.createElement('li');
      li.className = 'build-more';
      li.textContent = t('builds.more', { count: formatNumber(sorted.length - MAX_BUILD_ROWS) });
      els.buildsList.appendChild(li);
    }
  }

  function buildIcon(s) {
    const shape = shapeForStructure(s);
    const gone = s.status === 'gone' ? ' gone' : '';
    const loot = s.loot ? ' loot' : '';
    const shapeEl = document.createElement('span');
    shapeEl.className = 'bld-shape';
    return L.divIcon({
      className: `bld-icon shape-${shape}${gone}${loot}`,
      html: shapeEl,
      iconSize: [20, 20],
      iconAnchor: [10, 10],
    });
  }

  function addBuildMarker(s) {
    const color = s.loot ? UNKNOWN_COLOR : s.owner_uid ? colorForUid(s.owner_uid) : UNKNOWN_COLOR;
    const marker = L.marker([s.z, s.x], {
      icon: buildIcon(s),
      keyboard: false,
    });
    marker.addTo(buildsLayer);
    const el = marker.getElement();
    if (el) {
      el.style.setProperty('--bld-color', color);
      el.title = buildTitle(s);
    }
    marker.on('click', () => {
      collapseSheetOnMobile();
      focusMapPoint(s.x, s.z, -1);
      showPointMarker(s.x, s.z, color);
    });
  }

  function addClusterMarker(group) {
    let sx = 0;
    let sz = 0;
    for (const s of group) {
      sx += s.x;
      sz += s.z;
    }
    const x = sx / group.length;
    const z = sz / group.length;
    const count = document.createElement('span');
    count.className = 'cluster-count';
    count.textContent = formatNumber(group.length);
    const marker = L.marker([z, x], {
      icon: L.divIcon({
        className: 'build-cluster',
        html: count,
        iconSize: [32, 32],
        iconAnchor: [16, 16],
      }),
      keyboard: false,
    });
    marker.addTo(buildsLayer);
    const el = marker.getElement();
    if (el) el.title = t('builds.clusterTitle', { count: group.length });
    marker.on('click', () => {
      collapseSheetOnMobile();
      const bounds = L.latLngBounds(group.map((s) => [s.z, s.x]));
      if (bounds.isValid()) {
        const rect = map.getContainer().getBoundingClientRect();
        const vis = ctx.getVisibleRect
          ? ctx.getVisibleRect()
          : { left: 0, top: 0, right: rect.width, bottom: rect.height };
        const padLeft = Math.max(14, vis.left + 14);
        const padTop = Math.max(14, vis.top + 14);
        const padRight = Math.max(14, rect.width - vis.right + 14);
        const padBottom = Math.max(14, rect.height - vis.bottom + 14);
        map.fitBounds(bounds, {
          paddingTopLeft: [padLeft, padTop],
          paddingBottomRight: [padRight, padBottom],
          maxZoom: -1,
        });
      } else {
        focusMapPoint(x, z, -1);
      }
    });
  }

  function renderBuildsMap() {
    buildsLayer.clearLayers();
    if (!buildsLayerVisible || activeTab !== 'builds') return;
    const list = getFilteredBuilds();
    if (!list.length) return;
    const groups = clusterPoints(
      list,
      (s) => map.project(L.latLng(s.z, s.x), map.getZoom()),
      CLUSTER_ZOOM_MAX,
      map.getZoom(),
      CLUSTER_CELL,
    );
    for (const g of groups) {
      if (g.items.length === 1) addBuildMarker(g.items[0]);
      else addClusterMarker(g.items);
    }
  }

  function updateBuildsLayer() {
    if (buildsLayerVisible && activeTab === 'builds') {
      if (!map.hasLayer(buildsLayer)) buildsLayer.addTo(map);
      renderBuildsMap();
    } else {
      buildsLayer.remove();
      buildsLayer.clearLayers();
    }
  }

  function closeHistory() {
    stopPlayback();
    clearTracks();
    highlightLayer.clearLayers();
    buildsLayerVisible = false;
    buildsLayer.remove();
    setTab('live');
  }

  // Event controls
  if (els.tabLive) els.tabLive.addEventListener('click', () => closeHistory());
  if (els.tabLogbook) els.tabLogbook.addEventListener('click', () => setTab('logbook'));
  if (els.tabBuilds) els.tabBuilds.addEventListener('click', () => setTab('builds'));
  if (els.logbookClose) els.logbookClose.addEventListener('click', closeHistory);
  if (els.buildsClose) els.buildsClose.addEventListener('click', closeHistory);
  if (els.modeEvents) els.modeEvents.addEventListener('click', () => setLogbookMode('events'));
  if (els.modeMoves) els.modeMoves.addEventListener('click', () => setLogbookMode('moves'));

  if (els.search) {
    els.search.addEventListener('input', renderLogbookPlayers);
  }
  if (els.selectedClear) {
    els.selectedClear.addEventListener('click', () => {
      selectedUid = null;
      eventsLastId = null;
      renderLogbookPlayers();
      renderSelectedPlayer();
      els.sessionsList.textContent = '';
      loadEvents(true);
    });
  }
  if (els.filters) {
    els.filters.addEventListener('change', (e) => {
      if (e.target && e.target.matches('input[type="checkbox"]')) {
        eventsLastId = null;
        loadEvents(true);
      }
    });
  }
  if (els.moreBtn) {
    els.moreBtn.addEventListener('click', () => loadEvents(false));
  }

  // Movement controls
  for (const btn of els.quickButtons) {
    btn.addEventListener('click', () => {
      const kind = btn.getAttribute('data-quick-range');
      const [a, b] = quickRange(kind);
      setRange(a, b);
      for (const other of els.quickButtons) other.classList.toggle('active', other === btn);
      if (selectedMoveUids.size) {
        loadTracks();
        loadMoveSessions();
      }
    });
  }
  if (els.movesApply) {
    els.movesApply.addEventListener('click', () => {
      const start = fromInputValue(els.movesFrom ? els.movesFrom.value : '');
      const end = fromInputValue(els.movesTo ? els.movesTo.value : '');
      if (!num(start) || !num(end) || end <= start) {
        setMovesInfoKey('logbook.invalidRangeInput');
        return;
      }
      if (end - start > TRACK_MAX_RANGE) {
        setMovesInfoKey('logbook.rangeTooLong');
        return;
      }
      rangeStart = start;
      rangeEnd = end;
      for (const other of els.quickButtons) other.classList.remove('active');
      if (selectedMoveUids.size) {
        loadTracks();
        loadMoveSessions();
      } else {
        setMovesInfoKey('logbook.movesSelectPlayers');
      }
    });
  }
  if (els.timelineSlider) {
    els.timelineSlider.addEventListener('input', () => {
      if (playing) stopPlayback();
      const v = Number(els.timelineSlider.value);
      if (Number.isFinite(v)) {
        currentTime = v;
        updateTimelineUi(true);
      }
    });
  }
  if (els.timelinePlay) els.timelinePlay.addEventListener('click', togglePlay);
  if (els.timelineSpeed) {
    els.timelineSpeed.addEventListener('change', () => {
      const v = Number(els.timelineSpeed.value);
      if (PLAYBACK_SPEEDS.includes(v)) {
        speed = v;
        speedUserChosen = true;
      }
    });
  }
  if (els.timelineClose) els.timelineClose.addEventListener('click', closeHistory);

  // Building controls
  if (els.buildsLayerToggle) {
    els.buildsLayerToggle.addEventListener('change', () => {
      els.buildsLayerToggle.dataset.touched = '1';
      buildsLayerVisible = els.buildsLayerToggle.checked;
      updateBuildsLayer();
    });
  }
  if (els.buildsGoneToggle) {
    els.buildsGoneToggle.addEventListener('change', () => {
      renderBuildsList();
      renderBuildsMap();
    });
  }
  if (els.buildsLootToggle) {
    els.buildsLootToggle.addEventListener('change', () => {
      populateBuildTypeFilter();
      renderBuildsList();
      renderBuildsMap();
    });
  }
  if (els.buildsOwner) {
    els.buildsOwner.addEventListener('change', () => {
      renderBuildsList();
      renderBuildsMap();
    });
  }
  if (els.buildsType) {
    els.buildsType.addEventListener('change', () => {
      renderBuildsList();
      renderBuildsMap();
    });
  }

  map.on('zoomend', () => {
    updateTimelinePosition();
    if (activeTab === 'builds' && buildsLayerVisible) renderBuildsMap();
  });

  window.addEventListener('resize', updateTimelinePosition);
  if (sheetToggle) sheetToggle.addEventListener('click', () => setTimeout(updateTimelinePosition, 230));
  if (sidebar && typeof MutationObserver !== 'undefined') {
    const mo = new MutationObserver(() => updateTimelinePosition());
    mo.observe(sidebar, { attributes: true, attributeFilter: ['class'] });
  }
  const logoutBtn = $('logout-btn');
  if (logoutBtn) {
    logoutBtn.addEventListener('click', () => {
      stopPlayback();
      clearTracks();
    });
  }

  function refreshLanguage() {
    updateTabs();
    renderLogbookPlayers();
    renderSelectedPlayer();
    if (selectedUid) loadSessions(selectedUid);
    renderEvents();
    renderMovePlayers();
    renderMovesInfo();
    if (selectedMoveUids.size) loadMoveSessions();
    populateBuildOwnerFilter();
    populateBuildTypeFilter();
    renderBuildsInfo();
    renderBuildsList();
    if (activeTab === 'builds' && buildsLayerVisible) renderBuildsMap();
    rerenderNotices();
    if (num(currentTime)) {
      updateTimelineUi(true);
    } else if (els.timelinePlay) {
      els.timelinePlay.textContent = playing ? t('logbook.pause') : t('logbook.play');
    }
    updateTimelinePosition();
  }

  function resetForWorld() {
    stopPlayback();
    clearTracks();
    highlightLayer.clearLayers();
    buildsLayerVisible = false;
    buildsLayer.remove();
    buildsLayer.clearLayers();
    selectedUid = null;
    selectedMoveUids = new Set();
    events = [];
    eventsLastId = null;
    eventsHasMore = false;
    eventsInitialized = false;
    activeEventKey = null;
    sessionsCache.clear();
    historyPlayers = [];
    playersLoaded = false;
    buildsData = null;
    buildsScannedAt = null;
    buildsLoaded = false;
    movesInfoState = null;
    eventsEmptyState = { key: 'logbook.noEvents', params: {} };
    clearNotices();
    setTab('live');
    renderLogbookPlayers();
    renderSelectedPlayer();
    renderEvents();
    renderMovePlayers();
    renderMovesInfo();
    populateBuildOwnerFilter();
    populateBuildTypeFilter();
    renderBuildsInfo();
    renderBuildsList();
  }

  onLanguageChange(() => {
    refreshLanguage();
  });

  renderMovePlayers();

  return {
    refreshLanguage,
    resetForWorld,
  };
}
