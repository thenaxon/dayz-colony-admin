export class BridgeError extends Error {
  constructor(message, status = 502, code = 'bridge_unreachable', params = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.params = params;
  }
}

function timeoutError() {
  return new BridgeError('The bridge did not answer in time.', 504, 'bridge_timeout');
}

function unreachableError(message = 'The bridge is not reachable.') {
  return new BridgeError(message, 502, 'bridge_unreachable');
}

export function createBridgeClient({ url, token, timeoutMs = 10000 }) {
  const base = String(url || '').replace(/\/+$/, '');

  async function withResponse(path, { method = 'GET', body, accept = 'application/json' }, consume) {
    if (!base) throw unreachableError('The bridge is not configured.');
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let res;
    try {
      res = await fetch(base + path, {
        method,
        headers: {
          Authorization: `Bearer ${token || ''}`,
          Accept: accept,
          ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
      return await consume(res);
    } catch (err) {
      if (err instanceof BridgeError) throw err;
      if (err && err.name === 'AbortError') throw timeoutError();
      throw unreachableError();
    } finally {
      clearTimeout(timer);
    }
  }

  async function request(path, { method = 'GET', body } = {}) {
    return withResponse(path, { method, body, accept: 'application/json' }, async (res) => {
      const text = await res.text();
      let data;
      try {
        data = text ? JSON.parse(text) : {};
      } catch {
        throw unreachableError('Invalid response from the bridge.');
      }
      if (!res.ok) {
        const payload = data && typeof data === 'object' ? data : {};
        if (typeof payload.ok !== 'boolean') payload.ok = false;
        return { status: res.status, data: payload };
      }
      return { status: res.status, data };
    });
  }

  async function raw(path, { method = 'GET' } = {}) {
    return withResponse(path, { method, accept: '*/*' }, async (res) => {
      const body = Buffer.from(await res.arrayBuffer());
      return {
        status: res.status,
        headers: res.headers,
        body,
      };
    });
  }

  return { request, raw };
}
