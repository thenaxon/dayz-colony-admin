import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const DEFAULT_WORLD = 'testworld';
const DEFAULT_WORLD_SIZE = 8000;
const TEST_IMAGE_WEBP = Buffer.from(
  'UklGRlAAAABXRUJQVlA4IEQAAAAQAgCdASoQABAAAgA0JZQAEPALFpYuPrnIAP78U0zpRMxgKx1Tju++9u3k/S5Fo+izuBQcHNXv0ggrvGGlr2jPqhIgAA==',
  'base64',
);

const MOCK_ITEMS = [
  { name: 'MockRifle', category: 'weapons' },
  { name: 'MockApple', category: 'food' },
  { name: 'MockBandage', category: 'medical' },
  { name: 'MockCanteen', category: 'tools' },
  { name: 'MockCrate', category: 'containers' },
];

const HISTORY_BASE = [
  { uid: 'mock-uid-1', name: 'Alice', aliases: ['Alice', 'AliceOld'], fx: 0.44, fz: 0.33, online: true },
  { uid: 'mock-uid-2', name: 'Bob', aliases: ['Bob'], fx: 0.68, fz: 0.3, online: true },
  { uid: 'mock-uid-3', name: 'Carol', aliases: ['Carol'], fx: 0.3, fz: 0.55, online: false },
  { uid: 'mock-uid-4', name: 'Dave', aliases: ['Dave'], fx: 0.78, fz: 0.72, online: false },
  { uid: 'mock-uid-5', name: 'Erin', aliases: ['Erin'], fx: 0.55, fz: 0.42, online: false },
  { uid: 'mock-uid-6', name: 'Frank', aliases: ['Frank'], fx: 0.2, fz: 0.52, online: false },
];

function makePlayers(worldSize) {
  const base = [
    { name: 'Alice', fx: 0.44, fz: 0.33, dir: 90 },
    { name: 'Bob', fx: 0.68, fz: 0.28, dir: 200 },
    { name: 'Carol', fx: 0.3, fz: 0.55, dir: 10 },
    { name: 'Dave', fx: 0.78, fz: 0.72, dir: 310 },
  ];
  return base.map((p, i) => ({
    uid: `mock-uid-${i + 1}`,
    steam64: `7656119800000000${i + 1}`,
    name: p.name,
    x: Math.round(p.fx * worldSize),
    y: 20,
    z: Math.round(p.fz * worldSize),
    dir: p.dir,
    health: 100,
    blood: 5000,
    alive: 1,
    unconscious: 0,
    vehicle: 0,
    rconId: i,
    ping: 30 + i * 8,
  }));
}

function step(players, dt, worldSize) {
  const margin = Math.min(200, Math.max(1, worldSize * 0.05));
  for (const p of players) {
    if (!p.alive) continue;
    p.dir = (p.dir + ((Math.random() - 0.5) * 18) + 360) % 360;
    const rad = (p.dir * Math.PI) / 180;
    const speed = (Math.random() < 0.2 ? 0 : 3.5) * dt;
    p.x = Math.min(worldSize - margin, Math.max(margin, p.x + Math.cos(rad) * speed));
    p.z = Math.min(worldSize - margin, Math.max(margin, p.z + Math.sin(rad) * speed));
    p.dir = Math.round(p.dir * 10) / 10;
    p.ping = Math.max(12, Math.min(180, Math.round((p.ping || 40) + (Math.random() - 0.5) * 12)));
  }
}

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makePlaces(worldSize) {
  return [
    { name: 'Alpha Town', type: 'town', x: Math.round(worldSize * 0.25), z: Math.round(worldSize * 0.3) },
    { name: 'Bravo Hill', type: 'hill', x: Math.round(worldSize * 0.62), z: Math.round(worldSize * 0.18) },
    { name: 'Charlie Camp', type: 'military', x: Math.round(worldSize * 0.48), z: Math.round(worldSize * 0.66) },
    { name: 'Delta Ruin', type: 'ruin', x: Math.round(worldSize * 0.82), z: Math.round(worldSize * 0.54) },
    { name: 'Echo Bay', type: 'marine', x: Math.round(worldSize * 0.18), z: Math.round(worldSize * 0.82) },
  ];
}

