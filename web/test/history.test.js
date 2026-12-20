import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { buildServer } from '../server.js';
import { hashPassword } from '../lib/auth.js';
import { startMockBridge } from '../mock-bridge.mjs';
import { setDictionaries, setLanguage } from '../public/i18n.js';
import {
  splitSegments,
  sampleAtTime,
  splitTrackAt,
  tracksAtTime,
  trackTimeBounds,
  defaultPlaybackSpeed,
  nextPlaybackTime,
  formatLocalWhen,
  formatDuration,
  shapeForStructure,
  clusterPoints,
  filterBuilds,
} from '../public/history.js';

const enDict = JSON.parse(fs.readFileSync(new URL('../public/i18n/en.json', import.meta.url), 'utf8'));
const deDict = JSON.parse(fs.readFileSync(new URL('../public/i18n/de.json', import.meta.url), 'utf8'));
setDictionaries({ en: enDict, de: deDict });
setLanguage('en', { storage: null });

async function makeApp(t, extraEnv = {}, overrides = {}) {
  const hash = await hashPassword('secret123');
  const app = await buildServer(
    {
      ADMIN_PASSWORD_HASH: hash,
      SESSION_SECRET: 'test-secret-history',
      COOKIE_SECURE: '0',
      ...extraEnv,
    },
    overrides,
  );
  await app.listen({ port: 0, host: '127.0.0.1' });
  t.after(() => app.close());
  const port = app.server.address().port;
  const base = `http://127.0.0.1:${port}`;
  return { app, base, origin: base };
}

function post(base, path, body, { origin, cookie } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (origin) headers.Origin = origin;
  if (cookie) headers.Cookie = cookie;
  return fetch(base + path, { method: 'POST', headers, body: JSON.stringify(body) });
}

async function login(base, origin) {
  const res = await post(base, '/api/login', { password: 'secret123' }, { origin });
  const setCookie = res.headers.get('set-cookie') || '';
  return setCookie.split(';')[0];
}

function getJson(base, path, cookie) {
  return fetch(base + path, { headers: { Cookie: cookie } });
}

test('Timeline: segments, sampling and splitting at gaps', () => {
  const points = [
    [0, 0, 0],
    [10, 10, 0],
    null,
    [100, 0, 10],
    [110, 10, 10],
  ];
  assert.deepEqual(
    splitSegments(points).map((s) => s.length),
    [2, 2],
  );
  const mid = sampleAtTime(points, 5);
  assert.deepEqual(mid, { x: 5, z: 0, ts: 5 });
  assert.equal(sampleAtTime(points, 50), null);
  assert.equal(sampleAtTime(points, -1), null);
  assert.deepEqual(sampleAtTime(points, 100), { x: 0, z: 10, ts: 100 });

  const split = splitTrackAt(points, 5);
  assert.deepEqual(split.position, { x: 5, z: 0, ts: 5 });
  assert.deepEqual(split.past, [[[0, 0, 0], [5, 5, 0]]]);
  assert.deepEqual(split.future, [
    [[5, 5, 0], [10, 10, 0]],
    [[100, 0, 10], [110, 10, 10]],
  ]);

  const gap = splitTrackAt(points, 50);
  assert.equal(gap.position, null);
  assert.deepEqual(gap.past, [[[0, 0, 0], [10, 10, 0]]]);
  assert.deepEqual(gap.future, [[[100, 0, 10], [110, 10, 10]]]);

  const tracks = [{ uid: 'a', name: 'A', points }, { uid: 'b', name: 'B', points: [[200, 1, 2], [210, 3, 4]] }];
  assert.deepEqual(tracksAtTime(tracks, 5), [{ uid: 'a', name: 'A', x: 5, z: 0 }]);
  assert.deepEqual(tracksAtTime(tracks, 205), [{ uid: 'b', name: 'B', x: 2, z: 3 }]);
});

