export type AccountView = {
  id: string; label: string; email?: string; connected: boolean; planEnabled: boolean;
};
export type ModelView = { slug: string; displayName: string };
export type FixtureView = {
  source: 'synthetic receiving fixture';
  rows: { player_id: string; targets: number; receptions: number;
    receiving_yards: number; catch_rate_pct: number }[];
};
export type DesktopState = {
  accounts: AccountView[]; activeId: string | null; accountBusy: boolean;
  models: ModelView[]; modelStatus: 'idle' | 'loading' | 'ready' | 'error';
  fixture: FixtureView | null; fixtureBusy: boolean;
  planAcknowledged: boolean; notice?: string;
};
export type DesktopBridge = {
  state(): Promise<DesktopState>;
  signIn(addAccount?: boolean): Promise<void>;
  cancelSignIn(): Promise<void>;
  selectAccount(id: string): Promise<void>;
  signOut(): Promise<void>;
  acknowledgePlan(): Promise<void>;
  refreshModels(): Promise<void>;
  runFixture(): Promise<void>;
  manageUsage(): Promise<void>;
  subscribe(listener: (state: DesktopState) => void): () => void;
};

declare global { interface Window { nfldb?: DesktopBridge } }
