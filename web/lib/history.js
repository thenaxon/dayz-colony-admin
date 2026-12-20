const UID_RE = /^[A-Za-z0-9_=-]{1,64}$/;
const INT_RE = /^\d+$/;
const MAX_RANGE = 7 * 86400;
const MAX_LIMIT = 500;

export const EVENT_KINDS = [
  'connect',
  'disconnect',
  'unconscious',
  'conscious',
  'death',
  'kill',
  'hit_player',
  'hit_infected',
  'hit_other',
  'build',
  'unbuild',
  'other',
];

function badRequest(field, message) {
  return { error: { code: 'bad_request', params: { field }, message } };
}

function parseSeconds(value, field) {
  if (typeof value !== 'string' || !INT_RE.test(value)) {
    return badRequest(field, `Invalid ${field}.`);
  }
  const n = Number(value);
  if (!Number.isSafeInteger(n)) return badRequest(field, `Invalid ${field}.`);
  return { value: n };
}

function parseUid(value) {
  if (typeof value !== 'string' || !UID_RE.test(value)) {
    return badRequest('uid', 'Invalid player ID.');
  }
  return { value };
}

function parseEvents(params) {
  const out = new URLSearchParams();
  const keys = new Set([...params.keys()]);
  for (const key of keys) {
    if (!['from', 'to', 'uid', 'kinds', 'limit', 'before'].includes(key)) {
      return badRequest(key, 'Unknown parameter.');
    }
    if (params.getAll(key).length > 1) return badRequest(key, 'Parameter given more than once.');
  }

  let from = null;
  let to = null;
  if (params.has('from')) {
    const r = parseSeconds(params.get('from'), 'from');
    if (r.error) return r;
    from = r.value;
    out.set('from', String(from));
  }
  if (params.has('to')) {
    const r = parseSeconds(params.get('to'), 'to');
    if (r.error) return r;
    to = r.value;
    out.set('to', String(to));
  }
  if (from !== null && to !== null && from > to) return badRequest('from', 'Invalid time range.');

  if (params.has('uid')) {
    const r = parseUid(params.get('uid'));
    if (r.error) return r;
    out.set('uid', r.value);
  }
  if (params.has('kinds')) {
    const raw = params.get('kinds');
    if (!raw) return badRequest('kinds', 'Event types missing.');
    const parts = raw.split(',');
    if (parts.length > EVENT_KINDS.length) return badRequest('kinds', 'Invalid event types.');
    for (const kind of parts) {
      if (!EVENT_KINDS.includes(kind)) return badRequest('kinds', 'Invalid event type.');
    }
    out.set('kinds', parts.join(','));
  }
  if (params.has('limit')) {
    const raw = params.get('limit');
    if (!INT_RE.test(raw || '')) return badRequest('limit', 'Invalid count.');
    const limit = Number(raw);
    if (!Number.isSafeInteger(limit) || limit < 1 || limit > MAX_LIMIT) {
      return badRequest('limit', `Count must be between 1 and ${MAX_LIMIT}.`);
    }
    out.set('limit', String(limit));
  }
  if (params.has('before')) {
    const r = parseSeconds(params.get('before'), 'before');
    if (r.error) return r;
    out.set('before', String(r.value));
  }
  const qs = out.toString();
  return { path: `/history/events${qs ? `?${qs}` : ''}` };
}

function parseTracks(params) {
  const keys = new Set([...params.keys()]);
  for (const key of keys) {
    if (!['from', 'to', 'uid'].includes(key)) return badRequest(key, 'Unknown parameter.');
  }
  if (!params.has('from') || !params.has('to')) {
    return badRequest(params.has('from') ? 'to' : 'from', 'Time range missing.');
  }
  const fromR = parseSeconds(params.get('from'), 'from');
  if (fromR.error) return fromR;
  const toR = parseSeconds(params.get('to'), 'to');
  if (toR.error) return toR;
  if (fromR.value > toR.value) return badRequest('from', 'Invalid time range.');
  if (toR.value - fromR.value > MAX_RANGE) {
    return badRequest('to', 'Time range must be at most 7 days.');
  }
  const uids = params.getAll('uid');
  if (uids.length > 50) return badRequest('uid', 'Too many players selected.');
  const cleanUids = [];
  for (const uid of uids) {
    const r = parseUid(uid);
    if (r.error) return r;
    if (!cleanUids.includes(r.value)) cleanUids.push(r.value);
  }
  const out = new URLSearchParams();
  out.set('from', String(fromR.value));
  out.set('to', String(toR.value));
  for (const uid of cleanUids) out.append('uid', uid);
  return { path: `/history/tracks?${out.toString()}` };
}

export function parseHistoryQuery(endpoint, params) {
  if (!params) return badRequest('query', 'Parameters missing.');
  if (endpoint === 'players') return { path: '/history/players' };
  if (endpoint === 'builds') return { path: '/history/builds' };
  if (endpoint === 'sessions') {
    if (!params.has('uid')) return badRequest('uid', 'Player ID missing.');
    if (params.getAll('uid').length > 1) return badRequest('uid', 'Parameter given more than once.');
    for (const key of new Set([...params.keys()])) {
      if (key !== 'uid') return badRequest(key, 'Unknown parameter.');
    }
    const r = parseUid(params.get('uid'));
    if (r.error) return r;
    return { path: `/history/sessions?uid=${encodeURIComponent(r.value)}` };
  }
  if (endpoint === 'events') return parseEvents(params);
  if (endpoint === 'tracks') return parseTracks(params);
  return badRequest('section', 'Unknown history section.');
}
