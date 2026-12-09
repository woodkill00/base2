import fs from 'node:fs';
import path from 'node:path';

export function withVerifiedPreview(config, lane, directory, temp) {
  const ports = new Map([['workspace', 4187], ['media', 4188]]);
  const port = ports.get(lane);
  if (!port || !temp || !directory || !/^[a-z0-9_./-]+$/i.test(directory)
      || fs.realpathSync(directory) !== directory
      || !directory.startsWith(fs.realpathSync(temp) + path.sep)
      || !fs.statSync(path.join(directory, 'index.html')).isFile()) {
    throw new Error('unverified-shadow-preview-directory');
  }
  const original = config.webServer;
  const expected = 'VITE_SITE_PROFILE=base2-obsidian npm run build && npm exec vite preview -- --host 127.0.0.1 --port '
    + port + ' --strictPort';
  if (!original || original.command !== expected || original.reuseExistingServer !== false
      || original.url !== 'http://127.0.0.1:' + port || config.use?.baseURL !== original.url
      || config.updateSnapshots !== 'none' || config.retries !== 0
      || Object.keys(original.env ?? {}).length !== 2
      || original.env.VITE_LAYOUT109_PREVIEW !== 'true'
      || original.env.VITE_VOLCANO110_PREVIEW !== 'true') {
    throw new Error('shadow-config-no-longer-matches-official-inputs');
  }
  return {
    ...config,
    webServer: {
      ...original,
      command: 'VITE_SITE_PROFILE=base2-obsidian npm exec vite preview -- --outDir '
        + directory + ' --host 127.0.0.1 --port ' + port + ' --strictPort',
    },
  };
}