function buildMockHistory(now, worldSize) {
  const rng = mulberry32(20261219);
  const sessions = new Map();
  const tracks = new Map();
  const events = [];
  const players = [];
  const minPos = Math.min(500, Math.max(1, worldSize * 0.04));
  const maxPos = Math.max(minPos, worldSize - minPos);
  const clamp = (v) => Math.max(minPos, Math.min(maxPos, v));

  HISTORY_BASE.forEach((base, i) => {
    const uid = base.uid;
    const baseX = clamp(base.fx * worldSize);
    const baseZ = clamp(base.fz * worldSize);
    const playerSessions = [];
    const playerPoints = [];
    let px = baseX;
    let pz = baseZ;
    let deaths = 0;

    for (let day = 4; day >= 0; day -= 1) {
      if ((i + day) % 5 === 4 && day !== 0) continue;
      const duration = 1800 + ((i * 733 + day * 977) % 5400);
      let start = now - day * 86400 - (2 + ((i + day * 2) % 6)) * 3600 - i * 300;
      if (start > now - 600) start = now - duration - 300;
      let end = start + duration;
      let open = false;
      if (day === 0 && base.online) {
        end = now;
        start = end - duration;
        open = true;
      } else if (end > now - 120) {
        end = now - 180 - i * 60 - day * 60;
        if (end <= start + 300) end = start + 300;
      }
      const seconds = Math.max(0, end - start);
      playerSessions.push({ start, end, seconds, open });

      let ts = start;
      let idx = 0;
      const gapAt = 2 + Math.floor(rng() * 4);
      let skipped = false;
      const spread = Math.min(260, worldSize * 0.03);
      while (ts <= end) {
        if (!skipped && idx === gapAt && end - start > 1200) {
          skipped = true;
          playerPoints.push(null);
          ts += 420;
          continue;
        }
        const ang = rng() * Math.PI * 2;
        const dist = spread * (0.3 + rng());
        px = clamp(px + Math.cos(ang) * dist);
        pz = clamp(pz + Math.sin(ang) * dist);
        playerPoints.push([ts, Math.round(px), Math.round(pz)]);
        ts += 300;
        idx += 1;
      }
      if (playerPoints.length && playerPoints[playerPoints.length - 1] !== null) {
        const lastPt = playerPoints[playerPoints.length - 1];
        if (lastPt[0] > end) lastPt[0] = end;
      }
      playerPoints.push(null);

      const posAt = (frac) => {
        const t = start + Math.round(seconds * frac);
        const x = clamp(Math.round(baseX + (rng() - 0.5) * worldSize * 0.15));
        const z = clamp(Math.round(baseZ + (rng() - 0.5) * worldSize * 0.15));
        return { t, x, z };
      };
      const addEvent = (kind, frac, opts = {}) => {
        const p = posAt(frac);
        const params = opts.params || {};
        const count = Number.isInteger(opts.count) ? opts.count : Number.isInteger(params.count) ? params.count : 0;
        const entry = {
          id: 0,
          ts: p.t,
          kind,
          code: opts.code || kind,
          params,
          uid,
          name: base.name,
          x: opts.noPos ? null : p.x,
          z: opts.noPos ? null : p.z,
          text: opts.text || '',
          other_uid: opts.other_uid || null,
          other_name: opts.other_name || null,
          count,
        };
        events.push(entry);
      };

      addEvent('connect', 0, { noPos: true, code: 'connected', text: 'connected' });
      if ((i + day) % 2 === 0) addEvent('unconscious', 0.15, { code: 'unconscious', text: 'became unconscious' });
      if ((i + day) % 3 === 1) addEvent('conscious', 0.25, { code: 'conscious', text: 'regained consciousness' });
      const other = HISTORY_BASE[(i + 1 + day) % HISTORY_BASE.length];
      if ((i + day) % 2 === 1) {
        addEvent('hit_player', 0.35, {
          code: 'hit_by_player',
          text: 'was hit by a player',
          other_uid: other.uid,
          other_name: other.name,
        });
      }
      if ((i + day) % 3 === 0) {
        const count = 2 + ((i + day) % 3);
        addEvent('hit_infected', 0.45, {
          code: 'hit_by_infected',
          params: { count },
          count,
          text: count === 1 ? 'was hit by infected once' : `was hit by infected ${count} times`,
        });
      }
      if ((i + day) % 4 === 2) {
        addEvent('hit_other', 0.5, { code: 'hit_by_explosion', text: 'was hurt by an explosion' });
      }
      if ((i * 3 + day) % 4 === 0) {
        const distance = 40 + ((i * 37 + day * 23) % 240);
        addEvent('kill', 0.62, {
          code: 'killed_by_player',
          params: { weapon: 'MockRifle', distance },
          text: `was killed by a player with MockRifle (${distance} m)`,
          other_uid: other.uid,
          other_name: other.name,
        });
      }
      if ((i + day * 2) % 5 === 0) {
        deaths += 1;
        addEvent('death', 0.75, { code: 'died', text: 'died' });
      }
      if ((i + day) % 2 === 0) {
        addEvent('build', 0.8, {
          code: (i + day) % 4 === 0 ? 'placed' : 'built',
          params: (i + day) % 4 === 0 ? { object: 'TentBase' } : { object: 'Fence', part: 'Fence' },
          text: (i + day) % 4 === 0 ? 'placed TentBase' : 'built Fence',
        });
      }
      if ((i + day) % 4 === 1) {
        addEvent('unbuild', 0.85, {
          code: 'dismantled',
          params: { object: 'Fence', part: 'Fence' },
          text: 'dismantled Fence',
        });
      }
      if ((i + day) % 6 === 0) {
        addEvent('other', 0.9, { code: 'teleported', text: 'was teleported' });
      }
      addEvent('disconnect', 1, { noPos: true, code: 'disconnected', text: 'disconnected' });
    }

    if (base.online) {
      const last = playerSessions[playerSessions.length - 1];
      if (last && last.open) {
        const rec = last.start + Math.max(60, Math.floor((now - last.start) * 0.8));
        const ts = Math.min(now - 30, rec);
        if (i === 0) {
          events.push({
            id: 0,
            ts,
            kind: 'build',
            code: 'raised',
            params: { object: 'TerritoryFlag' },
            uid,
            name: base.name,
            x: Math.round(baseX + Math.min(180, worldSize * 0.02)),
            z: Math.round(baseZ - Math.min(220, worldSize * 0.025)),
            text: 'raised TerritoryFlag',
            other_uid: null,
            other_name: null,
            count: 0,
          });
        } else {
          events.push({
            id: 0,
            ts,
            kind: 'hit_infected',
            code: 'hit_by_infected',
            params: { count: 3 },
            uid,
            name: base.name,
            x: Math.round(baseX + Math.min(180, worldSize * 0.02)),
            z: Math.round(baseZ - Math.min(220, worldSize * 0.025)),
            text: 'was hit by infected 3 times',
            other_uid: null,
            other_name: null,
            count: 3,
          });
        }
      }
    }

    sessions.set(uid, playerSessions.sort((a, b) => b.start - a.start));
    tracks.set(uid, playerPoints);
    const firstSeen = Math.min(...playerSessions.map((s) => s.start));
    const lastSeen = Math.max(...playerSessions.map((s) => s.end));
    const playSeconds = playerSessions.reduce((sum, s) => sum + s.seconds, 0);
    players.push({
      uid,
      name: base.name,
      names: base.aliases,
      firstSeen,
      lastSeen,
      sessions: playerSessions.length,
      playSeconds,
      deaths,
      online: base.online,
    });
  });

  events.sort((a, b) => a.ts - b.ts || a.uid.localeCompare(b.uid));
  events.forEach((e, idx) => {
    e.id = idx + 1;
  });

  const u = worldSize / 8000;
  const baseX = (uid, fx) => {
    const p = HISTORY_BASE.find((item) => item.uid === uid);
    return p ? p.fx * worldSize : fx * worldSize;
  };
  const baseZ = (uid, fz) => {
    const p = HISTORY_BASE.find((item) => item.uid === uid);
    return p ? p.fz * worldSize : fz * worldSize;
  };
  const structures = [
    { type: 'Fence', owner: 'mock-uid-1', ox: -30, oz: -20, age: 30, status: 'present' },
    { type: 'Fence', owner: 'mock-uid-1', ox: -10, oz: -5, age: 30, status: 'present' },
    { type: 'Fence', owner: 'mock-uid-1', ox: 10, oz: 10, age: 30, status: 'present' },
    { type: 'Watchtower', owner: 'mock-uid-1', ox: -100, oz: -120, age: 48, status: 'present' },
    { type: 'TerritoryFlag', owner: 'mock-uid-1', ox: -60, oz: -85, age: 48, status: 'present' },
    { type: 'TentBase', owner: 'mock-uid-2', ox: -25, oz: -20, age: 22, status: 'present' },
    { type: 'MediumTent_Orange', owner: 'mock-uid-2', ox: 20, oz: 40, age: 20, status: 'gone' },
    { type: 'SeaChest', owner: 'mock-uid-2', ox: 40, oz: 15, age: 18, status: 'present' },
    { type: 'WoodenCrate', owner: 'mock-uid-2', ox: 50, oz: 20, age: 18, status: 'present' },
    { type: 'Barrel_ColorBase', owner: 'mock-uid-2', ox: 70, oz: 35, age: 17, status: 'present' },
    { type: 'Fence', owner: 'mock-uid-3', ox: -20, oz: -15, age: 60, status: 'present' },
    { type: 'HescoBox', owner: 'mock-uid-3', ox: 25, oz: 35, age: 55, status: 'present' },
    { type: 'UndergroundStash', owner: 'mock-uid-3', ox: 65, oz: 55, age: 40, status: 'unknown' },
    { type: 'TerritoryFlag', owner: 'mock-uid-4', ox: -30, oz: -30, age: 70, status: 'present' },
    { type: 'Watchtower', owner: 'mock-uid-4', ox: 45, oz: 45, age: 65, status: 'gone' },
    { type: 'TentBase', owner: null, ox: -80, oz: -70, age: null, status: 'present', anchor: 'mock-uid-5' },
    { type: 'Fence', owner: null, ox: -20, oz: -25, age: null, status: 'present', anchor: 'mock-uid-5' },
    { type: 'UndergroundStash', owner: null, ox: 35, oz: 25, age: null, status: 'present', anchor: 'mock-uid-6' },
    { type: 'Barrel_ColorBase', owner: null, ox: 70, oz: 60, age: null, status: 'gone', anchor: 'mock-uid-6' },
    { type: 'Fence', owner: 'mock-uid-5', ox: -100, oz: -60, age: 10, status: 'present', anchor: 'mock-uid-5' },
    { type: 'TentBase', owner: 'mock-uid-5', ox: -80, oz: -40, age: 10, status: 'present', anchor: 'mock-uid-5' },
    { type: 'TentBase', owner: null, ox: 150, oz: 80, age: null, status: 'present', loot: true },
    { type: 'TentBase', owner: null, ox: -60, oz: 130, age: null, status: 'present', loot: true },
    { type: 'Barrel_ColorBase', owner: null, ox: 260, oz: 90, age: null, status: 'present', loot: true },
    { type: 'WoodenCrate', owner: null, ox: 320, oz: 140, age: null, status: 'gone', loot: true },
  ];
  const byUid = new Map(HISTORY_BASE.map((p) => [p.uid, p.name]));
  const builds = {
    scannedAt: now - 180,
    structures: structures.map((s) => {
      const anchor = s.anchor || s.owner;
      const x = clamp(baseX(anchor, 0.5) + s.ox * u);
      const z = clamp(baseZ(anchor, 0.5) + s.oz * u);
      return {
        type: s.type,
        x: Math.round(x),
        z: Math.round(z),
        owner_uid: s.owner,
        owner_name: s.owner && byUid.has(s.owner) ? byUid.get(s.owner) : null,
        builtAt: s.age === null ? null : now - 3600 * s.age,
        status: s.status,
        loot: s.loot === true,
      };
    }),
  };
  players.sort((a, b) => b.lastSeen - a.lastSeen);
  return { players, sessions, tracks, events, builds };
}

