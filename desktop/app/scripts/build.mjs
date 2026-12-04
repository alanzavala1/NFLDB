import { build } from 'esbuild';

await Promise.all([
  build({ entryPoints: ['src/main.ts'], outfile: 'dist/main.mjs', bundle: true,
    platform: 'node', format: 'esm', target: 'node24', packages: 'external' }),
  build({ entryPoints: ['src/preload.ts'], outfile: 'dist/preload.cjs', bundle: true,
    platform: 'node', format: 'cjs', target: 'node24', external: ['electron'] }),
]);
