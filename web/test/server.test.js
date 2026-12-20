import test from 'node:test';
import assert from 'node:assert/strict';
import { buildServer } from '../server.js';
import { hashPassword } from '../lib/auth.js';
import { startMockBridge } from '../mock-bridge.mjs';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

async function makeApp(t, extraEnv = {}, overrides = {}) {
  const hash = await hashPassword('secret123');
  const app = await buildServer(
    {
      ADMIN_PASSWORD_HASH: hash,
      SESSION_SECRET: 'test-secret-123',
      COOKIE_SECURE: '0',
      SERVER_NAME: 'My DayZ Server',
      DEFAULT_LANG: 'en',
      ...extraEnv,
    },
    overrides,
  );
  await app.listen({ port: 0, host: '127.0.0.1' });
  t.after(() => app.close());
  const port = app.server.address().port;
  return { app, port, origin: `http://127.0.0.1:${port}`, base: `http://127.0.0.1:${port}` };
}

function post(base, path, body, { origin, cookie } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (origin) headers.Origin = origin;
  if (cookie) headers.Cookie = cookie;
  return fetch(base + path, { method: 'POST', headers, body: JSON.stringify(body) });
}

async function login(base, origin, password = 'secret123') {
  const res = await post(base, '/api/login', { password }, { origin });
  const setCookie = res.headers.get('set-cookie') || '';
  return { res, cookie: setCookie.split(';')[0], setCookie };
}

test('access without a session is rejected', async (t) => {
  const { base, origin } = await makeApp(t);
  for (const path of ['/api/state', '/api/items', '/api/log?limit=5', '/api/map', '/api/map/image', '/api/map/places']) {
    const res = await fetch(base + path);
    assert.equal(res.status, 401, path);
    const data = await res.json();
    assert.equal(data.ok, false);
    assert.equal(data.code, 'login_required');
    assert.ok(data.message);
  }
  const res = await post(base, '/api/command', { type: 'heal', uid: 'x' }, { origin });
  assert.equal(res.status, 401);
  const session = await (await fetch(base + '/api/session')).json();
  assert.equal(session.authenticated, false);
});

test('login sets an HttpOnly cookie without Secure over HTTP', async (t) => {
  const { base, origin } = await makeApp(t);
  const bad = await post(base, '/api/login', { password: 'wrong' }, { origin });
  assert.equal(bad.status, 401);
  const badData = await bad.json();
  assert.equal(badData.code, 'wrong_password');

  const { res, cookie, setCookie } = await login(base, origin);
  assert.equal(res.status, 200);
  assert.match(cookie, /^sid=/);
  assert.match(setCookie, /HttpOnly/i);
  assert.match(setCookie, /SameSite=Strict/i);
  assert.doesNotMatch(setCookie, /;\s*Secure/i);

  const session = await (await fetch(base + '/api/session', { headers: { Cookie: cookie } })).json();
  assert.equal(session.authenticated, true);

  const state = await fetch(base + '/api/state', { headers: { Cookie: cookie } });
  assert.notEqual(state.status, 401);
});

test('cookie gets the Secure flag with COOKIE_SECURE=1', async (t) => {
  const { base, origin } = await makeApp(t, { COOKIE_SECURE: '1' });
  const { res, setCookie } = await login(base, origin);
  assert.equal(res.status, 200);
  assert.match(setCookie, /;\s*Secure/i);
});

test('lock after 5 failed attempts for 5 minutes', async (t) => {
  const { base, origin } = await makeApp(t);
  for (let i = 1; i <= 4; i += 1) {
    const res = await post(base, '/api/login', { password: 'wrong' }, { origin });
    assert.equal(res.status, 401, `attempt ${i}`);
  }
  const fifth = await post(base, '/api/login', { password: 'wrong' }, { origin });
  assert.equal(fifth.status, 429);
  const fifthData = await fifth.json();
  assert.equal(fifthData.code, 'too_many_attempts');
  assert.equal(fifthData.params.minutes, 5);
  const locked = await post(base, '/api/login', { password: 'secret123' }, { origin });
  assert.equal(locked.status, 429);
  const data = await locked.json();
  assert.equal(data.code, 'too_many_attempts');
  assert.match(data.message, /Too many failed attempts/i);
});

