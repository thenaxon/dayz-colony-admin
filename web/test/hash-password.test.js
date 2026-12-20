import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const script = fileURLToPath(new URL('../tools/hash-password.mjs', import.meta.url));

function run(args, input) {
  return spawnSync(process.execPath, [script, ...args], {
    input,
    encoding: 'utf8',
  });
}

test('hash-password reads the password from stdin and prints a scrypt hash', () => {
  const result = run([], 'secret-password\n');
  assert.equal(result.status, 0);
  const out = result.stdout.trim();
  assert.match(out, /^scrypt\$[0-9a-f]+\$[0-9a-f]+$/);
  assert.equal(out.includes('secret-password'), false);
});

test('hash-password --env prints an env block with a random session secret', () => {
  const first = run(['--env'], 'secret-password\n');
  assert.equal(first.status, 0);
  const lines = first.stdout.trim().split('\n');
  assert.equal(lines.length, 2);
  assert.match(lines[0], /^ADMIN_PASSWORD_HASH=scrypt\$[0-9a-f]+\$[0-9a-f]+$/);
  assert.match(lines[1], /^SESSION_SECRET=[0-9a-f]{64}$/);
  assert.equal(first.stdout.includes('secret-password'), false);

  const second = run(['--env'], 'secret-password\n');
  assert.equal(second.status, 0);
  const secret1 = lines[1].slice('SESSION_SECRET='.length);
  const secret2 = second.stdout.trim().split('\n')[1].slice('SESSION_SECRET='.length);
  assert.notEqual(secret1, secret2);
});

test('hash-password rejects an empty password', () => {
  const result = run([], '');
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /No password/i);
});
