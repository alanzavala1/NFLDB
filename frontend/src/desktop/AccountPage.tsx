import { useEffect, useState } from 'react'
import Nav from '../components/Nav'
import Card from '../components/Card'
import type { DesktopState } from './contracts'
import './environment'

const button = 'rounded-lg border border-surface-line bg-surface-raise px-4 py-2 text-sm font-medium text-ink transition-colors hover:border-ink-dim disabled:cursor-not-allowed disabled:opacity-50'
const select = 'mt-2 w-full rounded-lg border border-surface-line bg-surface-raise px-3 py-2.5 text-sm text-ink focus:outline-none focus:border-indigo-500 disabled:opacity-50'

export default function AccountPage() {
  const [state, setState] = useState<DesktopState>()
  const bridge = window.nfldb
  useEffect(() => {
    if (!bridge) return
    let mounted = true
    const stop = bridge.subscribe(next => { if (mounted) setState(next) })
    void bridge.state().then(next => { if (mounted) setState(next) })
    return () => { mounted = false; stop() }
  }, [bridge])
  const active = state?.accounts.find(account => account.id === state.activeId)

  return <div className="min-h-screen bg-surface-bg">
    <Nav />
    <main className="mx-auto max-w-3xl space-y-5 px-4 py-8 sm:px-6">
      <h1 className="text-2xl font-bold text-ink">Account</h1>
      {!state || !bridge ? <p role="status" className="text-sm text-ink-mid">Loading account…</p> : <>
        {state.notice && <p role="status" className="rounded-lg border border-surface-line bg-surface-card p-4 text-sm text-ink-mid">{state.notice}</p>}
        <Card title="ChatGPT" action={<span className="text-xs font-medium text-ink-mid">{active?.connected ? 'Connected' : 'Not connected'}</span>}>
          <div className="space-y-5 border-t border-surface-line p-4">
            <p className="text-sm leading-relaxed text-ink-mid">Connect your ChatGPT account to use your plan in NFLDB. You can review access and usage limits in ChatGPT settings.</p>
            {state.accounts.length > 0 && <label className="block text-sm font-medium">Connection
              <select className={select} aria-label="Connection" value={state.activeId || ''} disabled={state.accountBusy}
                onChange={event => void bridge.selectAccount(event.target.value)}>
                <option value="" disabled>Choose a connection</option>
                {state.accounts.map(account => <option key={account.id} value={account.id}>{account.label}</option>)}
              </select>
            </label>}
            <div className="flex flex-wrap gap-3">
              <button className={`${button} bg-indigo-500/15 text-indigo-300`} disabled={state.accountBusy} onClick={() => void bridge.signIn()}>{active?.connected ? 'Reconnect ChatGPT' : 'Continue with ChatGPT'}</button>
              {state.accounts.length > 0 && <button className={button} disabled={state.accountBusy} onClick={() => void bridge.signIn(true)}>Add account</button>}
              {state.accountBusy && <button className={button} onClick={() => void bridge.cancelSignIn()}>Cancel sign-in</button>}
              {active?.connected && <button className={button} disabled={state.accountBusy} onClick={() => void bridge.signOut()}>Sign out</button>}
            </div>
            <button className="text-sm text-indigo-400 hover:text-indigo-300" onClick={() => void bridge.manageUsage()}>Manage ChatGPT usage ↗</button>
          </div>
        </Card>
        {active?.connected && <Card title="Available models">
          <div className="space-y-4 border-t border-surface-line p-4">
            <ul className="space-y-2 text-sm text-ink-mid">{state.models.map(model => <li key={model.slug}>{model.displayName}</li>)}</ul>
            <p className="text-sm text-ink-mid">{!active.planEnabled ? 'ChatGPT plan access is not enabled for this connection.' : state.modelStatus === 'loading' ? 'Loading models…' : state.models.length ? 'Available through your ChatGPT plan.' : 'No models loaded.'}</p>
            {active.planEnabled && <button className={button} disabled={state.accountBusy || state.modelStatus === 'loading'} onClick={() => void bridge.refreshModels()}>Reload models</button>}
          </div>
        </Card>}
        {active?.planEnabled && !state.planAcknowledged && <Card title="ChatGPT plan usage">
          <div className="space-y-4 border-t border-surface-line p-4">
            <p className="text-sm text-ink-mid">Eligible AI requests use your ChatGPT allowance. Review your usage limits before continuing.</p>
            <button className={button} onClick={() => void bridge.acknowledgePlan()}>Got it</button>
          </div>
        </Card>}
      </>}
    </main>
  </div>
}
