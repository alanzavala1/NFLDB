import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import type { DesktopBridge, DesktopState } from '../src/contracts';
import './style.css';

declare global { interface Window { nfldb: DesktopBridge } }

function Desktop() {
  const [state, setState] = useState<DesktopState>();
  useEffect(() => {
    const stop = window.nfldb.subscribe(setState);
    void window.nfldb.state().then(setState);
    return stop;
  }, []);
  if (!state) return <main><p>Opening NFLDB…</p></main>;
  const active = state.accounts.find(account => account.id === state.activeId);
  return <main>
    <header><div className="wordmark">NFLDB<span>DESKTOP</span></div><span className="tag">Connection check</span></header>
    <h1>Connect ChatGPT to NFLDB</h1>
    <p className="intro">Verify account access and run a local data check.</p>
    {state.notice && <p role="status" className="notice">{state.notice}</p>}
    <section aria-labelledby="account-title">
      <div className="section-heading"><h2 id="account-title">ChatGPT account</h2><span className="status">{active?.connected ? 'Connected' : 'Not connected'}</span></div>
      {state.accounts.length > 0 && <label>Connection<select aria-label="Connection" value={state.activeId || ''} disabled={state.accountBusy}
        onChange={event => void window.nfldb.selectAccount(event.target.value)}>
        <option value="" disabled>Choose a connection</option>
        {state.accounts.map(account => <option key={account.id} value={account.id}>{account.label}</option>)}
      </select></label>}
      <p>Eligible AI requests use your ChatGPT plan. You can review access and usage limits in ChatGPT settings.</p>
      <div className="actions">
        <button disabled={state.accountBusy} onClick={() => void window.nfldb.signIn()}>Continue with ChatGPT</button>
        {state.accounts.length > 0 && <button className="secondary" disabled={state.accountBusy} onClick={() => void window.nfldb.signIn(true)}>Add account</button>}
        {state.accountBusy && <button className="secondary" onClick={() => void window.nfldb.cancelSignIn()}>Cancel sign-in</button>}
        {active?.connected && <button className="secondary" disabled={state.accountBusy} onClick={() => void window.nfldb.signOut()}>Sign out</button>}
        <button className="link" onClick={() => void window.nfldb.manageUsage()}>Manage usage ↗</button>
      </div>
      {active?.connected && <div className="model-picker">
        <label>Available models<select aria-label="Available models" disabled={state.modelStatus !== 'ready'} defaultValue="">
          <option value="" disabled>{state.modelStatus === 'loading' ? 'Loading your models…' : state.models.length ? 'Choose a model' : 'No models loaded'}</option>
          {state.models.map(model => <option key={model.slug} value={model.slug}>{model.displayName}</option>)}
        </select></label>
        <p className="small">{active.planEnabled ? 'ChatGPT plan access enabled. Loading this list does not generate an AI response.' : 'Signed in. ChatGPT plan access is not enabled for this connection.'}</p>
        {active.planEnabled && <button className="link" disabled={state.accountBusy || state.modelStatus === 'loading'} onClick={() => void window.nfldb.refreshModels()}>Reload models</button>}
      </div>}
    </section>
    <section aria-labelledby="data-title">
      <div className="section-heading"><h2 id="data-title">Bundled data check</h2><span className="status">{state.fixture ? 'Passed' : 'Ready to test'}</span></div>
      <p>A small synthetic receiving dataset checks local queries and catch rates calculated from total catches and targets. No model request is needed.</p>
      <button className="secondary" disabled={state.fixtureBusy} onClick={() => void window.nfldb.runFixture()}>{state.fixtureBusy ? 'Running check…' : 'Run local data check'}</button>
      {state.fixture && <table><caption>Synthetic receiving fixture</caption><thead><tr><th>Player</th><th>Targets</th><th>Catches</th><th>Yards</th><th>Catch rate</th></tr></thead>
        <tbody>{state.fixture.rows.map(row => <tr key={row.player_id}><td>{row.player_id}</td><td>{row.targets}</td><td>{row.receptions}</td><td>{row.receiving_yards}</td><td>{row.catch_rate_pct}%</td></tr>)}</tbody></table>}
    </section>
    {active?.planEnabled && !state.planAcknowledged && <div className="overlay"><section role="dialog" aria-modal="true" aria-labelledby="welcome-title">
      <h2 id="welcome-title">You're using your ChatGPT plan</h2>
      <p>Eligible AI requests in NFLDB use your ChatGPT allowance. Review access and usage limits in ChatGPT settings.</p>
      <div className="actions"><button onClick={() => void window.nfldb.acknowledgePlan()}>Got it</button><button className="link" onClick={() => void window.nfldb.manageUsage()}>Manage usage ↗</button></div>
    </section></div>}
  </main>;
}
createRoot(document.getElementById('root')!).render(<React.StrictMode><Desktop /></React.StrictMode>);
