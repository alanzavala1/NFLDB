import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { z } from 'zod';

const paths = {
  '/api/standings': 'standings',
  '/api/seasons': 'seasons',
  '/api/schedule': 'schedule',
  '/api/snapshot': 'snapshot',
  '/api/team-analytics': 'team_analytics',
  '/api/leaders': 'leaders',
  '/api/wpa-leaders': 'wpa_leaders',
  '/api/power-rankings': 'power_rankings',
  '/api/search': 'search',
} as const;
type GameQuery =
  | { endpoint: 'game' | 'lineup' | 'ratings'; game_id: string }
  | { endpoint: 'player_chart'; game_id: string; player_id: string };
type SeasonEndpoint = typeof paths[keyof typeof paths];
const teamSections = {
  roster: 'team_roster',
  'depth-chart': 'team_depth_chart',
  injuries: 'team_injuries',
  splits: 'team_splits',
} as const;
type TeamRoute = { endpoint: 'team' | typeof teamSections[keyof typeof teamSections]; team: string };
const playerSections = {
  comparables: 'player_comparables',
  splits: 'player_splits',
  'def-splits': 'defensive_splits',
  'receiving-splits': 'receiving_splits',
  'passing-splits': 'passing_splits',
} as const;
type PlayerRoute = { endpoint: 'player' | typeof playerSections[keyof typeof playerSections]; player_id: string };
type Query = GameQuery
  | (PlayerRoute & { n: number })
  | { endpoint: 'search'; term: string }
  | { endpoint: Exclude<SeasonEndpoint, 'search'>; season: number | null; week: number | null }
  | (TeamRoute & { season: number | null; week: number | null });

const gamePath = /^\/api\/games\/([a-zA-Z0-9_-]{1,128})(?:\/(lineup|ratings)|\/players\/([a-zA-Z0-9_-]{1,128})\/chart)?$/;
const teamPath = /^\/api\/teams\/([a-zA-Z0-9_-]{1,16})(?:\/(roster|depth-chart|injuries|splits))?$/;
const playerPath = /^\/api\/players\/([a-zA-Z0-9_-]{1,128})(?:\/(comparables|splits|def-splits|receiving-splits|passing-splits))?$/;

function gameRoute(path: string): GameQuery | undefined {
  const match = gamePath.exec(path);
  if (!match) return undefined;
  const [, game_id, section, player_id] = match;
  if (player_id) return { endpoint: 'player_chart', game_id, player_id };
  const endpoint = section === 'lineup' || section === 'ratings' ? section : 'game';
  return { endpoint, game_id };
}

function teamRoute(path: string): TeamRoute | undefined {
  const match = teamPath.exec(path);
  if (!match) return undefined;
  const [, team, section] = match;
  return { endpoint: section ? teamSections[section as keyof typeof teamSections] : 'team', team };
}

function playerRoute(path: string): PlayerRoute | undefined {
  const match = playerPath.exec(path);
  if (!match) return undefined;
  const [, player_id, section] = match;
  return { endpoint: section ? playerSections[section as keyof typeof playerSections] : 'player', player_id };
}

function optionalInteger(url: URL, parameter: string): number | null | undefined {
  const raw = url.searchParams.getAll(parameter).at(-1)?.trim();
  if (raw === undefined) return null;
  const value = Number(raw);
  return /^[+-]?\d+$/.test(raw) && Number.isSafeInteger(value) ? value : undefined;
}

// The worker validates each response against its shared Python schema.
const dataSchema = z.union([z.array(z.unknown()), z.record(z.string(), z.unknown())]);
type Reply = { data: z.infer<typeof dataSchema> } | { error: string; detail?: string };

const replySchema = z.union([
  z.object({ id: z.number().int(), data: dataSchema }),
  z.object({ id: z.number().int().optional(), error: z.string(), detail: z.string().optional() }),
]);

const unavailable = { error: 'runtime_failed' };

export class LocalData {
  private worker?: ChildProcessWithoutNullStreams;
  private sequence = 0;
  private readonly pending = new Map<number, (result: Reply) => void>();

  constructor(private readonly bundle: string, private readonly snapshot: string) {}

  close(result: Reply = unavailable) {
    const worker = this.worker;
    this.worker = undefined;
    worker?.kill();
    for (const finish of this.pending.values()) finish(result);
  }

