import { useQuery } from '@tanstack/react-query'

type SnapshotInfo = {
  prepared_at: string | null
  results_through: string | null
}

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' })

function SnapshotDate({ value }: { value: string }) {
  return <time dateTime={value}>{dateFormat.format(new Date(value))}</time>
}

export function SnapshotDates({ season }: { season: number | null }) {
  const { data, isError } = useQuery({
    queryKey: ['desktop-snapshot', season],
    async queryFn({ signal }): Promise<SnapshotInfo> {
      const query = season === null ? '' : `?season=${season}`
      const response = await fetch(`/api/snapshot${query}`, { signal })
      if (!response.ok) throw new Error('Snapshot dates unavailable.')
      return response.json()
    },
  })

  if (!data) return isError ? <p className="mt-1 text-xs text-ink-dim">Snapshot dates unavailable.</p> : null

  return (
    <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-ink-dim">
      {season !== null && <span>
        {data.results_through
          ? <>Results through <SnapshotDate value={data.results_through} /></>
          : 'No completed result date'}
      </span>}
      <span>{data.prepared_at ? <>Prepared <SnapshotDate value={data.prepared_at} /></> : 'Prepared date unavailable'}</span>
    </p>
  )
}
