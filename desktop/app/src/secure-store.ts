import { randomUUID } from 'node:crypto';
import { mkdir, open, readFile, rename, unlink } from 'node:fs/promises';
import { join } from 'node:path';
import { z } from 'zod';
import { DesktopError } from './errors.js';

const credentialsSchema = z.object({
  accessToken: z.string().min(1), refreshToken: z.string().min(1).optional(),
  idToken: z.string().min(1), expiresAt: z.number().finite().positive(),
  scopes: z.array(z.string()),
}).strict();
const accountSchema = z.object({
  id: z.uuid(), clientId: z.string().min(1).max(256),
  subject: z.string().min(1).optional(), email: z.string().optional(), name: z.string().optional(),
  credentials: credentialsSchema.optional(), planAcknowledged: z.boolean(),
}).strict().refine(account => account.clientId !== 'dynamic_agent_client' && (!account.credentials || !!account.subject));
const vaultSchema = z.object({
  version: z.literal(1), hostId: z.string().regex(/^urn:uuid:[a-f0-9-]{36}$/),
  activeId: z.uuid().nullable(), accounts: z.array(accountSchema).max(30),
}).strict().refine(v => v.activeId === null || v.accounts.some(a => a.id === v.activeId));

export type Credentials = z.infer<typeof credentialsSchema>;
export type Account = z.infer<typeof accountSchema>;
export type Vault = z.infer<typeof vaultSchema>;
export interface Cipher {
  available(): Promise<boolean>;
  encrypt(text: string): Promise<Buffer>;
  decrypt(bytes: Buffer): Promise<{ result: string; shouldReEncrypt: boolean }>;
}

export class SecureStore {
  private value?: Vault;
  private queue: Promise<unknown> = Promise.resolve();
  constructor(private readonly directory: string, private readonly cipher: Cipher) {}

  private async write(value: Vault): Promise<void> {
    const bytes = await this.cipher.encrypt(JSON.stringify(vaultSchema.parse(value)));
    await mkdir(this.directory, { recursive: true, mode: 0o700 });
    const temporary = join(this.directory, `vault-${randomUUID()}.tmp`);
    try {
      const file = await open(temporary, 'wx', 0o600);
      try { await file.writeFile(bytes); await file.sync(); } finally { await file.close(); }
      await rename(temporary, join(this.directory, 'credentials.enc'));
    } finally { await unlink(temporary).catch(() => undefined); }
  }

  private async load(): Promise<Vault> {
    if (this.value) return this.value;
    if (!await this.cipher.available()) {
      throw new DesktopError('secure_storage_unavailable', 'OS-protected credential storage is unavailable.');
    }
    let bytes: Buffer;
    try { bytes = await readFile(join(this.directory, 'credentials.enc')); }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
      const initial: Vault = { version: 1, hostId: `urn:uuid:${randomUUID()}`, activeId: null, accounts: [] };
      await this.write(initial); this.value = initial; return initial;
    }
    try {
      const decrypted = await this.cipher.decrypt(bytes);
      const parsed = vaultSchema.parse(JSON.parse(decrypted.result));
      if (decrypted.shouldReEncrypt) await this.write(parsed);
      this.value = parsed;
      return parsed;
    } catch {
      throw new DesktopError('secure_storage_invalid', 'Saved credentials could not be read. They have been left unchanged.');
    }
  }

  async read(): Promise<Vault> {
    return this.serial(async () => structuredClone(await this.load()));
  }

  async update(change: (value: Vault) => void): Promise<Vault> {
    return this.serial(async () => {
      const next = structuredClone(await this.load());
      change(next);
      const parsed = vaultSchema.parse(next);
      await this.write(parsed); this.value = parsed;
      return structuredClone(parsed);
    });
  }

  private serial<T>(operation: () => Promise<T>): Promise<T> {
    const next = this.queue.then(operation);
    this.queue = next.catch(() => undefined);
    return next;
  }
}
