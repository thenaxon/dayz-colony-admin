import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import fs from 'node:fs/promises';
import Fastify from 'fastify';
import fastifyStatic from '@fastify/static';
import fastifyCookie from '@fastify/cookie';
import { verifyPassword, createSessionToken, verifySessionToken } from './lib/auth.js';
import { createBridgeClient, BridgeError } from './lib/bridge.js';
import { parseHistoryQuery } from './lib/history.js';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = path.join(ROOT, 'public');
const SESSION_MS = 30 * 24 * 3600 * 1000;
const LOCK_MS = 5 * 60 * 1000;
const LOCK_MAX = 5;
const FAILURES_MAX = 1000;
const COOKIE_NAME = 'sid';

const CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "connect-src 'self'",
  "font-src 'self'",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join('; ');

function fail(reply, status, code, params = {}, message = '') {
  return reply.code(status).send({ ok: false, code, params, message: message || code });
}

function badRequest(reply, field, message) {
  return fail(reply, 400, 'bad_request', { field }, message);
}

function isFiniteNumber(v) {
  return typeof v === 'number' && Number.isFinite(v);
}

function cleanCommand(body) {
  if (!body || typeof body !== 'object') return { error: { field: 'body', message: 'Invalid command.' } };
  const type = body.type;
  if (!['teleport', 'spawn', 'heal', 'notify'].includes(type)) {
    return { error: { field: 'type', message: 'Unknown command.' } };
  }
  const uid = typeof body.uid === 'string' ? body.uid : '';
  const item = typeof body.item === 'string' ? body.item.trim() : '';
  const mode = typeof body.mode === 'string' ? body.mode : '';
  const text = typeof body.text === 'string' ? body.text : '';
  const count = Number.isInteger(body.count) ? body.count : 0;

  if (type === 'teleport') {
    if (!uid) return { error: { field: 'uid', message: 'Player is required.' } };
    if (!isFiniteNumber(body.x)) return { error: { field: 'x', message: 'Target is required.' } };
    if (!isFiniteNumber(body.z)) return { error: { field: 'z', message: 'Target is required.' } };
    return { value: { type, uid, x: body.x, z: body.z, item: '', count: 0, mode: '', text: '' } };
  }
  if (type === 'heal') {
    if (!uid) return { error: { field: 'uid', message: 'Player is required.' } };
    return { value: { type, uid, x: 0, z: 0, item: '', count: 0, mode: '', text: '' } };
  }
  if (type === 'notify') {
    if (!text.trim() || text.length > 500) {
      return { error: { field: 'text', message: 'Message is missing or too long.' } };
    }
    return { value: { type, uid, x: 0, z: 0, item: '', count: 0, mode: '', text } };
  }
  if (!item || item.length > 80) return { error: { field: 'item', message: 'Item is required.' } };
  if (!Number.isInteger(count) || count < 1 || count > 20) {
    return { error: { field: 'count', message: 'Count must be between 1 and 20.' } };
  }
  if (mode === 'ground') {
    if (!isFiniteNumber(body.x)) return { error: { field: 'x', message: 'Position is required.' } };
    if (!isFiniteNumber(body.z)) return { error: { field: 'z', message: 'Position is required.' } };
    return { value: { type, uid: '', x: body.x, z: body.z, item, count, mode, text: '' } };
  }
  if (mode === 'near' || mode === 'inventory') {
    if (!uid) return { error: { field: 'uid', message: 'Player is required.' } };
    return { value: { type, uid, x: 0, z: 0, item, count, mode, text: '' } };
  }
  return { error: { field: 'mode', message: 'Invalid placement mode.' } };
}

function normalizeDefaultLang(value) {
  const v = String(value || '').trim().toLowerCase();
  return v === 'en' || v === 'de' || v === 'auto' ? v : 'auto';
}

