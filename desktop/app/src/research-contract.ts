import { z } from 'zod';

const id = z.string().regex(/^[a-zA-Z0-9_-]{1,64}$/);
const count = z.number().int().min(0).max(10_000_000);
const evidence = z.object({
  id: z.string().regex(/^[a-f0-9]{64}$/), sourceId: z.string().regex(/^[a-f0-9]{64}$/),
  source: z.literal('synthetic receiving fixture'), query: z.string().max(4000),
  rows: z.array(z.object({ player_id: z.string().max(80), targets: count,
    receptions: count, receiving_yards: z.number().int(), catch_rate_pct: z.number().finite() }).strict()).length(2),
}).strict();
export const researchInput = z.object({
  question: z.string().trim().min(1).max(4000), model: z.string().min(1).max(256), sessionId: z.uuid().optional(),
}).strict();
export const researchResult = z.object({
  runId: id, sessionId: id, text: z.string().min(1).max(8000), evidence: z.array(evidence).max(4),
  modelCalls: count.min(1).max(3), toolCalls: count.max(2),
  usage: z.object({ inputTokens: count, outputTokens: count, totalTokens: count }).strict().nullable(),
}).strict();
export const workerMessage = z.discriminatedUnion('type', [
  z.object({ type: z.literal('ready'), protocol: z.literal(1) }).strict(),
  z.object({ type: z.literal('token_request'), runId: id, requestId: id }).strict(),
  z.object({ type: z.literal('progress'), runId: id, stage: z.enum(['model', 'tool']) }).strict(),
  researchResult.extend({ type: z.literal('result') }),
  z.object({ type: z.literal('failed'), runId: id, code: z.enum([
    'cancelled', 'time_limit', 'plan_limit', 'reconnect', 'provider_failed', 'provider_incomplete',
    'output_limit', 'stream_interrupted', 'unsupported_output', 'session_expired', 'session_limit',
    'session_changed', 'context_limit', 'call_limit', 'invalid_tool_call', 'empty_answer',
    'token_unavailable', 'runtime_error', 'run_busy',
  ]) }).strict(),
]);

export type ResearchInput = z.infer<typeof researchInput>;
export type ResearchResult = z.infer<typeof researchResult>;
export type ResearchReply = { ok: true; result: ResearchResult } | { ok: false; error: { code: string; message: string } };
