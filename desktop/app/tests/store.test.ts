import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { test } from 'node:test';
import { SecureStore } from '../src/secure-store.js';
import { storeForTest } from './helpers.js';

test('installation identity survives restart and concurrent updates are serialized', async t => {
  const { store, cipher, directory } = await storeForTest(t);
  const first = await store.read();
  const again = await new SecureStore(directory, cipher).read();
  assert.equal(again.hostId, first.hostId);
  await Promise.all(Array.from({ length: 6 }, (_, index) => store.update(vault => {
    vault.accounts.push({ id: crypto.randomUUID(), clientId: `issued-${index}`, planAcknowledged: false });
  })));
  assert.equal((await store.read()).accounts.length, 6);
  const disk = await readFile(join(directory, 'credentials.enc'));
  assert(!disk.toString('utf8').includes('issued-'));
  assert(!disk.toString('utf8').includes(first.hostId));
});

test('unavailable encryption has no plaintext fallback', async t => {
  const { directory, cipher } = await storeForTest(t);
  const store = new SecureStore(directory, { ...cipher, available: async () => false });
  await assert.rejects(store.read(), /OS-protected/);
  await assert.rejects(readFile(join(directory, 'credentials.enc')), { code: 'ENOENT' });
});

test('corrupt encrypted state is preserved and does not create a new host silently', async t => {
  const { directory, store, cipher } = await storeForTest(t);
  await store.read();
  const invalid = Buffer.from('invalid encrypted bytes');
  await writeFile(join(directory, 'credentials.enc'), invalid);
  await assert.rejects(new SecureStore(directory, cipher).read(), /left unchanged/);
  assert.deepEqual(await readFile(join(directory, 'credentials.enc')), invalid);
});

test('failed encryption during update preserves the previous persisted state', async t => {
  const { directory, store, cipher } = await storeForTest(t);
  const original = await store.read();
  const previous = await readFile(join(directory, 'credentials.enc'));
  const failing = new SecureStore(directory, { ...cipher, encrypt: async () => { throw new Error('key unavailable'); } });
  await assert.rejects(failing.update(vault => { vault.hostId = `urn:uuid:${crypto.randomUUID()}`; }));
  assert.deepEqual(await readFile(join(directory, 'credentials.enc')), previous);
  assert.equal((await new SecureStore(directory, cipher).read()).hostId, original.hostId);
});
