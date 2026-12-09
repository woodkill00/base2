import readline from 'node:readline';
import { chromium, expect } from '@playwright/test';

const lines = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
const source = lines[Symbol.asyncIterator]();
const value = await source.next();
const { sites } = JSON.parse(value.value);
if (
  sites.length !== 2 ||
  sites.some(
    ({ url, spki, profile_id: profile, attempt_id: attempt }) =>
      !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(attempt) ||
      !/^https:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/$/.test(url) ||
      !/^[A-Za-z0-9+/]{43}=$/.test(spki) ||
      ![
        `pilot-a-${attempt.replaceAll('-', '').slice(0, 12)}`,
        `pilot-b-${attempt.replaceAll('-', '').slice(0, 12)}`,
        `pilot-${attempt.replaceAll('-', '')}`,
      ].includes(profile)
  ) ||
  sites[0].url === sites[1].url ||
  sites[0].spki === sites[1].spki ||
  sites[0].profile_id === sites[1].profile_id
) {
  throw new Error('invalid_native_wizard_test_scope');
}

const browser = await chromium.launch({
  args: [`--ignore-certificate-errors-spki-list=${sites.map((site) => site.spki).join(',')}`],
});
try {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  // Cookies intentionally share a single hostname/jar. The named synthetic values
  // are test-only, not a workaround for the separate TLS Basic authorization.
  await context.addCookies(
    sites.flatMap(({ project }, i) => [
      {
        name: `${project}_session`,
        value: `synthetic-session-${i}`,
        domain: '127.0.0.1',
        path: '/',
        secure: true,
      },
      {
        name: `${project}_csrf`,
        value: `synthetic-csrf-${i}`,
        domain: '127.0.0.1',
        path: '/',
        secure: true,
      },
    ])
  );
  const tabs = [];
  for (const [i, site] of sites.entries()) {
    const page = await context.newPage();
    tabs.push(page);
    // Authorization follows the explicit synthetic operator assigned to each tab.
    const auth = Buffer.from(`owner:${site.password}`).toString('base64');
    await page.route('**/*', async (route) => {
      const request = route.request();
      if (new URL(request.url()).origin !== new URL(site.url).origin) return route.abort();
      return route.continue({ headers: { ...request.headers(), authorization: `Basic ${auth}` } });
    });
    await page.goto(new URL('gallery', site.url).href, { timeout: 15000 });
    await expect(page.getByRole('heading', { name: 'Gallery', exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: site.fixture, exact: true })).toBeVisible();
    await expect(
      page.getByRole('heading', { name: sites[1 - i].fixture, exact: true })
    ).toHaveCount(0);
    await page.getByRole('link', { name: `Read ${site.fixture}` }).click();
    await expect(page.getByRole('heading', { name: site.fixture, exact: true })).toBeVisible();
    await page.goto(new URL('contact', site.url).href);
    await page.getByLabel('Name').fill('Native Wizard Fixture');
    await page.getByLabel('Email').fill(site.email);
    await page.getByLabel('Message').fill('This is a synthetic wizard acceptance message.');
    const sent = page.waitForResponse(
      (response) => response.url() === new URL('api/forms/contact', site.url).href
    );
    await page.getByRole('button', { name: 'Send message' }).click();
    const response = await sent;
    expect(response.status()).toBe(202);
    expect(await response.request().headerValue('X-CSRF-Token')).toBe(`synthetic-csrf-${i}`);
    await expect(page.getByRole('status')).toHaveText('Your message was received.');
  }
  process.stdout.write('ready_to_stop_first\n');
  if ((await source.next()).value !== 'first_stopped') throw new Error('missing_selective_stop');
  await expect(async () => {
    await expect(tabs[0].goto(sites[0].url, { timeout: 2500 })).rejects.toThrow();
  }).toPass({ intervals: [250, 500, 750], timeout: 10000 });
  await tabs[1].goto(new URL('gallery', sites[1].url).href, { timeout: 15000 });
  await expect(tabs[1].getByRole('heading', { name: sites[1].fixture, exact: true })).toBeVisible();
  process.stdout.write('selective_stop_verified\n');
} finally {
  await browser.close();
  lines.close();
}
