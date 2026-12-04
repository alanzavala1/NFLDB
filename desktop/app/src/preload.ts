import { contextBridge, ipcRenderer } from 'electron';
import type { DesktopBridge, DesktopState } from './contracts.js';

const bridge: DesktopBridge = {
  state: () => ipcRenderer.invoke('nfldb:state'),
  signIn: (addAccount = false) => ipcRenderer.invoke('nfldb:sign-in', addAccount),
  cancelSignIn: () => ipcRenderer.invoke('nfldb:cancel-sign-in'),
  selectAccount: id => ipcRenderer.invoke('nfldb:select-account', id),
  signOut: () => ipcRenderer.invoke('nfldb:sign-out'),
  acknowledgePlan: () => ipcRenderer.invoke('nfldb:acknowledge-plan'),
  refreshModels: () => ipcRenderer.invoke('nfldb:refresh-models'),
  runFixture: () => ipcRenderer.invoke('nfldb:run-fixture'),
  manageUsage: () => ipcRenderer.invoke('nfldb:manage-usage'),
  research: input => ipcRenderer.invoke('nfldb:research', input),
  cancelResearch: () => ipcRenderer.invoke('nfldb:cancel-research'),
  subscribe: listener => {
    const receive = (_event: Electron.IpcRendererEvent, state: DesktopState) => listener(state);
    ipcRenderer.on('nfldb:state-changed', receive);
    return () => ipcRenderer.removeListener('nfldb:state-changed', receive);
  },
};
contextBridge.exposeInMainWorld('nfldb', bridge);