test('origin check on POST', async (t) => {
  const { base, origin } = await makeApp(t);
  const noOrigin = await post(base, '/api/login', { password: 'secret123' }, {});
  assert.equal(noOrigin.status, 403);
  assert.equal((await noOrigin.json()).code, 'bad_origin');

  const wrongOrigin = await post(base, '/api/login', { password: 'secret123' }, { origin: 'http://evil.example' });
  assert.equal(wrongOrigin.status, 403);

  const ok = await post(base, '/api/login', { password: 'secret123' }, { origin });
  assert.equal(ok.status, 200);
});

test('public endpoint needs no login and exposes only the three fields', async (t) => {
  const token = 'public-token-secret-42';
  const { base } = await makeApp(t, {
    SERVER_NAME: 'My DayZ Server',
    DEFAULT_LANG: 'de',
    BRIDGE_TOKEN: token,
  });
  const res = await fetch(base + '/api/public');
  assert.equal(res.status, 200);
  const data = await res.json();
  assert.deepEqual(Object.keys(data).sort(), ['defaultLang', 'serverName', 'version']);
  assert.equal(data.serverName, 'My DayZ Server');
  assert.equal(data.defaultLang, 'de');
  assert.match(data.version, /^\d+\.\d+\.\d+/);
  assert.equal(JSON.stringify(data).includes(token), false);
});

test('proxy against mock bridge and token stays secret', async (t) => {
  const token = 'strict-secret-bridge-token-42';
  const mock = await startMockBridge({ token });
  t.after(() => mock.close());
  const { base, origin } = await makeApp(t, { BRIDGE_URL: mock.url, BRIDGE_TOKEN: token });
  const { cookie } = await login(base, origin);
  const responses = [];

  const stateRes = await fetch(base + '/api/state', { headers: { Cookie: cookie } });
  responses.push(await stateRes.text());
  assert.equal(stateRes.status, 200);
  const state = JSON.parse(responses[0]);
  assert.equal(state.online, true);
  assert.equal(state.scriptActive, true);
  assert.equal(state.world, 'testworld');
  assert.equal(state.worldSize, 8000);
  assert.equal(state.players.length, 4);
  assert.ok(state.players.every((p) => typeof p.name === 'string' && Number.isFinite(p.x)));

  const cmdRes = await post(
    base,
    '/api/command',
    { type: 'teleport', uid: state.players[0].uid, x: 7000, z: 3000 },
    { origin, cookie },
  );
  responses.push(await cmdRes.text());
  assert.equal(cmdRes.status, 200);
  const cmdData = JSON.parse(responses[1]);
  assert.equal(cmdData.ok, true);
  assert.equal(cmdData.code, 'teleported');

  const spawnRes = await post(
    base,
    '/api/command',
    { type: 'spawn', uid: state.players[0].uid, item: 'MockApple', count: 2, mode: 'near' },
    { origin, cookie },
  );
  responses.push(await spawnRes.text());
  assert.equal(spawnRes.status, 200);
  assert.equal(JSON.parse(responses[2]).code, 'spawned_near');

  const kickRes = await post(
    base,
    '/api/kick',
    { rconId: state.players[0].rconId, name: state.players[0].name, reason: 'Test' },
    { origin, cookie },
  );
  responses.push(await kickRes.text());
  assert.equal(kickRes.status, 200);

  const banRes = await post(
    base,
    '/api/ban',
    { rconId: state.players[0].rconId, name: state.players[0].name, minutes: 0, reason: 'Test' },
    { origin, cookie },
  );
  responses.push(await banRes.text());
  assert.equal(banRes.status, 200);

  const sayRes = await post(base, '/api/say', { text: 'Hello everyone' }, { origin, cookie });
  responses.push(await sayRes.text());
  assert.equal(sayRes.status, 200);

  const logRes = await fetch(base + '/api/log?limit=10', { headers: { Cookie: cookie } });
  responses.push(await logRes.text());
  assert.equal(logRes.status, 200);
  const log = JSON.parse(responses[responses.length - 1]);
  assert.ok(Array.isArray(log));
  assert.ok(log.length >= 5);
  for (const entry of log) {
    assert.equal(typeof entry.action, 'string');
    assert.equal(typeof entry.ok, 'boolean');
    assert.equal(typeof entry.code, 'string');
    assert.equal(typeof entry.params, 'object');
    assert.equal(typeof entry.message, 'string');
  }

  const itemsRes = await fetch(base + '/api/items', { headers: { Cookie: cookie } });
  responses.push(await itemsRes.text());
  assert.equal(itemsRes.status, 200);
  const items = JSON.parse(responses[responses.length - 1]);
  assert.ok(Array.isArray(items) && items.length > 0);
  assert.ok(items.every((it) => typeof it.name === 'string' && typeof it.category === 'string'));

  const mapRes = await fetch(base + '/api/map', { headers: { Cookie: cookie } });
  responses.push(await mapRes.text());
  assert.equal(mapRes.status, 200);
  const map = JSON.parse(responses[responses.length - 1]);
  assert.equal(map.world, 'testworld');
  assert.equal(map.worldSize, 8000);
  assert.equal(map.hasImage, true);
  assert.equal(typeof map.version, 'string');

  const placesRes = await fetch(base + '/api/map/places', { headers: { Cookie: cookie } });
  responses.push(await placesRes.text());
  assert.equal(placesRes.status, 200);
  const places = JSON.parse(responses[responses.length - 1]);
  assert.ok(Array.isArray(places) && places.length > 0);
  assert.ok(places.some((p) => p.type === 'military'));

  const imageRes = await fetch(base + '/api/map/image', { headers: { Cookie: cookie } });
  assert.equal(imageRes.status, 200);
  assert.match(imageRes.headers.get('content-type') || '', /^image\/webp/);
  assert.equal(imageRes.headers.get('cache-control'), 'private');
  const etag = imageRes.headers.get('etag');
  assert.ok(etag);
  const imageBytes = Buffer.from(await imageRes.arrayBuffer());
  assert.equal(imageBytes.subarray(0, 4).toString('ascii'), 'RIFF');
  assert.equal(imageBytes.includes(Buffer.from(token)), false);

  const notModified = await fetch(base + '/api/map/image', {
    headers: { Cookie: cookie, 'If-None-Match': etag },
  });
  assert.equal(notModified.status, 304);
  assert.equal(notModified.headers.get('cache-control'), 'private');
  assert.equal(notModified.headers.get('etag'), etag);

  const indexRes = await fetch(base + '/');
  responses.push(await indexRes.text());

  for (const body of responses) {
    assert.equal(body.includes(token), false, 'token must never appear in a response');
  }
});

