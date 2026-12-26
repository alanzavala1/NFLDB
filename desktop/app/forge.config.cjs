const { existsSync } = require('node:fs');
const { resolve, join } = require('node:path');

const standings = resolve('../runtime/dist/nfldb-standings');
module.exports = {
  packagerConfig: {
    asar: true,
    extraResource: [standings],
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
    },
  },
};
