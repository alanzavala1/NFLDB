import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { isDesktop } from '../../desktop/environment'
import { useOnline } from '../../utils/useOnline'
import type { LiveGameOut, Scoreboard } from '../../types'
import { liveScoreboardQueryOptions } from './queries'
import { EMPTY_GAMES, LiveScoresContext } from './context'

function indexGames(board: Scoreboard): Record<string, LiveGameOut> {
  if (isDesktop && board.source !== 'live') return EMPTY_GAMES
  return Object.fromEntries(board.games.flatMap(game => game.game_id ? [[game.game_id, game] as const] : []))
}

export function LiveScoresProvider({ children }: { children: ReactNode }) {
  const online = useOnline()
  const query = useQuery({ ...liveScoreboardQueryOptions(), select: indexGames, enabled: !isDesktop || online })
  // Live data enhances the ordinary schedule. Errors preserve cached scores;
  // an initial failure leaves schedule cards usable until the paced recovery.
  const games = isDesktop && (!online || query.isError) ? EMPTY_GAMES : query.data ?? EMPTY_GAMES
  return <LiveScoresContext.Provider value={games}>{children}</LiveScoresContext.Provider>
}
