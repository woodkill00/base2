import { expect, test, type Page } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';

const origin = 'http://127.0.0.1:58426';
const site = 'synthetic-wizard-pilot';
const token = 'a'.repeat(40);
const attemptId = '8c0a5b14-1f75-49f0-966d-1901f742bf05';
const forbiddenHostname = 'untrusted.example';
const forbiddenOperatorEndpoint = 'https://127.0.0.1:49612/private-preview';
const headers = {
  'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; " +
    "base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
  'Cache-Control': 'no-store',
  'Referrer-Policy': 'no-referrer',
  'X-Content-Type-Options': 'nosniff',
};
const routePath = `/site-owner/v1/${site}/wizard/attempts`;
const assetRoot = resolve(__dirname, '../../build/wizard');
const types = new Map([
  ['/', ['index.html', 'text/html']],
  ['/wizard.js', ['wizard.js', 'text/javascript']],
  ['/wizard.css', ['wizard.css', 'text/css']],
]);
const enabled = process.env.BASE2_WIZARD_PORTAL_UI_FIXTURE === '1';
test.skip(!enabled, 'requires the standalone local Wizard bundle; no real ledger or provider is used');

async function fixture(page: Page, scenario: 'generated' | 'stale' | 'denied') {
  const requested: string[] = [];
  const escaped: string[] = [];
  let loggedForbiddenValue = false;
  page.on('console', message => {
    const text = message.text();
    if (text.includes(forbiddenHostname) || text.includes(forbiddenOperatorEndpoint)) loggedForbiddenValue = true;
  });
  await page.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) {
      escaped.push(url.origin);
      return route.abort('blockedbyclient');
    }
    const asset = types.get(url.pathname);
    if (asset) return route.fulfill({ body: await readFile(resolve(assetRoot, asset[0])), contentType: asset[1], headers });
    if (url.pathname === '/wizard-config.json') return route.fulfill({ json: { siteId: site } });
    if (request.headers().authorization !== `Bearer ${token}` || request.headers()['x-tenant-id'] !== site) {
      return route.fulfill({ status: 404, json: { detail: 'not_found' } });
    }
    requested.push(`${request.method()} ${url.pathname}`);
    const receipt = (status: string, revision: number) => ({ attemptId, status, revision });
    if (url.pathname === routePath && request.method() === 'POST') {
      return route.fulfill({ status: 201, json: receipt('queued', 1) });
    }
    if (url.pathname === `${routePath}/${attemptId}/cancel` && request.method() === 'POST' && scenario === 'stale') {
      return route.fulfill({ status: 409, json: { detail: 'synthetic-sensitive-server-text' } });
    }
    if (url.pathname === `${routePath}/${attemptId}` && request.method() === 'GET') {
      if (scenario === 'denied') return route.fulfill({ status: 404, json: { detail: 'not_found' } });
      if (scenario === 'stale') return route.fulfill({ json: { ...receipt('generating', 2), previewReady: true } });
      return route.fulfill({
        json: { ...receipt('generated', 3), previewReady: true, previewUrl: `https://${forbiddenHostname}/elsewhere`,
          operatorEndpoint: forbiddenOperatorEndpoint },
      });
    }
    return route.fulfill({ status: 404, json: { detail: 'not_found' } });
  });
  return { requested, escaped, leakedInConsole: () => loggedForbiddenValue };
}

async function openAndRequest(page: Page) {
  await page.goto(origin);
  await expect(page.getByRole('heading', { name: 'Base2 local site wizard' })).toBeVisible();
  await page.getByLabel('Recent owner access token').fill(token);
  await page.getByLabel('Recent owner access token').press('Enter');
  await page.getByLabel('Site name').fill('Synthetic Atlas Workshop');
  await page.getByLabel('Description').fill('A local portfolio for a rendering-only fixture.');
  await page.getByLabel('Theme').selectOption('volcanic');
  await page.getByRole('button', { name: 'Request site files' }).press('Enter');
  await expect(page.getByRole('status')).toHaveText(/Request queued/);
  await expect(page.getByRole('status')).toBeFocused();
}

test('desktop keyboard handoff never exposes a supplied endpoint or claims browser health', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const { escaped, leakedInConsole } = await fixture(page, 'generated');
  await openAndRequest(page);
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: 'Check status' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('status')).toHaveText(/does not mean a preview is running/);
  await expect(page.getByText(attemptId, { exact: true })).toBeVisible();
  await expect(page.getByText(/cannot open it or check its health/)).toBeVisible();
  await expect(page.getByRole('link')).toHaveCount(0);
  const exposed = await page.evaluate(({ hostname, endpoint }) => {
    const surfaces = [document.documentElement.outerHTML, document.cookie,
      JSON.stringify(localStorage), JSON.stringify(sessionStorage)];
    return surfaces.some(value => value.includes(hostname) || value.includes(endpoint));
  }, { hostname: forbiddenHostname, endpoint: forbiddenOperatorEndpoint });
  expect(exposed).toBe(false);
  expect(leakedInConsole()).toBe(false);
  expect(escaped).toEqual([]);
});

test('phone and narrow forced-colors view reflow and recover stale cancellation', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ forcedColors: 'active' });
  const { requested, escaped } = await fixture(page, 'stale');
  await openAndRequest(page);
  await page.getByRole('button', { name: 'Cancel request' }).press('Enter');
  await expect(page.getByRole('alert')).toHaveText(/Check status before trying to cancel it again/);
  await expect(page.getByRole('button', { name: 'Cancel request' })).toBeDisabled();
  await expect(page.getByText(/synthetic-sensitive-server-text/)).toHaveCount(0);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await expect(page.getByRole('button', { name: 'Check status' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('status')).toHaveText('Generating site files.');
  await expect(page.getByRole('status')).toBeFocused();
  await expect(page.getByRole('button', { name: 'Cancel request' })).toHaveCount(0);
  expect(requested.filter(value => value.endsWith('/cancel'))).toHaveLength(1);
  expect(escaped).toEqual([]);
});

test('owner access loss clears visible receipt and no session data survives logout', async ({ page }) => {
  await fixture(page, 'denied');
  await openAndRequest(page);
  await expect(page.getByText(attemptId, { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Check status' }).press('Enter');
  await expect(page.getByRole('alert')).toHaveText(/End the local session/);
  await expect(page.getByRole('alert')).toBeFocused();
  await expect(page.getByText(attemptId, { exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'End local session' }).press('Enter');
  await expect(page.getByLabel('Recent owner access token')).toHaveValue('');
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie])).toEqual([0, 0, '']);
});