test('map endpoints report a missing image without crashing', async (t) => {
  const token = 'map-none-token-7';
  const mock = await startMockBridge({ token, map: false, world: 'otherworld', worldSize: 6000 });
  t.after(() => mock.close());
  const { base, origin } = await makeApp(t, { BRIDGE_URL: mock.url, BRIDGE_TOKEN: token });
  const { cookie } = await login(base, origin);

  const mapRes = await fetch(base + '/api/map', { headers: { Cookie: cookie } });
  assert.equal(mapRes.status, 200);
  const map = await mapRes.json();
  assert.deepEqual(
    { world: map.world, worldSize: map.worldSize, hasImage: map.hasImage },
    { world: 'otherworld', worldSize: 6000, hasImage: false },
  );

  const placesRes = await fetch(base + '/api/map/places', { headers: { Cookie: cookie } });
  assert.equal(placesRes.status, 200);
  assert.deepEqual(await placesRes.json(), []);

  const imageRes = await fetch(base + '/api/map/image', { headers: { Cookie: cookie } });
  assert.equal(imageRes.status, 404);
  const data = await imageRes.json();
  assert.equal(data.ok, false);
  assert.equal(data.code, 'no_map');
});

test('mock bridge with MOCK_SCRIPT=0 returns only RCon players and kick/ban still work', async (t) => {
  const mockPath = fileURLToPath(new URL('../mock-bridge.mjs', import.meta.url));
  const child = spawn(process.execPath, [mockPath], {
    env: {
      ...process.env,
      MOCK_BRIDGE_PORT: '0',
      MOCK_SCRIPT: '0',
      MOCK_WORLD: 'customworld',
      MOCK_WORLD_SIZE: '5000',
      MOCK_MAP: '0',
      MOCK_BRIDGE_TOKEN: '',
      BRIDGE_TOKEN: '',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  t.after(() => child.kill('SIGTERM'));
  const url = await new Promise((resolve, reject) => {
    let out = '';
    const timer = setTimeout(() => reject(new Error(`mock did not start: ${out}`)), 5000);
    child.stdout.on('data', (d) => {
      out += d.toString();
      const match = out.match(/http:\/\/127\.0\.0\.1:\d+/);
      if (match) {
        clearTimeout(timer);
        resolve(match[0]);
      }
    });
    child.on('exit', (code) => {
      clearTimeout(timer);
      reject(new Error(`mock exited: ${code} ${out}`));
    });
  });

  const state = await (await fetch(`${url}/state`)).json();
  assert.equal(state.scriptActive, false);
  assert.equal(state.world, 'customworld');
  assert.equal(state.worldSize, 5000);
  assert.equal(state.players.length, 4);
  for (const p of state.players) {
    assert.equal('uid' in p, false);
    assert.equal('steam64' in p, false);
    assert.equal('x' in p, false);
    assert.ok(Number.isInteger(p.rconId));
    assert.equal(typeof p.name, 'string');
    assert.equal(typeof p.ping, 'number');
  }

  const map = await (await fetch(`${url}/map`)).json();
  assert.deepEqual(
    { world: map.world, worldSize: map.worldSize, hasImage: map.hasImage },
    { world: 'customworld', worldSize: 5000, hasImage: false },
  );
  const image = await fetch(`${url}/map/image`);
  assert.equal(image.status, 404);
  assert.equal((await image.json()).code, 'no_map');
  assert.deepEqual(await (await fetch(`${url}/map/places`)).json(), []);
  const items = await (await fetch(`${url}/items`)).json();
  assert.ok(Array.isArray(items) && items.length > 0);

  const target = state.players[0];
  const kick = await fetch(`${url}/rcon/kick`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rconId: target.rconId, name: target.name, reason: 'Test' }),
  });
  assert.equal(kick.status, 200);
  assert.equal((await kick.json()).code, 'kicked');

  const ban = await fetch(`${url}/rcon/ban`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rconId: target.rconId, name: target.name, minutes: 0, reason: 'Test' }),
  });
  assert.equal(ban.status, 200);
  assert.equal((await ban.json()).code, 'banned');
});

