import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { withVerifiedPreview } from './preview-config.mjs';

const base = (port) => ({
  updateSnapshots: 'none', retries: 0,
  globalSetup: './readonly', testDir: './e2e/invariant',
  projects: [{ name: 'compact' }],
  use: { baseURL: 'http://127.0.0.1:' + port },
  webServer: {
    url: 'http://127.0.0.1:' + port, reuseExistingServer: false,
    env: { VITE_LAYOUT109_PREVIEW: 'true', VITE_VOLCANO110_PREVIEW: 'true' },
    command: 'VITE_SITE_PROFILE=base2-obsidian npm run build && npm exec vite preview -- --host 127.0.0.1 --port ' + port + ' --strictPort',
  },
});
async function scratch(t) {
  const root = await mkdtemp(path.join(tmpdir(), 'frontend-reuse-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const dist = path.join(root, 'dist');
  await mkdir(dist);
  await writeFile(path.join(dist, 'index.html'), '<html/>');
  return [root, dist];
}
test('same test graph, snapshots and projects; unique preview ports without rebuild', async (t) => {
  const [root, dist] = await scratch(t);
  for (const [lane, port] of [['workspace', 4187], ['media', 4188]]) {
    const original = base(port);
    const expected = structuredClone(original);
    const result = withVerifiedPreview(original, lane, dist, root);
    assert.equal(result.webServer.command.includes('npm run build'), false);
    assert.equal(result.webServer.command.includes('--strictPort'), true);
    assert.equal(result.webServer.command.includes(String(port)), true);
    assert.deepEqual(original, expected);
    assert.deepEqual({ ...result, webServer: expected.webServer }, expected);
  }
});
test('reject drift in profile, snapshots, official commands or suspect export path', async (t) => {
  const [root, dist] = await scratch(t);
  for (const mutate of [
    c => c.updateSnapshots = 'all', c => c.retries = 1,
    c => c.webServer.command += ' --extra',
    c => c.webServer.reuseExistingServer = true,
    c => c.webServer.env.VITE_VOLCANO110_PREVIEW = 'false',
    c => c.webServer.env.VITE_EXTRA = 'true',
    c => c.use.baseURL = 'http://127.0.0.1:4188',
  ]) {
    const c = base(4187);
    mutate(c);
    assert.throws(() => withVerifiedPreview(c, 'workspace', dist, root),
      /shadow-config-no-longer-matches-official-inputs/);
  }
  assert.throws(() => withVerifiedPreview(base(4187), 'workspace', dist, dist),
    /unverified-shadow-preview-directory/);
});
