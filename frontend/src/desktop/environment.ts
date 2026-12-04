export const isDesktop = import.meta.env.MODE === 'desktop'

export function shareableUrl() {
  return isDesktop
    ? new URL(window.location.hash.slice(1) || '/', 'https://nfl-db.cloud.run').href
    : window.location.href
}
