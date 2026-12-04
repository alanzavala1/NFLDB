export const SITE_URL = 'https://nfl-db.cloud.run';

const reads = [
  /^\/api\/(?:health|seasons|schedule|games|team-analytics|leaders|wpa-leaders|standings|search|power-rankings|gaps|live\/scoreboard)$/,
  /^\/api\/games\/[^/]+(?:\/(?:ratings|lineup|players\/[^/]+\/chart))?$/,
  /^\/api\/players\/[^/]+(?:\/(?:comparables|splits|def-splits|receiving-splits|passing-splits))?$/,
  /^\/api\/teams\/[^/]+(?:\/(?:roster|depth-chart|splits|injuries))?$/,
];

export function apiTarget(request: string, method: string): string | null {
  try {
    const url = new URL(request);
    if (method !== 'GET' || url.protocol !== 'nfldb:' || url.host !== 'app' || url.username || url.password
      || url.pathname.includes('%') || !reads.some(pattern => pattern.test(url.pathname))) return null;
    return new URL(url.pathname + url.search, SITE_URL).href;
  } catch { return null; }
}

export async function serveApi(request: Request, fetcher: (input: string, init?: RequestInit) => Promise<Response>): Promise<Response> {
  const target = apiTarget(request.url, request.method);
  if (!target) return Response.json({ detail: 'This desktop request is not supported.' }, { status: 403 });
  try {
    const response = await fetcher(target, { method: 'GET', headers: { Accept: 'application/json' },
      credentials: 'omit', redirect: 'error', signal: AbortSignal.any([request.signal, AbortSignal.timeout(30_000)]) });
    return new Response(response.body, { status: response.status,
      headers: { 'Content-Type': response.headers.get('Content-Type') || 'application/json' } });
  } catch {
    return Response.json({ detail: 'Could not reach NFLDB. Check your internet connection and try again.' }, { status: 502 });
  }
}

export function externalLink(request: string): string | null {
  try {
    const url = new URL(request);
    return url.protocol === 'https:' && url.hostname === 'www.youtube.com' && url.pathname === '/results'
      && !url.username && !url.password && !url.port ? url.href : null;
  } catch { return null; }
}
