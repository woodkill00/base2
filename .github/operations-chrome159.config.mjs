// Dedicated reference set for the one protected Chrome 159 frontend case.
import { fileURLToPath } from 'node:url';
import base from '../react-app/playwright.operations-release.config.mjs';

const root = fileURLToPath(new URL('../react-app/', import.meta.url));
const project = base.projects.filter(({ name }) => name === 'chromium-high-contrast');
if (project.length !== 1) throw new Error('Operations high-contrast project inventory changed');

export default {
  ...base,
  testDir: root + 'e2e/operations',
  globalSetup: root + 'e2e/reference-readonly.mjs',
  projects: project,
  reporter: 'line',
  snapshotPathTemplate: '{snapshotDir}/{arg}{-projectName}{-snapshotSuffix}{ext}',
  snapshotDir: fileURLToPath(new URL('./visual-references/operations-chrome159/', import.meta.url)),
  webServer: { ...base.webServer, cwd: root },
};
