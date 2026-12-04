import { randomBytes, createCipheriv, createDecipheriv } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { isAbsolute, join, relative } from 'node:path';
import assert from 'node:assert/strict';
import type { TestContext } from 'node:test';
import { SecureStore, type Cipher } from '../src/secure-store.js';

export async function storeForTest(test: TestContext) {
  const directory = await mkdtemp(join(tmpdir(), 'nfldb-account-test-'));
  test.after(async () => {
    const within = relative(tmpdir(), directory);
    assert(within.startsWith('nfldb-account-test-') && !isAbsolute(within) && !within.startsWith('..'));
    await rm(directory, { recursive: true, force: true });
  });
  const key = randomBytes(32);
  const cipher: Cipher = {
    available: async () => true,
    encrypt: async text => {
      const iv = randomBytes(12), encryptor = createCipheriv('aes-256-gcm', key, iv);
      const body = Buffer.concat([encryptor.update(text, 'utf8'), encryptor.final()]);
      return Buffer.concat([iv, encryptor.getAuthTag(), body]);
    },
    decrypt: async bytes => {
      const decryptor = createDecipheriv('aes-256-gcm', key, bytes.subarray(0, 12));
      decryptor.setAuthTag(bytes.subarray(12, 28));
      return { result: Buffer.concat([decryptor.update(bytes.subarray(28)), decryptor.final()]).toString('utf8'), shouldReEncrypt: false };
    },
  };
  return { directory, cipher, store: new SecureStore(directory, cipher) };
}