test('Timeline: time bounds, default speed and skipping gaps', () => {
  const tracks = [
    { uid: 'a', points: [[100, 1, 1], [200, 2, 2], null, [1000, 3, 3], [1100, 4, 4]] },
    { uid: 'b', points: [[50, 5, 5], [150, 6, 6]] },
  ];
  assert.deepEqual(trackTimeBounds(tracks), { start: 50, end: 1100 });
  assert.deepEqual(trackTimeBounds([{ uid: 'x', points: [null, []] }]), null);

  assert.equal(defaultPlaybackSpeed(0), 60);
  assert.equal(defaultPlaybackSpeed(7200), 60);
  assert.equal(defaultPlaybackSpeed(7201), 300);
  assert.equal(defaultPlaybackSpeed(86400), 300);

  // active segments are not skipped
  assert.equal(nextPlaybackTime(tracks, 150), null);
  assert.equal(nextPlaybackTime(tracks, 1050), null);
  // gap 200 -> 1000 is larger than 5 minutes
  assert.equal(nextPlaybackTime(tracks, 500), 1000);
  assert.equal(nextPlaybackTime(tracks, 900), 1000);
  // gap of 100 s remains
  const shortGap = [{ uid: 'a', points: [[0, 0, 0], [10, 1, 1], null, [110, 2, 2], [120, 3, 3]] }];
  assert.equal(nextPlaybackTime(shortGap, 50), null);
  // another player covers the gap
  const covered = [
    { uid: 'a', points: [[0, 0, 0], [10, 1, 1], null, [1000, 2, 2], [1010, 3, 3]] },
    { uid: 'b', points: [[100, 4, 4], [900, 5, 5]] },
  ];
  assert.equal(nextPlaybackTime(covered, 500), null);
  // no next point at the end
  assert.equal(nextPlaybackTime(tracks, 1100), null);
});

test('Timeline: local time, duration and building shape', () => {
  const now = new Date(2026, 11, 19, 15, 0, 0);
  const today = Math.floor(new Date(2026, 11, 19, 14, 31, 0).getTime() / 1000);
  const yesterday = Math.floor(new Date(2026, 11, 18, 9, 5, 0).getTime() / 1000);
  const older = Math.floor(new Date(2026, 11, 17, 14, 31, 0).getTime() / 1000);
  assert.equal(formatLocalWhen(today, now.getTime()), 'today 14:31');
  assert.equal(formatLocalWhen(yesterday, now.getTime()), 'yesterday 09:05');
  assert.equal(formatLocalWhen(older, now.getTime()), '12/17/2026 14:31');
  assert.equal(formatLocalWhen(today, now.getTime(), true), 'today 14:31:00');

  assert.equal(formatDuration(0), '0 s');
  assert.equal(formatDuration(59), '59 s');
  assert.equal(formatDuration(90), '1 min');
  assert.equal(formatDuration(5400), '1 h 30 min');
  assert.equal(formatDuration(90000), '1 d 1 h');

  assert.equal(shapeForStructure({ type: 'Fence' }), 'fence');
  assert.equal(shapeForStructure({ type: 'Watchtower' }), 'tower');
  assert.equal(shapeForStructure({ type: 'TerritoryFlag' }), 'flag');
  assert.equal(shapeForStructure({ type: 'TentBase' }), 'tent');
  assert.equal(shapeForStructure({ type: 'SeaChest' }), 'container');
  assert.equal(shapeForStructure({ type: 'UndergroundStash' }), 'hide');

  setLanguage('de', { storage: null });
  const deDay = deDict['duration.day_one'].replace('{count}', '1');
  const deHour = deDict['duration.hour_one'].replace('{count}', '1');
  assert.equal(formatLocalWhen(today, now.getTime()), `${deDict['time.today']} 14:31`);
  assert.equal(formatLocalWhen(older, now.getTime()), '17.12.2026 14:31');
  assert.equal(formatDuration(90000), `${deDay} ${deHour}`);
  setLanguage('en', { storage: null });
});