function filterTrackPoints(points, from, to) {
  const out = [];
  let pendingGap = false;
  let started = false;
  for (const p of points) {
    if (p === null) {
      if (started) pendingGap = true;
      continue;
    }
    const ts = p[0];
    if (ts < from || ts > to) continue;
    if (pendingGap && out.length) out.push(null);
    pendingGap = false;
    started = true;
    out.push(p);
  }
  return out;
}

function thinPoints(points, max) {
  const real = points.filter((p) => p !== null).length;
  if (real <= max) return points;
  const step = real / max;
  const out = [];
  let index = 0;
  let next = 0;
  let lastWasNull = false;
  for (const p of points) {
    if (p === null) {
      if (out.length && !lastWasNull) out.push(null);
      lastWasNull = true;
      continue;
    }
    if (index === 0 || index === real - 1 || index >= next) {
      out.push(p);
      next = Math.floor(out.filter((x) => x !== null).length * step);
    }
    index += 1;
    lastWasNull = false;
  }
  return out;
}

export function startMockBridge({
  port = 0,
  host = '127.0.0.1',
  token = '',
  script = true,
  history = true,
  world = DEFAULT_WORLD,
  worldSize = DEFAULT_WORLD_SIZE,
  map = true,
} = {}) {
  const size = Number.isFinite(Number(worldSize)) && Number(worldSize) > 0 ? Number(worldSize) : DEFAULT_WORLD_SIZE;
  const worldName = typeof world === 'string' && world.trim() ? world.trim() : DEFAULT_WORLD;
  const hasImage = map !== false && map !== 0 && map !== '0';
  const version = `mock-${worldName}-${size}-${hasImage ? 'img' : 'noimg'}-v1`;
  const scriptActive = script;
  const players = makePlayers(size);
  const places = hasImage ? makePlaces(size) : [];
  const log = [];
  const historyData = buildMockHistory(Math.floor(Date.now() / 1000), size);
  let last = Date.now();

  const tick = setInterval(() => {
    const now = Date.now();
    step(players, (now - last) / 1000, size);
    last = now;
  }, 500);
  tick.unref?.();

  function addLog(action, detail, ok, code, params, message) {
    log.unshift({
      ts: new Date().toISOString(),
      action,
      detail,
      ok,
      code,
      params: params || {},
      message,
    });
    if (log.length > 500) log.length = 500;
  }

  function send(res, status, data, extraHeaders = {}) {
    const body = JSON.stringify(data);
    res.writeHead(status, {
      'Content-Type': 'application/json; charset=utf-8',
      'Content-Length': Buffer.byteLength(body),
      ...extraHeaders,
    });
    res.end(body);
  }

  function sendResult(res, status, ok, code, params, message) {
    send(res, status, { ok, code, params: params || {}, message });
  }

  function readBody(req) {
    return new Promise((resolve, reject) => {
      let sizeBytes = 0;
      const chunks = [];
      req.on('data', (c) => {
        sizeBytes += c.length;
        if (sizeBytes > 64 * 1024) {
          reject(new Error('too large'));
          req.destroy();
          return;
        }
        chunks.push(c);
      });
      req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
      req.on('error', reject);
    });
  }

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, 'http://localhost');
    if (url.pathname === '/health') {
      send(res, 200, { ok: true });
      return;
    }
    if (token) {
      const auth = req.headers.authorization || '';
      if (auth !== `Bearer ${token}`) {
        sendResult(res, 401, false, 'unauthorized', {}, 'Unauthorized.');
        return;
      }
    }
    const method = req.method;

    if (method === 'GET' && url.pathname === '/state') {
      const now = new Date();
      send(res, 200, {
        online: true,
        ageSeconds: scriptActive ? 0.1 : 999,
        scriptActive,
        world: worldName,
        worldSize: size,
        hour: now.getHours(),
        minute: now.getMinutes(),
        maxPlayers: 30,
        players: scriptActive
          ? players.map((p) => ({ ...p }))
          : players.map((p) => ({
              rconId: p.rconId,
              name: p.name,
              ping: p.ping,
            })),
      });
      return;
    }

    if (method === 'GET' && url.pathname === '/map') {
      send(res, 200, { world: worldName, worldSize: size, hasImage, version });
      return;
    }

    if (method === 'GET' && url.pathname === '/map/image') {
      if (!hasImage) {
        sendResult(res, 404, false, 'no_map', {}, 'No map image available.');
        return;
      }
      const etag = `"mock-${worldName}-${size}"`;
      if (req.headers['if-none-match'] === etag) {
        res.writeHead(304, { ETag: etag, 'Cache-Control': 'private' });
        res.end();
        return;
      }
      res.writeHead(200, {
        'Content-Type': 'image/webp',
        'Content-Length': TEST_IMAGE_WEBP.length,
        ETag: etag,
        'Cache-Control': 'private',
      });
      res.end(TEST_IMAGE_WEBP);
      return;
    }

    if (method === 'GET' && url.pathname === '/map/places') {
      send(res, 200, places);
      return;
    }

    if (method === 'GET' && url.pathname === '/items') {
      send(res, 200, MOCK_ITEMS);
      return;
    }

    if (method === 'POST') {
      let body;
      try {
        const raw = await readBody(req);
        body = raw ? JSON.parse(raw) : {};
      } catch {
        sendResult(res, 400, false, 'bad_request', { field: 'body' }, 'Invalid JSON.');
        return;
      }
      if (url.pathname === '/command') {
        const type = body.type;
        if (!['teleport', 'spawn', 'heal', 'notify'].includes(type)) {
          sendResult(res, 400, false, 'unknown_command', {}, 'Unknown command.');
          return;
        }
        if (type === 'teleport') {
          const p = players.find((x) => x.uid === body.uid);
          if (!p) {
            sendResult(res, 404, false, 'player_not_found', {}, 'Player not found.');
            return;
          }
          if (
            typeof body.x !== 'number' ||
            typeof body.z !== 'number' ||
            !Number.isFinite(body.x) ||
            !Number.isFinite(body.z)
          ) {
            sendResult(res, 400, false, 'bad_request', { field: 'x' }, 'Target is required.');
            return;
          }
          if (body.x < 0 || body.z < 0 || body.x > size || body.z > size) {
            sendResult(res, 400, false, 'outside_map', {}, 'Target is outside the map.');
            return;
          }
          p.x = body.x;
          p.z = body.z;
          addLog('teleport', body, true, 'teleported', {}, `Player ${p.name} teleported.`);
          sendResult(res, 200, true, 'teleported', {}, `Player ${p.name} teleported.`);
          return;
        }
        if (type === 'spawn') {
          if (typeof body.item !== 'string' || !body.item.trim()) {
            sendResult(res, 400, false, 'invalid_item', {}, 'Invalid item.');
            return;
          }
          if (!Number.isInteger(body.count) || body.count < 1 || body.count > 20) {
            sendResult(res, 400, false, 'invalid_count', {}, 'Invalid count.');
            return;
          }
          const mode = body.mode;
          let code;
          if (mode === 'ground') {
            if (
              typeof body.x !== 'number' ||
              typeof body.z !== 'number' ||
              !Number.isFinite(body.x) ||
              !Number.isFinite(body.z)
            ) {
              sendResult(res, 400, false, 'bad_request', { field: 'x' }, 'Position is required.');
              return;
            }
            if (body.x < 0 || body.z < 0 || body.x > size || body.z > size) {
              sendResult(res, 400, false, 'outside_map', {}, 'Target is outside the map.');
              return;
            }
            code = 'spawned_ground';
          } else if (mode === 'near' || mode === 'inventory') {
            const p = players.find((x) => x.uid === body.uid);
            if (!p) {
              sendResult(res, 404, false, 'player_not_found', {}, 'Player not found.');
              return;
            }
            code = `spawned_${mode}`;
          } else {
            sendResult(res, 400, false, 'unknown_mode', {}, 'Unknown placement mode.');
            return;
          }
          const params = { count: body.count, item: body.item };
          const message = `Spawned ${body.count} x ${body.item}.`;
          addLog('spawn', body, true, code, params, message);
          sendResult(res, 200, true, code, params, message);
          return;
        }
        if (type === 'heal') {
          const p = players.find((x) => x.uid === body.uid);
          if (!p) {
            sendResult(res, 404, false, 'player_not_found', {}, 'Player not found.');
            return;
          }
          p.health = 100;
          p.blood = 5000;
          addLog('heal', body, true, 'healed', {}, `Player ${p.name} healed.`);
          sendResult(res, 200, true, 'healed', {}, `Player ${p.name} healed.`);
          return;
        }
        if (type === 'notify') {
          if (typeof body.text !== 'string' || !body.text.trim()) {
            sendResult(res, 400, false, 'text_missing', {}, 'Message missing.');
            return;
          }
          if (body.text.length > 500) {
            sendResult(res, 400, false, 'text_too_long', {}, 'Message is too long.');
            return;
          }
          if (body.uid) {
            const p = players.find((x) => x.uid === body.uid);
            if (!p) {
              sendResult(res, 404, false, 'player_not_found', {}, 'Player not found.');
              return;
            }
            addLog('notify', body, true, 'notified', {}, 'Message sent to player.');
            sendResult(res, 200, true, 'notified', {}, 'Message sent to player.');
            return;
          }
          addLog('notify', body, true, 'notified_all', {}, 'Message sent to all players.');
          sendResult(res, 200, true, 'notified_all', {}, 'Message sent to all players.');
          return;
        }
      }
      if (url.pathname === '/rcon/kick' || url.pathname === '/rcon/ban') {
        const action = url.pathname.split('/').pop();
        const p = players.find((x) => x.rconId === body.rconId && x.name === body.name);
        if (!p) {
          sendResult(res, 409, false, 'rcon_player_changed', {}, 'The player has left or reconnected. Nothing was done.');
          return;
        }
        if (action === 'ban') {
          if (!Number.isInteger(body.minutes) || body.minutes < 0) {
            sendResult(res, 400, false, 'bad_request', { field: 'minutes' }, 'Invalid duration.');
            return;
          }
          const params = { name: p.name, minutes: body.minutes };
          const message = `${p.name} was banned.`;
          addLog('ban', body, true, 'banned', params, message);
          sendResult(res, 200, true, 'banned', params, message);
          return;
        }
        const params = { name: p.name };
        const message = `${p.name} was kicked.`;
        addLog('kick', body, true, 'kicked', params, message);
        sendResult(res, 200, true, 'kicked', params, message);
        return;
      }
      if (url.pathname === '/rcon/say') {
        if (typeof body.text !== 'string' || !body.text.trim() || body.text.length > 500) {
          sendResult(res, 400, false, 'bad_request', { field: 'text' }, 'Message is missing or too long.');
          return;
        }
        addLog('say', { text: body.text }, true, 'said', {}, 'Message sent to everyone.');
        sendResult(res, 200, true, 'said', {}, 'Message sent to everyone.');
        return;
      }
    }

    if (method === 'GET' && url.pathname === '/log') {
      const limit = Math.min(Math.max(Number.parseInt(url.searchParams.get('limit') || '100', 10) || 100, 1), 500);
      send(res, 200, log.slice(0, limit));
      return;
    }

    if (method === 'GET' && url.pathname.startsWith('/history/')) {
      if (!history) {
        sendResult(res, 503, false, 'history_unavailable', {}, 'History is disabled.');
        return;
      }
      const section = url.pathname.slice('/history/'.length);
      if (section === 'players') {
        send(res, 200, historyData.players);
        return;
      }
      if (section === 'sessions') {
        const uid = url.searchParams.get('uid');
        if (!uid) {
          sendResult(res, 400, false, 'bad_request', { field: 'uid' }, 'Player ID missing.');
          return;
        }
        if (!historyData.sessions.has(uid)) {
          send(res, 200, []);
          return;
        }
        send(res, 200, historyData.sessions.get(uid).slice(0, 500));
        return;
      }
      if (section === 'events') {
        let list = [...historyData.events].sort((a, b) => b.id - a.id);
        const from = url.searchParams.has('from') ? Number(url.searchParams.get('from')) : null;
        const to = url.searchParams.has('to') ? Number(url.searchParams.get('to')) : null;
        const uid = url.searchParams.get('uid');
        const kindsRaw = url.searchParams.get('kinds');
        const kinds = kindsRaw ? new Set(kindsRaw.split(',')) : null;
        const before = url.searchParams.has('before') ? Number(url.searchParams.get('before')) : null;
        if (Number.isFinite(from)) list = list.filter((e) => e.ts >= from);
        if (Number.isFinite(to)) list = list.filter((e) => e.ts <= to);
        if (uid) list = list.filter((e) => e.uid === uid);
        if (kinds) list = list.filter((e) => kinds.has(e.kind));
        if (Number.isFinite(before)) list = list.filter((e) => e.id < before);
        const limit = Math.min(Math.max(Number.parseInt(url.searchParams.get('limit') || '200', 10) || 200, 1), 500);
        send(res, 200, list.slice(0, limit));
        return;
      }
      if (section === 'tracks') {
        const nowSec = Math.floor(Date.now() / 1000);
        const to = url.searchParams.has('to') ? Number(url.searchParams.get('to')) : nowSec;
        const from = url.searchParams.has('from') ? Number(url.searchParams.get('from')) : to - 86400;
        const uids = url.searchParams.getAll('uid');
        const selected = uids.length ? HISTORY_BASE.filter((p) => uids.includes(p.uid)) : HISTORY_BASE;
        const result = selected.map((p) => {
          const pts = historyData.tracks.get(p.uid) || [];
          return {
            uid: p.uid,
            name: p.name,
            points: thinPoints(filterTrackPoints(pts, from, to), 5000),
          };
        });
        send(res, 200, { tracks: result });
        return;
      }
      if (section === 'builds') {
        send(res, 200, historyData.builds);
        return;
      }
      sendResult(res, 404, false, 'not_found', {}, 'Not found.');
      return;
    }

    sendResult(res, 404, false, 'not_found', {}, 'Not found.');
  });

  return new Promise((resolve) => {
    server.listen(port, host, () => {
      const addr = server.address();
      resolve({
        server,
        port: addr.port,
        url: `http://${host}:${addr.port}`,
        world: worldName,
        worldSize: size,
        hasImage,
        close: () =>
          new Promise((done) => {
            clearInterval(tick);
            server.close(() => done());
            server.closeAllConnections?.();
          }),
      });
    });
  });
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const port = Number(process.env.MOCK_BRIDGE_PORT || process.env.PORT || 8798);
  const token = process.env.MOCK_BRIDGE_TOKEN || process.env.BRIDGE_TOKEN || '';
  const script = process.env.MOCK_SCRIPT !== '0' && process.env.MOCK_SCRIPT_ACTIVE !== '0';
  const history = process.env.MOCK_HISTORY !== '0';
  const world = process.env.MOCK_WORLD || DEFAULT_WORLD;
  const requestedSize = Number(process.env.MOCK_WORLD_SIZE);
  const worldSize = Number.isFinite(requestedSize) && requestedSize > 0 ? requestedSize : DEFAULT_WORLD_SIZE;
  const map = process.env.MOCK_MAP !== '0';
  startMockBridge({ port, host: '127.0.0.1', token, script, history, world, worldSize, map }).then((m) => {
    process.stdout.write(`Mock bridge listening on ${m.url}\n`);
  });
}
