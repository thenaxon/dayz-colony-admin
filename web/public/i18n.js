const SUPPORTED = ['en', 'de'];
const STORAGE_KEY = 'lang';

let dictionaries = { en: {}, de: {} };
let currentLang = 'en';
const listeners = new Set();

function normalizeLang(value) {
  if (typeof value !== 'string') return '';
  const v = value.trim().toLowerCase();
  if (v === 'auto') return 'auto';
  if (v.startsWith('en')) return 'en';
  if (v.startsWith('de')) return 'de';
  return '';
}

function browserLanguage() {
  if (typeof navigator === 'undefined') return 'en';
  const raw = navigator.language || (Array.isArray(navigator.languages) ? navigator.languages[0] : '');
  return normalizeLang(raw) === 'de' ? 'de' : 'en';
}

export function resolveLanguage(defaultLang = 'auto', storage = globalThis.localStorage, navLang) {
  let saved = '';
  try {
    if (storage && typeof storage.getItem === 'function') saved = normalizeLang(storage.getItem(STORAGE_KEY));
  } catch {
    saved = '';
  }
  if (saved === 'en' || saved === 'de') return saved;
  if (saved === 'auto') return browserLanguage();
  const def = normalizeLang(defaultLang);
  if (def === 'en' || def === 'de') return def;
  if (def === 'auto') {
    if (navLang !== undefined) {
      const n = normalizeLang(navLang);
      return n === 'de' ? 'de' : 'en';
    }
    return browserLanguage();
  }
  return 'en';
}

function hasKeyIn(lang, key) {
  const dict = dictionaries[lang];
  return !!dict && Object.prototype.hasOwnProperty.call(dict, key);
}

function hasKeyAny(key) {
  return hasKeyIn(currentLang, key) || hasKeyIn('en', key);
}

function pluralCategory(count) {
  try {
    return new Intl.PluralRules(currentLang).select(count);
  } catch {
    return count === 1 ? 'one' : 'other';
  }
}

function interpolate(template, params) {
  if (!params || typeof params !== 'object') return template;
  return template.replace(/\{([A-Za-z0-9_]+)\}/g, (match, name) => {
    if (!Object.prototype.hasOwnProperty.call(params, name)) return '';
    const value = params[name];
    if (value === null || value === undefined) return '';
    if (typeof value === 'number' && Number.isFinite(value)) {
      try {
        return new Intl.NumberFormat(currentLang).format(value);
      } catch {
        return String(value);
      }
    }
    return String(value);
  });
}

function lookup(key) {
  if (hasKeyIn(currentLang, key)) return dictionaries[currentLang][key];
  if (currentLang !== 'en' && hasKeyIn('en', key)) return dictionaries.en[key];
  return null;
}

export function setDictionaries(dicts) {
  dictionaries = {
    en: dicts && dicts.en && typeof dicts.en === 'object' ? dicts.en : {},
    de: dicts && dicts.de && typeof dicts.de === 'object' ? dicts.de : {},
  };
}

export function hasTranslation(key, lang = currentLang) {
  if (hasKeyIn(lang, key)) return true;
  return lang !== 'en' && hasKeyIn('en', key);
}

export function t(key, params = {}, fallback) {
  let value = null;
  const count =
    params && typeof params === 'object'
      ? typeof params.count === 'number'
        ? params.count
        : typeof params.n === 'number'
          ? params.n
          : null
      : null;
  if (count !== null) {
    const category = pluralCategory(count);
    const candidates = [`${key}_${category}`, `${key}_${category === 'one' ? 'other' : 'one'}`, `${key}_other`, `${key}_one`];
    for (const candidate of candidates) {
      value = lookup(candidate);
      if (value !== null) break;
    }
  }
  if (value === null) value = lookup(key);
  if (value === null) return fallback !== undefined ? fallback : key;
  return interpolate(String(value), params);
}

export function translateResult(payload, fallback = '') {
  if (!payload || typeof payload !== 'object') return fallback;
  const params = payload.params && typeof payload.params === 'object' ? { ...payload.params } : {};
  if (typeof payload.code === 'string' && payload.code) {
    let key = `code.${payload.code}`;
    if (payload.code === 'banned' && Number(params.minutes) === 0 && hasKeyAny(`code.banned_permanent`)) {
      key = 'code.banned_permanent';
    }
    if (hasKeyAny(key)) return t(key, params);
  }
  if (typeof payload.message === 'string' && payload.message) return payload.message;
  if (typeof payload.text === 'string' && payload.text) return payload.text;
  return fallback;
}

