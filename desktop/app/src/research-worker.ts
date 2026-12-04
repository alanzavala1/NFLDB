import { spawn, type ChildProcessWithoutNullStreams, type SpawnOptionsWithoutStdio } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { DesktopError } from './errors.js';
import { researchInput, workerMessage, type ResearchInput, type ResearchResult } from './research-contract.js';
import { runtimeEnvironment } from './runtime-env.js';

type Pending = { runId: string; sessionId: string; model: string; tokenRequests: Set<string>; events: number;
  resolve: (result: ResearchResult) => void; reject: (error: DesktopError) => void; timer: NodeJS.Timeout };
type Launch = (file: string, args: string[], options: SpawnOptionsWithoutStdio) => ChildProcessWithoutNullStreams;

function workerError(code: string): DesktopError {
  const messages: Record<string, string> = {
    plan_limit: 'ChatGPT plan usage is unavailable or limited. Review usage in ChatGPT settings.',
    reconnect: 'Reconnect your ChatGPT account to continue.',
    cancelled: 'Research cancelled.',
    session_expired: 'This temporary research session ended. Start a new conversation.',
    session_changed: 'The session model or source changed. Start a new conversation.',
    context_limit: 'This connection test reached its conversation limit.',
    call_limit: 'This connection test reached its model or tool call limit.',
    time_limit: 'The research request timed out.',
  };
  return new DesktopError(code, messages[code] || 'The research request could not finish.');
}

export class ResearchWorker {
  private child?: ChildProcessWithoutNullStreams;
  private ready?: Promise<void>;
  private rejectReady?: (error: DesktopError) => void;
  private startupTimer?: NodeJS.Timeout;
  private active?: Pending;
  private buffer = '';
  constructor(private readonly bundle: string,
    private readonly token: (run: { runId: string; sessionId: string; model: string }) => Promise<string>,
    private readonly launch: Launch = spawn) {}

  async run(value: ResearchInput): Promise<ResearchResult> {
    const input = researchInput.parse(value);
    if (this.active) throw new DesktopError('run_busy', 'Finish or cancel the current research request first.');
    const runId = randomUUID(), sessionId = input.sessionId || randomUUID();
    let resolve!: Pending['resolve'], reject!: Pending['reject'];
    const result = new Promise<ResearchResult>((yes, no) => { resolve = yes; reject = no; });
    void result.catch(() => undefined);
    const pending: Pending = { runId, sessionId, model: input.model, resolve, reject,
      tokenRequests: new Set(), events: 0,
      timer: setTimeout(() => this.stop(workerError('time_limit')), 110_000) };
    this.active = pending;
    try {
      await this.start();
      if (this.active !== pending) return await result;
      this.send({ type: 'run', runId, sessionId, newSession: !input.sessionId, model: input.model, question: input.question });
    } catch { if (this.active === pending) this.stop(workerError('runtime_error')); }
    return result;
  }

  cancel(): void { this.stop(workerError('cancelled')); }

  private start(): Promise<void> {
    if (this.ready) return this.ready;
    this.ready = new Promise<void>((yes, no) => {
      this.rejectReady = no;
      let child: ChildProcessWithoutNullStreams;
      try {
        child = this.launch(resolve(this.bundle, process.platform === 'win32' ? 'nfldb-runtime-check.exe' : 'nfldb-runtime-check'),
          ['--bridge'], { shell: false, windowsHide: true, env: runtimeEnvironment(this.bundle), stdio: 'pipe' });
      } catch { no(workerError('runtime_error')); return; }
      this.child = child;
      let ready = false;
      this.startupTimer = setTimeout(() => this.stop(workerError('runtime_error')), 15_000);
      child.stderr.resume(); // Never relay provider stderr or tracebacks to the page/log.
      child.on('error', () => { if (this.child === child) this.stop(workerError('runtime_error')); });
      child.on('exit', () => { if (this.child === child) this.stop(workerError('runtime_error')); });
      child.stdin.on('error', () => { if (this.child === child) this.stop(workerError('runtime_error')); });
      child.stdout.setEncoding('utf8').on('data', (chunk: string) => {
        if (this.child !== child) return;
        this.buffer += chunk;
        while (this.buffer.includes('\n')) {
          const end = this.buffer.indexOf('\n'), line = this.buffer.slice(0, end);
          this.buffer = this.buffer.slice(end + 1);
          if (Buffer.byteLength(line) > 65_536) { this.stop(workerError('runtime_error')); return; }
          try {
            const message = workerMessage.parse(JSON.parse(line));
            if (message.type === 'ready') {
              if (ready) throw new Error('Duplicate readiness');
              ready = true; clearTimeout(this.startupTimer); yes();
            } else {
              if (!ready) throw new Error('Worker is not ready');
              void this.receive(message, child);
            }
          } catch { this.stop(workerError('runtime_error')); return; }
          if (this.child !== child) return;
        }
        if (Buffer.byteLength(this.buffer) > 65_536) this.stop(workerError('runtime_error'));
      });
    });
    return this.ready;
  }

  private async receive(message: Exclude<ReturnType<typeof workerMessage.parse>, { type: 'ready' }>, child: ChildProcessWithoutNullStreams) {
    const pending = this.active;
    if (!pending || message.runId !== pending.runId || ++pending.events > 64) { this.stop(workerError('runtime_error')); return; }
    if (message.type === 'token_request') {
      if (pending.tokenRequests.has(message.requestId) || pending.tokenRequests.size >= 3) { this.stop(workerError('runtime_error')); return; }
      pending.tokenRequests.add(message.requestId);
      try {
        const token = await this.token({ runId: pending.runId, sessionId: pending.sessionId, model: pending.model });
        if (this.active !== pending || this.child !== child) return;
        if (!token || token.length > 32_768) throw new Error('Invalid token grant');
        this.send({ type: 'token', runId: pending.runId, requestId: message.requestId, accessToken: token });
      } catch { if (this.active === pending) this.stop(workerError('reconnect')); }
    } else if (message.type === 'result') {
      if (message.sessionId !== pending.sessionId) { this.stop(workerError('runtime_error')); return; }
      clearTimeout(pending.timer); this.active = undefined;
      const { type: _type, ...result } = message;
      pending.resolve(result);
    } else if (message.type === 'failed') {
      clearTimeout(pending.timer); this.active = undefined;
      pending.reject(workerError(message.code));
    }
  }

  private send(message: object) {
    if (!this.child || this.child.killed) throw workerError('runtime_error');
    this.child.stdin.write(JSON.stringify(message) + '\n');
  }

  private stop(error: DesktopError) {
    const child = this.child, pending = this.active;
    this.child = undefined; this.active = undefined; this.buffer = '';
    clearTimeout(this.startupTimer);
    if (pending) { clearTimeout(pending.timer); pending.reject(error); }
    this.rejectReady?.(error); this.rejectReady = undefined; this.ready = undefined;
    child?.kill();
  }
}