test('Building filter hides loot by default', () => {
  const structures = [
    { type: 'Fence', x: 1, z: 1, owner_uid: 'a', status: 'present', loot: false },
    { type: 'TentBase', x: 2, z: 2, owner_uid: null, status: 'present', loot: true },
    { type: 'Barrel_ColorBase', x: 3, z: 3, owner_uid: null, status: 'gone', loot: true },
    { type: 'MediumTent_Orange', x: 4, z: 4, owner_uid: 'b', status: 'present', loot: false },
  ];
  assert.deepEqual(filterBuilds(structures).map((s) => s.x), [1, 4]);
  assert.deepEqual(filterBuilds(structures, { showLoot: true }).map((s) => s.x), [1, 2, 4]);
  assert.deepEqual(filterBuilds(structures, { showLoot: true, showGone: true }).map((s) => s.x), [1, 2, 3, 4]);
  assert.deepEqual(filterBuilds(structures, { owner: '__unknown__', showLoot: true }).map((s) => s.x), [2]);
  assert.deepEqual(filterBuilds(structures, { owner: 'b' }).map((s) => s.x), [4]);
  assert.deepEqual(filterBuilds(structures, { type: 'Fence' }).map((s) => s.x), [1]);
  assert.deepEqual(filterBuilds(structures, { type: 'MediumTent' }).map((s) => s.x), [4]);
});

test('Buildings are clustered at low zoom', () => {
  const items = [
    { id: 1, x: 10, z: 10 },
    { id: 2, x: 12, z: 11 },
    { id: 3, x: 400, z: 400 },
  ];
  const project = (it) => ({ x: it.x, y: it.z });
  const clustered = clusterPoints(items, project, -2, -4, 60);
  assert.equal(clustered.length, 2);
  assert.deepEqual(clustered.find((g) => g.items.length === 2).items.map((i) => i.id), [1, 2]);
  const singles = clusterPoints(items, project, -2, 0, 60);
  assert.equal(singles.length, 3);
  assert.ok(singles.every((g) => g.items.length === 1));
});

test('History without a session is rejected with 401', async (t) => {
  const { base } = await makeApp(t);
  const paths = [
    '/api/history/players',
    '/api/history/sessions?uid=mock-uid-1',
    '/api/history/events?limit=10',
    '/api/history/tracks?from=0&to=100',
    '/api/history/builds',
  ];
  for (const path of paths) {
    const res = await fetch(base + path);
    assert.equal(res.status, 401, path);
    const data = await res.json();
    assert.equal(data.ok, false);
    assert.equal(data.code, 'login_required');
    assert.ok(data.message);
  }
});

