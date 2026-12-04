import { join } from 'node:path';

export function runtimeEnvironment(bundle: string): NodeJS.ProcessEnv {
  const environment = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    ['SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'LANG'].includes(key.toUpperCase())));
  return { ...environment, PATH: '', PYTHONHOME: join(bundle, 'no-development-python'),
    PYTHONPATH: join(bundle, 'no-development-path'), WREN_HOME: join(bundle, 'no-user-settings'),
    LANGSMITH_TRACING: 'false', LANGCHAIN_TRACING_V2: 'false' };
}