function etagMatches(header, etag) {
  if (!header) return false;
  for (let value of String(header).split(',')) {
    value = value.trim();
    if (value === '*') return true;
    if (value.startsWith('W/')) value = value.slice(2);
    if (value === etag) return true;
  }
  return false;
}

export async function buildServer(env = process.env, overrides = {}) {
  let version = '0.0.0';
  try {
    const pkg = JSON.parse(await fs.readFile(path.join(ROOT, 'package.json'), 'utf8'));
    if (typeof pkg.version === 'string' && pkg.version) version = pkg.version;
  } catch {
    version = '0.0.0';
  }

  const config = {
    host: env.WEB_HOST || '127.0.0.1',
    port: Number(env.WEB_PORT || env.PORT || 8795),
    bridgeUrl: env.BRIDGE_URL || '',
    bridgeToken: env.BRIDGE_TOKEN || '',
    adminPasswordHash: env.ADMIN_PASSWORD_HASH || '',
    sessionSecret: env.SESSION_SECRET || '',
    cookieSecure: env.COOKIE_SECURE === '1',
    serverName: env.SERVER_NAME || 'DayZ Admin',
    defaultLang: normalizeDefaultLang(env.DEFAULT_LANG),
    version,
    publicDir: PUBLIC_DIR,
    ...overrides,
  };
  if (!config.sessionSecret) throw new Error('SESSION_SECRET is missing.');
  if (!config.adminPasswordHash) throw new Error('ADMIN_PASSWORD_HASH is missing.');

  const bridge = createBridgeClient({ url: config.bridgeUrl, token: config.bridgeToken });
  const app = Fastify({ logger: false, bodyLimit: 64 * 1024, forceCloseConnections: true });

  await app.register(fastifyCookie);

  const failures = new Map();

  function pruneFailures(now = Date.now()) {
    for (const [ip, entry] of failures) {
      const expiresAt = entry.until > now ? entry.until : entry.updated + LOCK_MS;
      if (expiresAt <= now) failures.delete(ip);
    }
  }

  function lockedUntil(ip) {
    const now = Date.now();
    pruneFailures(now);
    const entry = failures.get(ip);
    if (!entry) return 0;
    if (entry.until && entry.until <= now) {
      failures.delete(ip);
      return 0;
    }
    return entry.until || 0;
  }

  function recordFailure(ip) {
    const now = Date.now();
    pruneFailures(now);
    const existing = failures.get(ip);
    const entry = existing || { count: 0, until: 0, updated: now };
    entry.count += 1;
    entry.updated = now;
    if (entry.count >= LOCK_MAX) entry.until = now + LOCK_MS;
    if (!existing && failures.size >= FAILURES_MAX) {
      const oldest = failures.keys().next().value;
      if (oldest !== undefined) failures.delete(oldest);
    }
    failures.set(ip, entry);
    return entry.until > 0;
  }

  function authenticated(req) {
    const token = req.cookies ? req.cookies[COOKIE_NAME] : undefined;
    return verifySessionToken(config.sessionSecret, token);
  }

  async function requireAuth(req, reply) {
    if (!authenticated(req)) {
      return fail(reply, 401, 'login_required', {}, 'Not logged in.');
    }
  }

  function bridgeFail(reply, err) {
    if (err instanceof BridgeError) {
      return fail(reply, err.status, err.code || 'bridge_unreachable', err.params || {}, err.message);
    }
    return fail(reply, 502, 'bridge_unreachable', {}, 'The bridge is not reachable.');
  }

  async function forward(reply, bridgePath, options) {
    try {
      const r = await bridge.request(bridgePath, options);
      return reply.code(r.status).send(r.data);
    } catch (err) {
      return bridgeFail(reply, err);
    }
  }

  app.addHook('onSend', async (req, reply, payload) => {
    reply.header('Content-Security-Policy', CSP);
    reply.header('X-Content-Type-Options', 'nosniff');
    reply.header('X-Frame-Options', 'DENY');
    reply.header('Referrer-Policy', 'no-referrer');
    return payload;
  });

  app.addHook('onRequest', async (req, reply) => {
    if (req.method !== 'POST') return;
    if (!req.url.startsWith('/api/')) return;
    const origin = req.headers.origin;
    let ok = false;
    if (typeof origin === 'string' && origin !== 'null') {
      try {
        const parsed = new URL(origin);
        ok = parsed.host === req.headers.host;
      } catch {
        ok = false;
      }
    }
    if (!ok) {
      return fail(reply, 403, 'bad_origin', {}, 'Invalid origin.');
    }
  });

  app.setNotFoundHandler((req, reply) => {
    return fail(reply, 404, 'not_found', {}, 'Not found.');
  });

  app.setErrorHandler((err, req, reply) => {
    const status = err.statusCode && err.statusCode >= 400 ? err.statusCode : 500;
    if (status === 400) return badRequest(reply, 'body', 'Invalid request.');
    if (status === 413) return fail(reply, 413, 'bad_request', { field: 'body' }, 'Request is too large.');
    const safeStatus = status >= 500 ? 500 : status;
    return fail(reply, safeStatus, 'internal_error', {}, 'Internal error.');
  });

  app.get('/api/health', async () => ({ ok: true }));

  app.get('/api/public', async () => ({
    serverName: config.serverName,
    defaultLang: config.defaultLang,
    version: config.version,
  }));

  app.post('/api/login', async (req, reply) => {
    const ip = req.ip;
    const until = lockedUntil(ip);
    if (until) {
      const minutes = Math.max(1, Math.ceil((until - Date.now()) / 60000));
      return fail(
        reply,
        429,
        'too_many_attempts',
        { minutes },
        `Too many failed attempts. Wait ${minutes} minutes.`,
      );
    }
    const password = req.body && typeof req.body.password === 'string' ? req.body.password : '';
    const ok = password.length > 0 && (await verifyPassword(password, config.adminPasswordHash));
    if (!ok) {
      const locked = recordFailure(ip);
      if (locked) {
        return fail(
          reply,
          429,
          'too_many_attempts',
          { minutes: Math.ceil(LOCK_MS / 60000) },
          'Too many failed attempts. Wait 5 minutes.',
        );
      }
      return fail(reply, 401, 'wrong_password', {}, 'Wrong password.');
    }
    failures.delete(ip);
    const token = createSessionToken(config.sessionSecret, SESSION_MS);
    reply.setCookie(COOKIE_NAME, token, {
      path: '/',
      httpOnly: true,
      sameSite: 'strict',
      secure: config.cookieSecure,
      maxAge: Math.floor(SESSION_MS / 1000),
    });
    return { ok: true };
  });

  app.post('/api/logout', async (req, reply) => {
    reply.clearCookie(COOKIE_NAME, {
      path: '/',
      httpOnly: true,
      sameSite: 'strict',
      secure: config.cookieSecure,
    });
    return { ok: true };
  });

  app.get('/api/session', async (req) => ({ authenticated: authenticated(req) }));

  app.get('/api/state', { preHandler: requireAuth }, async (req, reply) => {
    return forward(reply, '/state');
  });

  app.post('/api/command', { preHandler: requireAuth }, async (req, reply) => {
    const cleaned = cleanCommand(req.body);
    if (cleaned.error) return badRequest(reply, cleaned.error.field, cleaned.error.message);
    return forward(reply, '/command', { method: 'POST', body: cleaned.value });
  });

  for (const kind of ['kick', 'ban', 'say']) {
    app.post(`/api/${kind}`, { preHandler: requireAuth }, async (req, reply) => {
      const b = req.body && typeof req.body === 'object' ? req.body : {};
      let payload;
      if (kind === 'say') {
        const text = typeof b.text === 'string' ? b.text : '';
        if (!text.trim() || text.length > 500) {
          return badRequest(reply, 'text', 'Message is missing or too long.');
        }
        payload = { text };
      } else {
        const rconId = b.rconId;
        const name = typeof b.name === 'string' ? b.name : '';
        const reason = typeof b.reason === 'string' ? b.reason : '';
        if (!Number.isInteger(rconId)) return badRequest(reply, 'rconId', 'Player is required.');
        if (!name) return badRequest(reply, 'name', 'Player is required.');
        if (kind === 'ban') {
          const minutes = b.minutes;
          if (!Number.isInteger(minutes) || minutes < 0) {
            return badRequest(reply, 'minutes', 'Invalid duration.');
          }
          payload = { rconId, name, minutes, reason };
        } else {
          payload = { rconId, name, reason };
        }
      }
      return forward(reply, `/rcon/${kind}`, { method: 'POST', body: payload });
    });
  }

  app.get('/api/log', { preHandler: requireAuth }, async (req, reply) => {
    let limit = Number.parseInt(req.query && req.query.limit, 10);
    if (!Number.isInteger(limit)) limit = 100;
    limit = Math.min(Math.max(limit, 1), 500);
    return forward(reply, `/log?limit=${limit}`);
  });

  for (const section of ['players', 'sessions', 'events', 'tracks', 'builds']) {
    app.get(`/api/history/${section}`, { preHandler: requireAuth }, async (req, reply) => {
      const query = new URL(req.url, 'http://localhost').searchParams;
      const parsed = parseHistoryQuery(section, query);
      if (parsed.error) {
        return fail(
          reply,
          400,
          parsed.error.code || 'bad_request',
          parsed.error.params || {},
          parsed.error.message,
        );
      }
      return forward(reply, parsed.path);
    });
  }

  app.get('/api/items', { preHandler: requireAuth }, async (req, reply) => {
    return forward(reply, '/items');
  });

  app.get('/api/map', { preHandler: requireAuth }, async (req, reply) => {
    return forward(reply, '/map');
  });

  app.get('/api/map/places', { preHandler: requireAuth }, async (req, reply) => {
    return forward(reply, '/map/places');
  });

  app.get('/api/map/image', { preHandler: requireAuth }, async (req, reply) => {
    let r;
    try {
      r = await bridge.raw('/map/image');
    } catch (err) {
      return bridgeFail(reply, err);
    }
    if (r.status === 304) {
      const etag = r.headers.get('etag');
      reply.header('Cache-Control', 'private');
      if (etag) reply.header('ETag', etag);
      return reply.code(304).send();
    }
    if (r.status !== 200) {
      let data = null;
      try {
        data = JSON.parse(r.body.toString('utf8'));
      } catch {
        data = null;
      }
      if (data && typeof data === 'object') {
        if (typeof data.ok !== 'boolean') data.ok = false;
        return reply.code(r.status).send(data);
      }
      if (r.status === 404) return fail(reply, 404, 'no_map', {}, 'No map image available.');
      return fail(reply, r.status >= 400 ? r.status : 502, 'bridge_unreachable', {}, 'Map image unavailable.');
    }
    let etag = r.headers.get('etag');
    if (!etag) etag = `"${crypto.createHash('sha256').update(r.body).digest('hex')}"`;
    reply.header('Cache-Control', 'private');
    reply.header('ETag', etag);
    if (etagMatches(req.headers['if-none-match'], etag)) {
      return reply.code(304).send();
    }
    reply.header('Content-Type', r.headers.get('content-type') || 'image/webp');
    return reply.code(200).send(r.body);
  });

  await app.register(fastifyStatic, {
    root: config.publicDir,
    prefix: '/',
    index: 'index.html',
  });

  return app;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  buildServer(process.env)
    .then(async (app) => {
      const port = Number(process.env.WEB_PORT || process.env.PORT || 8795);
      const host = process.env.WEB_HOST || '127.0.0.1';
      await app.listen({ port, host });
    })
    .catch((err) => {
      process.stderr.write(`Failed to start: ${err.message}\n`);
      process.exit(1);
    });
}