test('History is forwarded to the bridge with validated parameters', async (t) => {
  const token = 'history-secret-token-7';
  const mock = await startMockBridge({ token });
  t.after(() => mock.close());
  const { base, origin } = await makeApp(t, { BRIDGE_URL: mock.url, BRIDGE_TOKEN: token });
  const cookie = await login(base, origin);

  const playersRes = await getJson(base, '/api/history/players', cookie);
  assert.equal(playersRes.status, 200);
  const players = await playersRes.json();
  assert.equal(players.length, 6);
  assert.ok(players.every((p) => typeof p.uid === 'string' && typeof p.name === 'string' && typeof p.online === 'boolean'));

  const sessionsRes = await getJson(base, '/api/history/sessions?uid=mock-uid-1', cookie);
  assert.equal(sessionsRes.status, 200);
  const sessions = await sessionsRes.json();
  assert.ok(sessions.length > 0);
  for (let i = 1; i < sessions.length; i += 1) {
    assert.ok(sessions[i - 1].start >= sessions[i].start);
  }

  const eventsRes = await getJson(base, '/api/history/events?uid=mock-uid-1&kinds=death&limit=2', cookie);
  assert.equal(eventsRes.status, 200);
  const events = await eventsRes.json();
  assert.ok(events.length >= 1 && events.length <= 2);
  assert.ok(events.every((e) => e.kind === 'death' && e.uid === 'mock-uid-1'));
  assert.ok(events.every((e) => typeof e.code === 'string' && e.params && typeof e.params === 'object'));

  const page1Res = await getJson(base, '/api/history/events?limit=5', cookie);
  const page1 = await page1Res.json();
  assert.equal(page1.length, 5);
  const lastId = page1[page1.length - 1].id;
  const page2Res = await getJson(base, `/api/history/events?limit=5&before=${lastId}`, cookie);
  const page2 = await page2Res.json();
  assert.ok(page2.length > 0);
  assert.ok(page2.every((e) => e.id < lastId));

  const now = Math.floor(Date.now() / 1000);
  const tracksRes = await getJson(
    base,
    `/api/history/tracks?from=${now - 86400}&to=${now}&uid=mock-uid-1&uid=mock-uid-3`,
    cookie,
  );
  assert.equal(tracksRes.status, 200);
  const tracks = await tracksRes.json();
  assert.equal(tracks.tracks.length, 2);
  assert.deepEqual(tracks.tracks.map((tr) => tr.uid).sort(), ['mock-uid-1', 'mock-uid-3']);
  for (const tr of tracks.tracks) {
    assert.ok(Array.isArray(tr.points));
    assert.equal(typeof tr.name, 'string');
  }
  assert.ok(tracks.tracks.some((tr) => tr.points.some((p) => p === null)));

  const buildsRes = await getJson(base, '/api/history/builds', cookie);
  assert.equal(buildsRes.status, 200);
  const builds = await buildsRes.json();
  assert.ok(Number.isFinite(builds.scannedAt));
  assert.ok(Array.isArray(builds.structures) && builds.structures.length > 0);
  assert.ok(builds.structures.some((s) => s.owner_uid === null));
  assert.ok(builds.structures.some((s) => s.status === 'gone'));
  assert.ok(builds.structures.some((s) => s.loot === true));
  assert.ok(builds.structures.some((s) => s.loot === false));
});

test('Invalid history parameters are rejected', async (t) => {
  const { base, origin } = await makeApp(t, { BRIDGE_URL: 'http://127.0.0.1:1' });
  const cookie = await login(base, origin);
  const bad = [
    '/api/history/sessions',
    '/api/history/sessions?uid=',
    '/api/history/sessions?uid=with%20space',
    '/api/history/sessions?uid=a&uid=b',
    '/api/history/events?kinds=unknown',
    '/api/history/events?from=100&to=50',
    '/api/history/events?from=abc',
    '/api/history/events?to=-1',
    '/api/history/events?limit=0',
    '/api/history/events?limit=9999',
    '/api/history/events?before=-3',
    '/api/history/events?foo=1',
    '/api/history/tracks?from=1',
    '/api/history/tracks?from=100&to=50',
    `/api/history/tracks?from=0&to=${8 * 86400}`,
    '/api/history/tracks?from=0&to=100&uid=schlecht%20id',
    '/api/history/tracks?from=0&to=100&other=1',
  ];
  for (const path of bad) {
    const res = await getJson(base, path, cookie);
    assert.equal(res.status, 400, path);
    const data = await res.json();
    assert.equal(data.ok, false);
    assert.equal(data.code, 'bad_request');
    assert.equal(typeof data.params.field, 'string');
    assert.ok(data.message);
  }
  const ok = await getJson(base, '/api/history/sessions?uid=mock-uid-1', cookie);
  assert.equal(ok.status, 502);
});

test('Bridge with disabled history returns 503 with a readable message', async (t) => {
  const token = 'history-aus-token';
  const mock = await startMockBridge({ token, history: false });
  t.after(() => mock.close());
  const { base, origin } = await makeApp(t, { BRIDGE_URL: mock.url, BRIDGE_TOKEN: token });
  const cookie = await login(base, origin);

  const res = await getJson(base, '/api/history/players', cookie);
  assert.equal(res.status, 503);
  const data = await res.json();
  assert.equal(data.ok, false);
  assert.equal(data.code, 'history_unavailable');
  assert.match(data.message, /History/i);

  const stateRes = await getJson(base, '/api/state', cookie);
  assert.equal(stateRes.status, 200);
  const state = await stateRes.json();
  assert.equal(state.online, true);
});
