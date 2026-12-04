import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import { test } from 'node:test';
import type { ChildProcessWithoutNullStreams } from 'node:child_process';
import { ResearchWorker } from '../src/research-worker.js';
import { runtimeEnvironment } from '../src/runtime-env.js';

function childFixture() {
  const events = new EventEmitter();
  const fixture = Object.assign(events, { stdin: new PassThrough(), stdout: new PassThrough(),
    stderr: new PassThrough(), killed: false,
    kill() { this.killed = true; events.emit('exit', null); return true; } });
  const commands: Record<string, unknown>[] = [];
  fixture.stdin.on('data', bytes => commands.push(JSON.parse(bytes.toString())));
  const send = (value: object) => fixture.stdout.write(JSON.stringify(value) + '\n');
  const launch = () => { queueMicrotask(() => send({ type: 'ready', protocol: 1 })); return fixture as unknown as ChildProcessWithoutNullStreams; };
  return { fixture, commands, send, launch };
}

async function until(predicate: () => boolean) {
  for (let i = 0; i < 100; i++) { if (predicate()) return; await new Promise(resolve => setTimeout(resolve, 2)); }
  throw new Error('Expected protocol event was not observed');
}

function result(runId: unknown, sessionId: unknown) {
  return { type: 'result', runId, sessionId, text: 'Fixture answer', evidence: [], modelCalls: 1, toolCalls: 0, usage: null };
}

test('tokens use the private run-correlated pipe, not arguments, environment or public results', async () => {
  const child = childFixture();
  const worker = new ResearchWorker('fixture-bundle', async () => 'fixture-secret-token', child.launch);
  const completion = worker.run({ model: 'fixture-model', question: 'Fixture question' });
  await until(() => child.commands.length === 1);
  const command = child.commands[0];
  child.send({ type: 'token_request', runId: command.runId, requestId: 'request-1' });
  await until(() => child.commands.length === 2);
  assert.deepEqual(child.commands[1], { type: 'token', runId: command.runId, requestId: 'request-1', accessToken: 'fixture-secret-token' });
  child.send(result(command.runId, command.sessionId));
  const publicResult = await completion;
  assert(!JSON.stringify(publicResult).includes('fixture-secret-token'));
  assert.equal(command.newSession, true);
  worker.cancel(); assert(child.fixture.killed);
});

test('a cancelled run never receives a token that finishes renewal afterward', async () => {
  const child = childFixture(); let finish!: (token: string) => void;
  const token = new Promise<string>(resolve => { finish = resolve; });
  const worker = new ResearchWorker('fixture', () => token, child.launch);
  const completion = worker.run({ model: 'fixture', question: 'Question' });
  const cancelled = assert.rejects(completion, /cancelled/);
  await until(() => child.commands.length === 1);
  child.send({ type: 'token_request', runId: child.commands[0].runId, requestId: 'request-1' });
  worker.cancel(); finish('late-fixture-token'); await cancelled;
  await new Promise(resolve => setTimeout(resolve, 5));
  assert.equal(child.commands.length, 1);
  assert(child.fixture.killed);
});

test('a different run cannot obtain a grant', async () => {
  const child = childFixture(); let grants = 0;
  const worker = new ResearchWorker('fixture', async () => { grants++; return 'fixture'; }, child.launch);
  const completion = worker.run({ model: 'fixture', question: 'Question' });
  const rejected = assert.rejects(completion);
  await until(() => child.commands.length === 1);
  child.send({ type: 'token_request', runId: 'different-run', requestId: 'request-1' });
  await rejected; assert.equal(grants, 0); assert(child.fixture.killed);
});

test('duplicate token requests and oversized output terminate the worker', async () => {
  for (const fault of ['duplicate', 'oversized']) {
    const child = childFixture();
    const worker = new ResearchWorker('fixture', async () => 'fixture', child.launch);
    const completion = worker.run({ model: 'fixture', question: 'Question' });
    const rejected = assert.rejects(completion);
    await until(() => child.commands.length === 1);
    const request = { type: 'token_request', runId: child.commands[0].runId, requestId: 'request-1' };
    if (fault === 'duplicate') { child.send(request); child.send(request); }
    else child.fixture.stdout.write('x'.repeat(65_537));
    await rejected; assert(child.fixture.killed);
  }
});

test('only one run is active and a follow-up retains its explicit session ID', async () => {
  const child = childFixture();
  const worker = new ResearchWorker('fixture', async () => 'fixture', child.launch);
  const first = worker.run({ model: 'fixture', question: 'Question' });
  await assert.rejects(worker.run({ model: 'fixture', question: 'Other question' }), /current research/);
  await until(() => child.commands.length === 1);
  child.send(result(child.commands[0].runId, child.commands[0].sessionId));
  const completed = await first;
  const followup = worker.run({ model: 'fixture', question: 'Follow-up', sessionId: completed.sessionId });
  await until(() => child.commands.length === 2);
  assert.equal(child.commands[1].newSession, false);
  assert.equal(child.commands[1].sessionId, completed.sessionId);
  child.send(result(child.commands[1].runId, child.commands[1].sessionId));
  await followup; worker.cancel();
});

test('model process environment excludes account and tracing secrets', () => {
  const environment = runtimeEnvironment('fixture-bundle');
  assert.equal(environment.OPENAI_API_KEY, undefined);
  assert.equal(environment.ACCESS_TOKEN, undefined);
  assert.equal(environment.LANGSMITH_API_KEY, undefined);
  assert.equal(environment.LANGSMITH_TRACING, 'false');
  assert.equal(environment.PATH, '');
});
