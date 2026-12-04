import { _electron } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';
import { resolve, dirname } from 'node:path';
import assert from 'node:assert/strict';
import { expect } from '@playwright/test';

// Deliberately separate from ordinary tests/CI: this consumes the user's plan allowance.
if (process.env.NFLDB_RUN_SUBSCRIPTION_TEST !== '1' || !process.env.NFLDB_PACKAGED_APP) {
  throw new Error('Set NFLDB_RUN_SUBSCRIPTION_TEST=1 and NFLDB_PACKAGED_APP. Close NFLDB first and keep paid extra usage disabled in ChatGPT settings.');
}
const application = await _electron.launch({ executablePath: resolve(process.env.NFLDB_PACKAGED_APP) });
try {
  const page = await application.firstWindow();
  let eligible;
  await expect.poll(async () => {
    eligible = await page.evaluate(async () => {
      const state = await window.nfldb.state();
      return { active: !!state.accounts.find(account => account.id === state.activeId && account.planEnabled),
        acknowledged: state.planAcknowledged, model: state.models[0]?.slug, modelStatus: state.modelStatus, notice: state.notice };
    });
    return eligible.modelStatus;
  }, { timeout: 45_000 }).toMatch(/^(ready|error)$/);
  assert.equal(eligible.modelStatus, 'ready', eligible.notice || 'Account models could not be loaded.');
  assert(eligible.active && eligible.acknowledged && eligible.model, 'Connect and confirm ChatGPT plan access in NFLDB first.');
  const first = await page.evaluate(async ({ model }) => window.nfldb.research({ model,
    question: "Using the synthetic receiving fixture, what was receiver-a's catch rate? Include the total catches and targets and show the calculation." }), eligible);
  assert(first.ok, first.error?.message || 'First request failed');
  assert(first.result.toolCalls >= 1 && first.result.evidence.length >= 1, 'No executed data evidence');
  assert.match(first.result.text, /20\s*%/);
  const row = first.result.evidence[0].rows.find(item => item.player_id === 'receiver-a');
  assert.equal(row.receptions, 2); assert.equal(row.targets, 10); assert.equal(row.catch_rate_pct, 20);
  const followup = await page.evaluate(async ({ model, sessionId }) => window.nfldb.research({ model, sessionId,
    question: 'And how many receiving yards did he have?' }), { model: eligible.model, sessionId: first.result.sessionId });
  assert(followup.ok, followup.error?.message || 'Follow-up failed');
  assert.match(followup.result.text, /\b40\b/);
  assert.equal(followup.result.sessionId, first.result.sessionId);
  const report = { status: 'passed', model: eligible.model, source: 'synthetic receiving fixture',
    first: first.result, followup: followup.result };
  const path = resolve('test-results/subscription-proof.json');
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, JSON.stringify(report, null, 2) + '\n');
  console.log(JSON.stringify(report, null, 2));
} finally { await application.close(); }
