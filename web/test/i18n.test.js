import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {
  setDictionaries,
  setLanguage,
  t,
  translateResult,
  resolveLanguage,
  baseObjectType,
  objectLabel,
  getLanguage,
  formatNumber,
} from '../public/i18n.js';

const readJson = (name) => JSON.parse(fs.readFileSync(new URL(`../public/i18n/${name}.json`, import.meta.url), 'utf8'));
const en = readJson('en');
const de = readJson('de');
setDictionaries({ en, de });
setLanguage('en', { storage: null });

test('translation dictionaries have the same non-empty keys', () => {
  const enKeys = Object.keys(en).sort();
  const deKeys = Object.keys(de).sort();
  assert.deepEqual(deKeys, enKeys);
  for (const key of enKeys) {
    assert.equal(typeof en[key], 'string');
    assert.equal(typeof de[key], 'string');
    assert.ok(en[key].trim().length > 0, `empty English value for ${key}`);
    assert.ok(de[key].trim().length > 0, `empty German value for ${key}`);
  }
});

test('static HTML translation keys exist in both dictionaries', () => {
  const html = fs.readFileSync(new URL('../public/index.html', import.meta.url), 'utf8');
  const attrRe = /data-i18n(?:-(?:placeholder|aria-label|title))?="([^"]+)"/g;
  let count = 0;
  for (const match of html.matchAll(attrRe)) {
    count += 1;
    assert.ok(Object.prototype.hasOwnProperty.call(en, match[1]), `missing English key ${match[1]}`);
    assert.ok(Object.prototype.hasOwnProperty.call(de, match[1]), `missing German key ${match[1]}`);
  }
  assert.ok(count > 50);
  assert.match(html, /data-i18n-placeholder=/);
  assert.match(html, /data-i18n-aria-label=/);
  assert.match(html, /data-i18n-title=/);
});

const fill = (template, params) =>
  template.replace(/\{([A-Za-z0-9_]+)\}/g, (match, name) => String(params[name]));

test('t interpolates params and selects plural forms', () => {
  assert.equal(t('login.submit'), en['login.submit']);
  assert.equal(t('logbook.visits', { count: 1 }), fill(en['logbook.visits_one'], { count: 1 }));
  assert.equal(t('logbook.visits', { count: 3 }), fill(en['logbook.visits_other'], { count: 3 }));
  assert.equal(t('code.kicked', { name: 'Alice' }), fill(en['code.kicked'], { name: 'Alice' }));
  assert.equal(t('unknown.key', {}, 'fallback'), 'fallback');
  setLanguage('de', { storage: null });
  assert.equal(t('login.submit'), de['login.submit']);
  assert.equal(t('logbook.visits', { count: 1 }), fill(de['logbook.visits_one'], { count: 1 }));
  assert.equal(t('logbook.visits', { count: 3 }), fill(de['logbook.visits_other'], { count: 3 }));
  assert.equal(t('code.kicked', { name: 'Alice' }), fill(de['code.kicked'], { name: 'Alice' }));
  assert.equal(
    translateResult({ code: 'banned', params: { name: 'Alice', minutes: 0 }, message: 'fallback' }),
    fill(de['code.banned_permanent'], { name: 'Alice' }),
  );
  assert.equal(
    translateResult({ code: 'banned', params: { name: 'Alice', minutes: 30 }, message: 'fallback' }),
    fill(de['code.banned'], { name: 'Alice', minutes: 30 }),
  );
  setLanguage('en', { storage: null });
  assert.equal(
    translateResult({ code: 'banned', params: { name: 'Alice', minutes: 0 }, message: 'fallback' }),
    fill(en['code.banned_permanent'], { name: 'Alice' }),
  );
  assert.equal(
    translateResult({ code: 'banned', params: { name: 'Alice', minutes: 30 }, message: 'fallback' }),
    fill(en['code.banned'], { name: 'Alice', minutes: 30 }),
  );
});

test('translateResult uses code and params, falls back to message', () => {
  assert.equal(
    translateResult({ ok: false, code: 'player_not_found', params: {}, message: 'Player not found.' }),
    en['code.player_not_found'],
  );
  setLanguage('de', { storage: null });
  assert.equal(
    translateResult({ ok: false, code: 'player_not_found', params: {}, message: 'Player not found.' }),
    de['code.player_not_found'],
  );
  assert.equal(
    translateResult({ ok: false, code: 'unknown_code', params: {}, message: 'Fallback text.' }),
    'Fallback text.',
  );
  assert.equal(translateResult({ ok: true, message: 'Only message.' }), 'Only message.');
  setLanguage('en', { storage: null });
});

test('language resolution follows storage, default, browser and English fallback', () => {
  const storage = (value) => ({
    getItem: () => value,
    setItem: () => {},
  });
  assert.equal(resolveLanguage('de', storage('en'), 'de-DE'), 'en');
  assert.equal(resolveLanguage('de', storage(null), 'en-US'), 'de');
  assert.equal(resolveLanguage('auto', storage(null), 'de-DE'), 'de');
  assert.equal(resolveLanguage('auto', storage(null), 'de'), 'de');
  assert.equal(resolveLanguage('auto', storage(null), 'fr-FR'), 'en');
  assert.equal(resolveLanguage('fr', storage(null), 'de-DE'), 'en');
  assert.equal(getLanguage(), 'en');
});

test('building class names use the base type for variants', () => {
  assert.equal(baseObjectType('MediumTent_Orange'), 'MediumTent');
  assert.equal(baseObjectType('Barrel_ColorBase'), 'Barrel');
  setLanguage('de', { storage: null });
  assert.equal(objectLabel('MediumTent_Orange'), de['object.MediumTent']);
  assert.equal(objectLabel('Barrel_ColorBase'), de['object.Barrel']);
  assert.equal(objectLabel('Fence'), de['object.Fence']);
  setLanguage('en', { storage: null });
  assert.equal(objectLabel('MediumTent_Orange'), en['object.MediumTent']);
  assert.equal(objectLabel('Barrel_ColorBase'), en['object.Barrel']);
  assert.equal(formatNumber(1234567), new Intl.NumberFormat('en').format(1234567));
});
