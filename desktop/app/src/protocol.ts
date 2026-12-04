import { isAbsolute, relative, resolve } from 'node:path';

export const APP_URL = 'nfldb://app/';
export const CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'none'; object-src 'none'; base-uri 'none'; frame-src 'none'; frame-ancestors 'none'; form-action 'none'";

export function rendererFile(root: string, request: string, method: string): string | null {
  try {
    const url = new URL(request);
    if (method !== 'GET' || url.protocol !== 'nfldb:' || url.host !== 'app' || url.username || url.password) return null;
    const path = decodeURIComponent(url.pathname);
    if (path.includes('\0')) return null;
    const file = resolve(root, `.${path === '/' ? '/index.html' : path}`);
    const within = relative(root, file);
    return within.startsWith('..') || isAbsolute(within) ? null : file;
  } catch { return null; }
}

export function trustedDocument(url: string, sameContents: boolean, mainFrame: boolean): boolean {
  return sameContents && mainFrame && url === APP_URL;
}
