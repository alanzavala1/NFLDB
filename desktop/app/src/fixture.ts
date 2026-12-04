import { spawn } from 'node:child_process';
import { resolve } from 'node:path';
import { z } from 'zod';
import { DesktopError } from './errors.js';
import type { FixtureView } from './contracts.js';
import { runtimeEnvironment } from './runtime-env.js';

const resultSchema = z.object({
  status: z.literal('ok'), frozen: z.literal(true), fixture_unchanged: z.literal(true),
  rows: z.array(z.object({ player_id: z.string(), targets: z.number().int(), receptions: z.number().int(),
    receiving_yards: z.number().int(), catch_rate_pct: z.number().finite() }).strict()).length(2),
});

export function runFixture(bundle: string, signal: AbortSignal): Promise<FixtureView> {
  const executable = resolve(bundle, process.platform === 'win32' ? 'nfldb-runtime-check.exe' : 'nfldb-runtime-check');
  return new Promise((yes, no) => {
    const child = spawn(executable, ['--case', 'aggregate'], {
      shell: false, windowsHide: true, env: runtimeEnvironment(bundle), stdio: ['ignore', 'pipe', 'ignore'],
      signal, timeout: 60_000,
    });
    let stdout = '', ended = false;
    const fail = () => {
      if (!ended) { ended = true; child.kill(); no(new DesktopError('runtime_failed', 'The bundled data check could not finish.')); }
    };
    child.on('error', fail);
    child.stdout.setEncoding('utf8').on('data', (chunk: string) => {
      stdout += chunk;
      if (stdout.length > 100_000) fail();
    });
    child.on('close', code => {
      if (ended) return;
      if (code !== 0 || signal.aborted) { fail(); return; }
      try { const result = resultSchema.parse(JSON.parse(stdout)); ended = true;
        yes({ source: 'synthetic receiving fixture', rows: result.rows });
      } catch { fail(); }
    });
  });
}