export function baseObjectType(type) {
  if (typeof type !== 'string') return '';
  const trimmed = type.trim();
  if (!trimmed) return '';
  const underscore = trimmed.indexOf('_');
  if (underscore <= 0) return trimmed;
  const head = trimmed.slice(0, underscore);
  if (head === 'Land' || head === 'Static') return trimmed;
  return head;
}

export function objectLabel(type, fallback = '') {
  if (typeof type === 'string' && type.trim()) {
    const full = type.trim();
    const candidates = [full, baseObjectType(full)];
    for (const candidate of candidates) {
      if (!candidate) continue;
      const key = `object.${candidate}`;
      if (hasKeyAny(key)) return t(key);
    }
    return baseObjectType(full);
  }
  return fallback || '';
}

export function getLanguage() {
  return currentLang;
}

export function getLocale() {
  return currentLang;
}

export function formatNumber(value, options) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '–';
  try {
    return new Intl.NumberFormat(currentLang, options).format(value);
  } catch {
    return String(value);
  }
}

export function formatDateTime(value, options) {
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) return typeof value === 'string' ? value : '–';
  const opts = options || { dateStyle: 'short', timeStyle: 'medium' };
  try {
    return new Intl.DateTimeFormat(currentLang, opts).format(d);
  } catch {
    return d.toISOString();
  }
}

export function applyDocumentLanguage() {
  if (typeof document !== 'undefined' && document.documentElement) {
    document.documentElement.lang = currentLang;
  }
}

export function applyStatic(root) {
  if (typeof document === 'undefined') return;
  const scope = root || document;
  for (const el of scope.querySelectorAll('[data-i18n]')) {
    const key = el.getAttribute('data-i18n');
    if (key) el.textContent = t(key);
  }
  for (const el of scope.querySelectorAll('[data-i18n-placeholder]')) {
    const key = el.getAttribute('data-i18n-placeholder');
    if (key) el.setAttribute('placeholder', t(key));
  }
  for (const el of scope.querySelectorAll('[data-i18n-aria-label]')) {
    const key = el.getAttribute('data-i18n-aria-label');
    if (key) el.setAttribute('aria-label', t(key));
  }
  for (const el of scope.querySelectorAll('[data-i18n-title]')) {
    const key = el.getAttribute('data-i18n-title');
    if (key) el.setAttribute('title', t(key));
  }
}

export function onLanguageChange(fn) {
  if (typeof fn !== 'function') return () => {};
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function setLanguage(lang, { storage = globalThis.localStorage } = {}) {
  const next = normalizeLang(lang);
  if (next !== 'en' && next !== 'de') return currentLang;
  currentLang = next;
  try {
    if (storage && typeof storage.setItem === 'function') storage.setItem(STORAGE_KEY, currentLang);
  } catch {
    // Storage may be unavailable in private mode.
  }
  applyDocumentLanguage();
  applyStatic();
  for (const fn of [...listeners]) {
    try {
      fn(currentLang);
    } catch {
      // Keep the other listeners running.
    }
  }
  return currentLang;
}

export async function initI18n({
  defaultLang = 'auto',
  fetchImpl = globalThis.fetch,
  storage = globalThis.localStorage,
  navLang,
} = {}) {
  if (typeof fetchImpl === 'function') {
    const load = async (lang) => {
      try {
        const res = await fetchImpl(`/i18n/${lang}.json`, { credentials: 'same-origin' });
        if (!res.ok) return {};
        const data = await res.json();
        return data && typeof data === 'object' ? data : {};
      } catch {
        return {};
      }
    };
    const [en, de] = await Promise.all([load('en'), load('de')]);
    setDictionaries({ en, de });
  }
  currentLang = resolveLanguage(defaultLang, storage, navLang);
  applyDocumentLanguage();
  applyStatic();
  return currentLang;
}

export { SUPPORTED, STORAGE_KEY };
