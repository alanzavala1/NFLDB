/* eslint-disable react-refresh/only-export-components -- app entry point; fast-refresh component-export rules don't apply here */
import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, HashRouter, Navigate, Routes, Route, Outlet } from 'react-router-dom'
import { LiveScoresProvider } from './features/live-scores/LiveScoresProvider'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import './index.css'
import { isDesktop } from './desktop/environment'
import { installSnapshotImageFallbacks } from './desktop/imageFallbacks'

// Code-split each route so the homepage doesn't ship 1000+ lines of
// PlayerPage / TeamPage code that the user may never visit. Each importer is
// kept in `routeImporters` so we can *prefetch* the chunks during idle time
// (below) — that turns first navigation to a page from "wait for a JS chunk"
// into "instant", which is the main source of perceived nav slowness. The
// chart pages (Game/Team/Player) also pull the large Recharts chunk, so
// warming them up front is the biggest single win.
const routeImporters = {
  scores:    () => import('./features/scores/ScoresPage'),
  game:      () => import('./features/games/GamePage'),
  team:      () => import('./features/teams/TeamPage'),
  player:    () => import('./features/players/PlayerPage'),
  leaders:   () => import('./features/leaders/LeadersPage'),
  standings: () => import('./features/standings/StandingsPage'),
  splits:    () => import('./features/splits/SplitsPage'),
}

const ScoresPage    = lazy(routeImporters.scores)
const GamePage      = lazy(routeImporters.game)
const TeamPage      = lazy(routeImporters.team)
const PlayerPage    = lazy(routeImporters.player)
const LeadersPage   = lazy(routeImporters.leaders)
const StandingsPage = lazy(routeImporters.standings)
const SplitsPage    = lazy(routeImporters.splits)
const AskPage       = import.meta.env.MODE === 'desktop' ? null : lazy(() => import('./pages/AskPage'))
const AccountPage   = import.meta.env.MODE === 'desktop' ? lazy(() => import('./desktop/AccountPage')) : null
const Router = isDesktop ? HashRouter : BrowserRouter

// After the initial page is interactive, quietly warm the other route chunks
// during idle time. requestIdleCallback yields to anything more important, so
// this never competes with the visible page; it just means that by the time
// the user clicks through, the code is already loaded. Failures are ignored
// (a prefetch that loses a race is harmless — the lazy() will fetch on demand).
function prefetchRoutes() {
  const warm = () => { for (const load of Object.values(routeImporters)) load().catch(() => {}) }
  const ric = (window as unknown as { requestIdleCallback?: (cb: () => void) => void }).requestIdleCallback
  if (ric) ric(warm)
  else setTimeout(warm, 1500)
}

// Past seasons are immutable, so cache them aggressively.
// Current season can mutate but only on a weekly cadence, so 5 minutes
// is a safe staleness window for the in-flight tab.
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60 * 1000,         // 5 min — refetch if data older than this
      gcTime:    30 * 60 * 1000,        // 30 min — keep in cache after unmount
      refetchOnWindowFocus: false,      // stats don't change while tab is open
      retry: 1,
      // In Electron these reads use a verified local snapshot.
      networkMode: isDesktop ? 'always' : 'online',
    },
  },
})

function RouteLoading() {
  // Minimal skeleton — keeps the visual area reserved while the chunk loads.
  return (
    <div className="min-h-screen bg-surface-bg flex items-center justify-center">
      <div className="text-ink-dim text-sm">Loading…</div>
    </div>
  )
}

prefetchRoutes()
if (isDesktop) installSnapshotImageFallbacks()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <Router>
        <Suspense fallback={<RouteLoading />}>
          <Routes>
            <Route path="/teams/:teamAbbrev"  element={<TeamPage />} />
            <Route element={<LiveScoresProvider><Outlet /></LiveScoresProvider>}>
              <Route path="/"              element={<ScoresPage />} />
              <Route path="/games/:gameId" element={<GamePage />} />
            </Route>
            <Route path="/players/:playerId"  element={<PlayerPage />} />
            <Route path="/leaders"            element={<LeadersPage />} />
            <Route path="/standings"          element={<StandingsPage />} />
            <Route path="/splits"             element={<SplitsPage />} />
            <Route path="/ask"                element={AskPage ? <AskPage /> : <Navigate to="/" replace />} />
            {AccountPage && <Route path="/settings" element={<AccountPage />} />}
          </Routes>
        </Suspense>
      </Router>
    </QueryClientProvider>
  </StrictMode>,
)