  private start() {
    const executable = join(this.bundle, process.platform === 'win32' ? 'nfldb-standings.exe' : 'nfldb-standings');
    const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
      ['SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'LANG'].includes(key.toUpperCase())));
    const worker = spawn(executable, [this.snapshot], { env, shell: false, windowsHide: true });
    this.worker = worker;
    const failed = () => { if (this.worker === worker) this.close(); };
    worker.on('error', failed);
    worker.on('close', failed);
    worker.stdin.on('error', failed);
    worker.stderr.resume();
    createInterface({ input: worker.stdout }).on('line', line => {
      if (this.worker !== worker) return;
      try {
        const result = replySchema.parse(JSON.parse(line));
        if (result.id === undefined) this.close(result);
        else this.pending.get(result.id)?.(result);
      } catch { failed(); }
    });
    return worker;
  }

  private read(query: Query, signal: AbortSignal): Promise<Reply> {
    if (signal.aborted || this.pending.size >= 16) return Promise.resolve(unavailable);
    const worker = this.worker ?? this.start();
    const id = ++this.sequence;
    return new Promise(resolve => {
      const abort = () => resolve(unavailable);
      const timer = setTimeout(() => this.close(), 30_000);
      const finish = (reply: Reply) => {
        clearTimeout(timer);
        signal.removeEventListener('abort', abort);
        this.pending.delete(id);
        resolve(reply);
      };
      this.pending.set(id, finish);
      signal.addEventListener('abort', abort, { once: true });
      worker.stdin.write(JSON.stringify({ id, ...query }) + '\n');
    });
  }

  async serve(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const endpoint = Object.hasOwn(paths, url.pathname) ? paths[url.pathname as keyof typeof paths] : undefined;
    const game = gameRoute(url.pathname);
    const team = teamRoute(url.pathname);
    const player = playerRoute(url.pathname);
    const route = game ?? team ?? player ?? (endpoint ? { endpoint } : null);
    if (!route || request.method !== 'GET' || url.protocol !== 'nfldb:' ||
        url.host !== 'app' || url.username || url.password) {
      return Response.json({ detail: 'This desktop request is not supported.' }, { status: 403 });
    }
    let query: Query;
    if ('game_id' in route) {
      query = route;
    } else if ('player_id' in route) {
      const n = route.endpoint === 'player_comparables' ? optionalInteger(url, 'n') : null;
      if (n === undefined || (n !== null && (n < 1 || n > 20))) {
        return Response.json({ detail: 'Enter a comparables limit from 1 to 20.' }, { status: 422 });
      }
      query = { ...route, n: n ?? 8 };
    } else if (route.endpoint === 'search') {
      const term = url.searchParams.getAll('q').at(-1);
      if (!term) return Response.json({ detail: 'Enter a player or team to search.' }, { status: 422 });
      query = { endpoint: 'search', term };
    } else {
      const season = route.endpoint === 'seasons' ? null : optionalInteger(url, 'season');
      if (season === undefined) {
        return Response.json({ detail: 'Enter a valid season.' }, { status: 422 });
      }
      const week = route.endpoint === 'team_depth_chart' || route.endpoint === 'team_injuries' ||
        route.endpoint === 'power_rankings' ? optionalInteger(url, 'week') : null;
      if (week === undefined || (route.endpoint === 'power_rankings' && week !== null && (week < 1 || week > 22))) {
        return Response.json({ detail: 'Enter a valid week.' }, { status: 422 });
      }
      query = 'team' in route ? { ...route, season, week } : { endpoint: route.endpoint, season, week };
    }
    const result = await this.read(query, request.signal);
    if ('error' in result) {
      if (result.error === 'game_not_found' && game) {
        return Response.json({ detail: `Game ${game.game_id} not found` }, { status: 404 });
      }
      if (result.error === 'player_not_found' && game?.endpoint === 'player_chart') {
        return Response.json({ detail: `Player ${game.player_id} not found for game ${game.game_id}` }, { status: 404 });
      }
      if (result.error === 'player_not_found' && player?.endpoint === 'player') {
        return Response.json({ detail: `Player ${player.player_id} not found` }, { status: 404 });
      }
      if (result.error === 'team_data_not_found' && team && result.detail) {
        return Response.json({ detail: result.detail }, { status: 404 });
      }
      const messages: Record<string, string> = {
        snapshot_missing: `Place a verified NFLDB release in ${this.snapshot} and try again.`,
        snapshot_invalid: `The local NFLDB release could not be read or verified. Close NFLDB and replace ${this.snapshot} with a verified release.`,
        data_unavailable: result.detail ?? 'This view is unavailable in the installed snapshot.',
        runtime_failed: 'The local data runtime could not finish. Please try again.',
      };
      return Response.json({ detail: messages[result.error] ?? messages.runtime_failed }, { status: 503 });
    }
    return Response.json(result.data, { headers: { 'Cache-Control': 'no-store' } });
  }
}
