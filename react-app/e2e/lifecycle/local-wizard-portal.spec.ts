import { expect, test } from '@playwright/test';

const url = process.env.BASE2_WIZARD_PORTAL_TEST_URL;
const token = process.env.BASE2_WIZARD_PORTAL_TEST_TOKEN;
const site = process.env.BASE2_WIZARD_PORTAL_TEST_SITE;
const local = !!url && /^http:\/\/127\.0\.0\.1:[0-9]+$/.test(url);
const allowed = local && !!token && !!site && process.env.BASE2_DISPOSABLE_JOURNEY === '1';

test.skip(!allowed, 'requires an explicitly admitted disposable loopback wizard with synthetic identity');

test('local operator queues, reads and cancels a scoped wizard request', async ({ page }) => {
  await page.route('**/*', route => {
    const requested = route.request().url();
    return requested.startsWith(url + '/') ? route.continue() : route.abort('blockedbyclient');
  });
  await page.goto(url!);
  await expect(page.getByText(site!, { exact: true })).toBeVisible();
  await page.getByLabel('Recent owner access token').fill(token!);
  await page.getByRole('button', { name: 'Open wizard' }).click();
  await page.getByLabel('Site name').fill('Atlas Workshop');
  await page.getByLabel('Description').fill('A local portfolio for the isolated wizard test.');
  await page.getByLabel('Theme').selectOption('volcanic');
  const [queued] = await Promise.all([
    page.waitForResponse(response =>
      response.request().method() === 'POST' &&
      response.url() === `${url}/site-owner/v1/${site}/wizard/attempts`),
    page.getByRole('button', { name: 'Request site files' }).click(),
  ]);
  expect(queued.status()).toBe(201);
  expect((await queued.json()).previewUrl).toBeNull();
  await expect(page.getByRole('status')).toHaveText(/Request queued/);
  await page.getByRole('button', { name: 'Check status' }).click();
  await expect(page.getByRole('status')).toHaveText(/Request queued/);
  await page.getByRole('button', { name: 'Cancel request' }).click();
  await expect(page.getByRole('status')).toHaveText('Generation canceled.');
  const stored = await page.evaluate(() => ({
    local: Object.keys(window.localStorage),
    session: Object.keys(window.sessionStorage),
    cookie: document.cookie,
  }));
  expect(stored).toEqual({ local: [], session: [], cookie: '' });
  await page.getByRole('button', { name: 'End local session' }).click();
  await expect(page.getByLabel('Recent owner access token')).toHaveValue('');
  await expect(page.getByRole('button', { name: 'Request site files' })).toHaveCount(0);
});
