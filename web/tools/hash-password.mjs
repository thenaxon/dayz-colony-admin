#!/usr/bin/env node
import crypto from 'node:crypto';
import { hashPassword } from '../lib/auth.js';

const args = process.argv.slice(2);
const unknown = args.filter((arg) => arg !== '--env');
if (unknown.length) {
  process.stderr.write('Usage: node tools/hash-password.mjs [--env] < password\n');
  process.exit(1);
}
const envMode = args.includes('--env');

let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  input += chunk;
});
process.stdin.on('end', async () => {
  const password = input.replace(/\r?\n$/, '');
  if (!password) {
    process.stderr.write('No password on stdin.\n');
    process.exit(1);
  }
  const hash = await hashPassword(password);
  if (envMode) {
    const secret = crypto.randomBytes(32).toString('hex');
    process.stdout.write(`ADMIN_PASSWORD_HASH=${hash}\nSESSION_SECRET=${secret}\n`);
  } else {
    process.stdout.write(hash + '\n');
  }
});
