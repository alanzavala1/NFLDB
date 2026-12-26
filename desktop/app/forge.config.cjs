const { existsSync } = require('node:fs');
const { resolve, join } = require('node:path');
const { execFileSync } = require('node:child_process');

const standings = resolve('../runtime/dist/nfldb-standings');
module.exports = {
  packagerConfig: {
    asar: true,
    extraResource: [resolve(process.env.NFLDB_DESKTOP_RUNTIME || '../runtime/dist/nfldb-runtime-check'), standings],
    ignore: [/^\/src($|\/)/, /^\/renderer($|\/)/, /^\/tests($|\/)/, /^\/test-results($|\/)/, /^\/out($|\/)/],
  },
  makers: [{ name: '@electron-forge/maker-zip', platforms: ['win32', 'darwin'] }],
  hooks: {
    prePackage: async (_config, platform, arch) => {
      if (platform !== process.platform || arch !== process.arch) {
        throw new Error('Build the desktop app and its Python runtime on the target OS and architecture.');
      }
      if (!existsSync(join(standings, platform === 'win32' ? 'nfldb-standings.exe' : 'nfldb-standings'))) {
        throw new Error('Build the standings runtime with PyInstaller and standings.spec.');
      }
      const bundle = resolve(process.env.NFLDB_DESKTOP_RUNTIME || '../runtime/dist/nfldb-runtime-check');
      const executable = join(bundle, process.platform === 'win32' ? 'nfldb-runtime-check.exe' : 'nfldb-runtime-check');
      if (!existsSync(executable)) {
        throw new Error('Supply the verified runtime folder with NFLDB_DESKTOP_RUNTIME.');
      }
      const report = JSON.parse(execFileSync(executable, ['--case', 'aggregate'], {
        timeout: 60000, windowsHide: true, encoding: 'utf8', maxBuffer: 100000,
      }));
      const architecture = { AMD64: 'x64', x86_64: 'x64', aarch64: 'arm64' }[report.architecture] || report.architecture;
      if (report.status !== 'ok' || !report.frozen || report.platform !== platform || architecture !== arch || !report.fixture_unchanged) {
        throw new Error('Runtime bundle does not match this desktop target.');
      }
    },
  },
};