test('unreachable bridge returns a readable message', async (t) => {
  const token = 'other-secret-token-99';
  const { base, origin } = await makeApp(t, {
    BRIDGE_URL: 'http://127.0.0.1:1',
    BRIDGE_TOKEN: token,
  });
  const { cookie } = await login(base, origin);

  const stateRes = await fetch(base + '/api/state', { headers: { Cookie: cookie } });
  const text = await stateRes.text();
  assert.equal(stateRes.status, 502);
  assert.equal(text.includes(token), false);
  const data = JSON.parse(text);
  assert.equal(data.ok, false);
  assert.equal(data.code, 'bridge_unreachable');
  assert.match(data.message, /bridge/i);

  const cmdRes = await post(
    base,
    '/api/command',
    { type: 'heal', uid: 'mock-uid-1' },
    { origin, cookie },
  );
  const cmdText = await cmdRes.text();
  assert.equal(cmdRes.status, 502);
  assert.equal(cmdText.includes(token), false);
  const cmdData = JSON.parse(cmdText);
  assert.equal(cmdData.code, 'bridge_unreachable');
  assert.match(cmdData.message, /bridge/i);
});

test('CSP without unsafe-inline for scripts', async (t) => {
  const { base } = await makeApp(t);
  const res = await fetch(base + '/');
  const csp = res.headers.get('content-security-policy') || '';
  assert.match(csp, /default-src 'self'/);
  const scriptSrc = csp.split(';').map((s) => s.trim()).find((s) => s.startsWith('script-src'));
  assert.ok(scriptSrc);
  assert.doesNotMatch(scriptSrc, /unsafe-inline/);
  assert.doesNotMatch(scriptSrc, /unsafe-eval/);
});

test('password hash has scrypt format', async () => {
  const hash = await hashPassword('test');
  assert.match(hash, /^scrypt\$[0-9a-f]+\$[0-9a-f]+$/);
});
