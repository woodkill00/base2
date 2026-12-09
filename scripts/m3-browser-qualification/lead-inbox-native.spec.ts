import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { pinnedOrigins, verifyLocalTls } from './lead-inbox-local-tls.mjs';
import { chromium, expect, test, type Browser, type Page, type Response } from '@playwright/test';

const CHECKPOINTS = ["fixture_precheck","contact_received","owner_lead_open","stale_draft_safe","tenant_b_isolated","off_route_denied","off_menu_and_api","responsive_1440","responsive_390","responsive_320","assignee_lookup","assigned_and_saved","admin_role_changed","colleague_access_revoked","unassigned_retained","delivery_quiet"] as const;
function checkpoint(stage: (typeof CHECKPOINTS)[number]) {
  // Fixed typed codes only: no DOM, URL, record, credentials, or HTTP contents.
  process.stdout.write(`base2-m3-checkpoint:${stage}\n`);
}

const SITE = /^lead-e2e-[a-z0-9-]{1,24}$/;
const UUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const DATABASE = /^base2_e2e_leads(?:_[a-z0-9]+)?$/;
const FIXTURE_EMAIL = /^[a-z0-9._+-]+@example\.invalid$/i;
const loopback = new Set(['localhost', '127.0.0.1', '[::1]']);

function required(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`Missing synthetic lead pilot setting: ${name}`);
  return value;
}

function localOrigin(name: string): URL {
  const url = new URL(required(name));
  if (
    !loopback.has(url.hostname) ||
    url.protocol !== 'https:' ||
    url.pathname !== '/' ||
    url.search ||
    url.hash ||
    url.username ||
    url.password
  ) {
    throw new Error('Lead pilot requires loopback TLS origins.');
  }
  return url;
}

function configuration() {
  const origin = localOrigin('BASE2_M3_E2E_ORIGIN');
  const otherOrigin = localOrigin('BASE2_M3_E2E_OTHER_ORIGIN');
  const database = new URL(required('BASE2_M3_E2E_DATABASE_URL'));
  if (
    origin.origin === otherOrigin.origin ||
    !loopback.has(database.hostname) ||
    database.protocol !== 'postgresql:' ||
    !DATABASE.test(database.pathname.slice(1)) ||
    database.search ||
    database.hash
  ) {
    throw new Error(
      'Lead pilot requires two distinct loopback TLS origins and a disposable loopback database.'
    );
  }
  const site = required('BASE2_M3_E2E_SITE');
  const otherSite = required('BASE2_M3_E2E_OTHER_SITE');
  const ownerEmail = required('BASE2_M3_E2E_OWNER_EMAIL');
  const otherOwnerEmail = required('BASE2_M3_E2E_OTHER_OWNER_EMAIL');
  const ownerPassword = required('BASE2_M3_E2E_OWNER_PASSWORD');
  const otherOwnerPassword = required('BASE2_M3_E2E_OTHER_OWNER_PASSWORD');
  if (
    !SITE.test(site) ||
    !SITE.test(otherSite) ||
    site === otherSite ||
    !FIXTURE_EMAIL.test(ownerEmail) ||
    !FIXTURE_EMAIL.test(otherOwnerEmail) ||
    ownerEmail.toLowerCase() === otherOwnerEmail.toLowerCase() ||
    ownerPassword.length < 16 ||
    ownerPassword.length > 128 ||
    otherOwnerPassword.length < 16 ||
    otherOwnerPassword.length > 128 ||
    ownerPassword === otherOwnerPassword
  ) {
    throw new Error('Lead pilot requires distinct test-only tenants and owner accounts.');
  }
  return {
    origin,
    otherOrigin,
    database,
    site,
    otherSite,
    ownerEmail,
    otherOwnerEmail,
    ownerPassword,
    otherOwnerPassword,
  };
}

function extendedConfiguration(config: ReturnType<typeof configuration>) {
  const off = localOrigin('BASE2_M3_E2E_OFF_ORIGIN');
  const colleague = required('BASE2_M3_E2E_COLLEAGUE_EMAIL').toLowerCase();
  const password = required('BASE2_M3_E2E_COLLEAGUE_PASSWORD');
  if (
    [config.origin.origin, config.otherOrigin.origin].includes(off.origin) ||
    !FIXTURE_EMAIL.test(colleague) ||
    [config.ownerEmail, config.otherOwnerEmail].some((email) => email.toLowerCase() === colleague) ||
    password.length < 16 || password.length > 128 ||
    [config.ownerPassword, config.otherOwnerPassword].includes(password)
  ) throw new Error('Extended lead pilot requires an isolated off origin and distinct fixture identities.');
  return { off, colleague, password };
}

type LeadQuery =
  | { kind: 'preflight'; site: string; otherSite: string }
  | { kind: 'delivery'; submissionId: string }
  | { kind: 'emailCount'; contactEmail: string };

function querySpec(query: LeadQuery): { statement: string; variables: string[] } {
  switch (query.kind) {
    case 'preflight':
      return {
        statement: `
          SELECT current_database() || ':' ||
            (SELECT count(*) FROM api_identity_organizations
             WHERE tenant_id IN (:'site', :'other_site')) || ':' ||
            (SELECT count(*) FROM sitecontent_formdeliveryoutbox
             WHERE adapter <> 'disabled' OR attempts <> 0 OR delivered_at IS NOT NULL);
        `,
        variables: ['-v', `site=${query.site}`, '-v', `other_site=${query.otherSite}`],
      };
    case 'delivery':
      return {
        statement: `
          SELECT adapter || ':' || status || ':' || attempts || ':' || (delivered_at IS NULL)::text
          FROM sitecontent_formdeliveryoutbox WHERE submission_id=:'submission_id'::uuid;
        `,
        variables: ['-v', `submission_id=${query.submissionId}`],
      };
    case 'emailCount':
      return {
        statement: `
          SELECT count(*) FROM api_email_outbox WHERE lower(to_email)=lower(:'contact_email');
        `,
        variables: ['-v', `contact_email=${query.contactEmail}`],
      };
  }
}

function sql(database: URL, query: LeadQuery): Promise<string> {
  // Bounded, parameterized, and read-only. This observer must not see protected identity rows.
  const { statement, variables } = querySpec(query);
  const host = database.hostname.replace(/^\[|\]$/g, '');
  return new Promise((resolve, reject) => {
    const failed = () => reject(new Error('Lead fixture database operation failed.'));
    const child = execFile(
      process.env.BASE2_M3_E2E_PSQL || 'psql',
      ['-X', '-A', '-t', '-v', 'ON_ERROR_STOP=1', ...variables, '-f', '-'],
      {
        shell: false,
        encoding: 'utf8',
        env: {
          PATH: process.env.PATH,
          PGHOST: host,
          PGPORT: database.port || '5432',
          PGDATABASE: database.pathname.slice(1),
          PGUSER: decodeURIComponent(database.username),
          PGPASSWORD: decodeURIComponent(database.password),
          PGCONNECT_TIMEOUT: '4',
          PGOPTIONS: '-c default_transaction_read_only=on -c statement_timeout=3000',
        },
        timeout: 8_000,
        maxBuffer: 4096,
      },
      (error, stdout) => {
        if (error) failed();
        else resolve(stdout.trim());
      }
    );
    if (!child.stdin) {
      failed();
      return;
    }
    child.stdin.once('error', failed);
    child.stdin.end(statement);
  });
}

function responseIs(origin: URL, pathname: string, method: string) {
  return (response: Response) => {
    const url = new URL(response.url());
    return (
      url.origin === origin.origin &&
      url.pathname === pathname &&
      response.request().method() === method
    );
  };
}

async function selectLead(page: Page, config: ReturnType<typeof configuration>, id: string) {
  const [response] = await Promise.all([
    page.waitForResponse(responseIs(config.origin, '/api/leads/v1', 'GET')),
    page.goto(new URL('/workspace/leads', config.origin).href),
  ]);
  expect(response.status()).toBe(200);
  expect(response.headers()['cache-control']).toContain('no-store');
  const payload = await response.json();
  const items = payload.items as Array<{ submissionId: string; fields?: unknown }>;
  expect(items.every((row) => !('fields' in row))).toBe(true);
  const index = items.findIndex((row) => row.submissionId === id);
  expect(
    index,
    'the received form appears in this pilot’s first inbox page'
  ).toBeGreaterThanOrEqual(0);
  const choice = page.getByRole('list', { name: 'Lead results' }).getByRole('button').nth(index);
  const [detail] = await Promise.all([
    page.waitForResponse(responseIs(config.origin, `/api/leads/v1/${id}`, 'GET')),
    choice.click(),
  ]);
  expect(detail.status()).toBe(200);
  return page.getByRole('region', { name: 'Lead details' });
}

const strictTls = process.env.BASE2_M3_E2E === '1' && process.env.BASE2_M3_E2E_EXTENDED === '1';
const tlsPins: Array<[string, string]> = strictTls
  ? pinnedOrigins(JSON.parse(required('BASE2_M3_E2E_TLS_ORIGIN_PINS')))
  : [];

function tlsLaunchArgs(origin: string) {
  const own = tlsPins.find(([pinned]) => pinned === origin);
  if (!own) throw Error('m3_tls_origin_pin_mismatch');
  return ['--ignore-certificate-errors-spki-list=' + own[1]];
}

async function renderedContext(browser: Browser, origin: URL) {
  const context = await browser.newContext({ ignoreHTTPSErrors: false, serviceWorkers: 'block' });
  await context.route('**/*', (route) =>
    new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort()
  );
  return context;
}

async function loginPage(page: Page, origin: URL, email: string, password: string, openAdmin = false) {
  const target = new URL('/login', origin);
  if (openAdmin) target.searchParams.set('next', '/admin');
  await page.goto(target.href);
  await page.getByLabel(/^email$/i).fill(email);
  await page.getByLabel(/^password$/i).fill(password);
  const [login] = await Promise.all([
    page.waitForResponse(responseIs(origin, '/api/auth/login', 'POST')),
    page.getByRole('button', { name: 'Sign in', exact: true }).click(),
  ]);
  expect(login.status()).toBe(200);
  await expect(page).not.toHaveURL(/\/login(?:[/?#]|$)/);
}

async function expectNoLeadMenu(page: Page, origin: URL) {
  const destinations = await page.locator('a[href], area[href], [role="link"][href]').evaluateAll(
    (links, sameOrigin) => links.filter((link) => {
      const raw = link.getAttribute('href');
      if (!raw) return false;
      try {
        const target = new URL(raw, document.baseURI);
        if (target.origin !== sameOrigin) return false;
        let pathname = decodeURIComponent(target.pathname);
        while (pathname.length > 1 && pathname.endsWith('/')) pathname = pathname.slice(0, -1);
        return pathname === '/workspace/leads' || pathname.startsWith('/workspace/leads/');
      } catch {
        return false;
      }
    }).length,
    origin.origin
  );
  expect(destinations, 'm3_default_off_no_lead_menu_destination').toBe(0);
  await expect(page.getByRole('button', { name: /^Lead inbox$/i })).toHaveCount(0);
}

async function responsivePreflight(page: Page) {
  await page.addScriptTag({ url: new URL('/__m3_fixture__/axe.js', page.url()).href });
  for (const width of [1440, 390, 320] as const) {
    await page.setViewportSize({ width, height: 920 });
    await page.emulateMedia({ forcedColors: width === 320 ? 'active' : 'none' });
    const region = page.getByRole('region', { name: 'Lead details' });
    await expect(region.getByLabel('Assign to')).toBeVisible();
    const regionOverflow = await region.evaluate((element) => element.scrollWidth - element.clientWidth);
    expect(regionOverflow).toBeLessThanOrEqual(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
    const count = await page.evaluate(async () => {
      const axe = (window as unknown as { axe: { run(): Promise<{ violations: { impact: string }[] }> } }).axe;
      return (await axe.run()).violations.filter(({ impact }) =>
        impact === 'critical' || impact === 'serious'
      ).length;
    });
    expect(count, `serious/critical accessibility violations at ${width} CSS px`).toBe(0);
    checkpoint(`responsive_${width}`);
  }
  await page.emulateMedia({ forcedColors: 'none' });
  await page.setViewportSize({ width: 1440, height: 920 });
}

test.use({
  serviceWorkers: 'block',
  trace: 'off',
  video: 'off',
  screenshot: 'off',
  ignoreHTTPSErrors: false,
  browserName: 'chromium',
  launchOptions: strictTls ? { args: tlsLaunchArgs(localOrigin('BASE2_M3_E2E_ORIGIN').origin) } : {},
});
test.skip(process.env.BASE2_M3_E2E !== '1', 'Explicit loopback-only M3 native pilot required.');

test('native contact intake, private owner triage, stale review and no outbound delivery', async ({
  page,
  context,
  playwright,
  browser,
}) => {
  test.setTimeout(90_000);
  const config = configuration();
  const extended = process.env.BASE2_M3_E2E_EXTENDED === '1' ? extendedConfiguration(config) : null;
  if (extended) {
    test.setTimeout(180_000);
    if (!process.env.NODE_EXTRA_CA_CERTS) throw Error('m3_tls_process_ca_required');
    const expected = new Set([config.origin.origin, config.otherOrigin.origin, extended.off.origin]);
    if (!tlsPins.every(([origin]) => expected.has(origin))) throw Error('m3_tls_origin_pin_mismatch');
    for (const [origin, pin] of tlsPins) await verifyLocalTls(origin, pin);
  }
  const marker = randomUUID();
  const message = `Synthetic M3 contact ${marker}`;
  const savedNote = `Synthetic private note ${marker}`;
  const pendingNote = `Synthetic stale draft ${marker}`;
  const contactEmail = `lead-${marker}@example.invalid`;
  // Refuse to exercise a database without these dedicated markers and a quiet form outbox.
  const preflight = await sql(config.database, {
    kind: 'preflight',
    site: config.site,
    otherSite: config.otherSite,
  });
  // The fixture owner independently confirms both actual seed rows. The separate reader
  // may verify quiet delivery fields, but 0032 must keep both protected identity rows invisible.
  const fixtureChecks = preflight.split(':');
  expect(fixtureChecks.length, 'm3_fixture_marker_shape').toBe(3);
  expect(fixtureChecks[0] === config.database.pathname.slice(1), 'm3_fixture_database_identity').toBe(true);
  expect(fixtureChecks[1] === '0', 'm3_fixture_observer_identity_privacy').toBe(true);
  expect(fixtureChecks[2] === '0', 'm3_fixture_initial_outbox_quiet').toBe(true);
  checkpoint('fixture_precheck');

  await context.route('**/*', async (route) => {
    const target = new URL(route.request().url());
    if (target.origin !== config.origin.origin) return route.abort();
    return route.continue();
  });
  await page.goto(new URL('/contact', config.origin).href);
  await page.getByRole('textbox', { name: 'Name', exact: true }).fill('Synthetic pilot contact');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill(contactEmail);
  await page.getByRole('textbox', { name: 'Message', exact: true }).fill(message);
  const [receiptResponse] = await Promise.all([
    page.waitForResponse(responseIs(config.origin, '/api/forms/contact', 'POST')),
    page.getByRole('button', { name: 'Send message', exact: true }).click(),
  ]);
  expect(receiptResponse.status()).toBe(202);
  const id: string = (await receiptResponse.json()).id;
  expect(id).toMatch(UUID);
  await expect(page.getByText('Your message was received.', { exact: true })).toBeVisible();
  checkpoint('contact_received');

  await page.goto(new URL('/login', config.origin).href);
  await page.getByLabel(/^email$/i).fill(config.ownerEmail);
  await page.getByLabel(/^password$/i).fill(config.ownerPassword);
  const [login] = await Promise.all([
    page.waitForResponse(responseIs(config.origin, '/api/auth/login', 'POST')),
    page.getByRole('button', { name: 'Sign in', exact: true }).click(),
  ]);
  expect(login.status()).toBe(200);
  await expect(page).not.toHaveURL(/\/login(?:[/?#]|$)/);
  const detail = await selectLead(page, config, id);
  await expect(detail.getByText(message, { exact: true })).toBeVisible();
  checkpoint('owner_lead_open');

  const stalePage = await context.newPage();
  const stale = await selectLead(stalePage, config, id);
  await expect(stale.getByText(message, { exact: true })).toBeVisible();
  await stale.getByLabel('New private note').fill(pendingNote);

  await detail.getByLabel('Assign to').selectOption({ label: 'Me' });
  await detail.getByRole('checkbox', { name: /set status to in progress/i }).check();
  await detail.getByLabel('New private note').fill(savedNote);
  const [saved] = await Promise.all([
    page.waitForResponse(responseIs(config.origin, `/api/leads/v1/${id}`, 'PATCH')),
    detail.getByRole('button', { name: 'Save changes' }).click(),
  ]);
  expect(saved.status()).toBe(200);
  await expect(detail.getByText('Lead updated. Nothing was sent.', { exact: true })).toBeVisible();
  await expect(detail.getByText(savedNote, { exact: true })).toBeVisible();
  await expect(detail.getByText(/In progress.*Me/)).toBeVisible();

  const [conflict] = await Promise.all([
    stalePage.waitForResponse(responseIs(config.origin, `/api/leads/v1/${id}`, 'PATCH')),
    stale.getByRole('button', { name: 'Save changes' }).click(),
  ]);
  expect(conflict.status()).toBe(409);
  await expect(stale.getByText(/Someone changed this lead/)).toBeVisible();
  await expect(stale.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  await stale.getByRole('button', { name: 'Review latest version' }).click();
  await expect(stale.getByText(savedNote, { exact: true })).toBeVisible();
  await expect(stale.getByLabel('New private note')).toHaveValue(pendingNote);
  await expect(stale.getByRole('listitem').getByText(pendingNote, { exact: true })).toHaveCount(0);
  await stalePage.close();
  checkpoint('stale_draft_safe');

  if (!extended) {
  // The other authenticated owner is independently authorized on its own site, but not this lead.
  const other = await playwright.request.newContext({
    baseURL: config.otherOrigin.origin,
    ignoreHTTPSErrors: false,
  });
  try {
    const loginOther = await other.post('/api/auth/login', {
      maxRedirects: 0,
      headers: { 'X-Tenant-Id': config.otherSite },
      data: { email: config.otherOwnerEmail, password: config.otherOwnerPassword },
    });
    expect(loginOther.status()).toBe(200);
    const access = (await loginOther.json()).access_token;
    expect(typeof access).toBe('string');
    const auth = { Authorization: `Bearer ${access}`, 'X-Tenant-Id': config.otherSite };
    const authorized = await other.get('/api/leads/v1', { headers: auth, maxRedirects: 0 });
    expect(authorized.status()).toBe(200);
    expect(
      (await authorized.json()).items.every(
        (row: { submissionId: string }) => row.submissionId !== id
      )
    ).toBe(true);
    const foreign = await other.get(`/api/leads/v1/${id}`, { headers: auth, maxRedirects: 0 });
    expect(foreign.status()).toBe(404);
    expect((await foreign.json()).detail).toBe('lead_not_found');
    const state = await other.storageState();
    const csrf = state.cookies.find((cookie) => cookie.name.endsWith('_csrf'))?.value;
    const foreignWrite = await other.patch(`/api/leads/v1/${id}`, {
      headers: csrf ? { ...auth, 'X-CSRF-Token': csrf } : auth,
      maxRedirects: 0,
      data: { expectedRevision: 2, status: 'handled' },
    });
    expect(foreignWrite.status()).toBe(404);
    expect((await foreignWrite.json()).detail).toBe('lead_not_found');
  } finally {
    await other.dispose();
  }
  }

  if (extended) {
    const isolatedBrowsers: Browser[] = [];
    let colleague: Awaited<ReturnType<typeof renderedContext>> | undefined;
    let ownerAdmin: Awaited<ReturnType<typeof renderedContext>> | undefined;
    try {
      const browserB = await chromium.launch({ args: tlsLaunchArgs(config.otherOrigin.origin) });
      isolatedBrowsers.push(browserB);
      const browserOff = await chromium.launch({ args: tlsLaunchArgs(extended.off.origin) });
      isolatedBrowsers.push(browserOff);
      const ownerB = await renderedContext(browserB, config.otherOrigin);
      const ownerOff = await renderedContext(browserOff, extended.off);
      colleague = await renderedContext(browser, config.origin);
      const b = await ownerB.newPage();
      await loginPage(b, config.otherOrigin, config.otherOwnerEmail, config.otherOwnerPassword);
      const [listB] = await Promise.all([
        b.waitForResponse(responseIs(config.otherOrigin, '/api/leads/v1', 'GET')),
        b.goto(new URL('/workspace/leads', config.otherOrigin).href),
      ]);
      expect(listB.status()).toBe(200);
      await expect(b.getByRole('heading', { name: 'Lead inbox' })).toBeVisible();
      expect((await listB.json()).items.some((item: { submissionId: string }) => item.submissionId === id)).toBe(false);
      await expect(b.getByText(message, { exact: true })).toHaveCount(0);
      checkpoint('tenant_b_isolated');

      const off = await ownerOff.newPage();
      await loginPage(off, extended.off, config.ownerEmail, config.ownerPassword);
      const offLeadRequests: string[] = [];
      off.on('request', (request) => {
        const path = new URL(request.url()).pathname;
        if (path.startsWith('/api/leads/v1')) offLeadRequests.push(path);
      });
      await off.goto(new URL('/workspace/leads', extended.off).href);
      await expect(off.getByRole('heading', { name: 'Page not found', exact: true })).toBeVisible();
      await expect(off.getByRole('heading', { name: 'Lead inbox' })).toHaveCount(0);
      checkpoint('off_route_denied');
      await expectNoLeadMenu(off, extended.off);
      await off.goto(new URL('/contact', extended.off).href);
      await expect(off.getByRole('button', { name: 'Send message', exact: true })).toBeVisible();
      await expectNoLeadMenu(off, extended.off);
      expect(offLeadRequests.length).toBe(0);
      checkpoint('off_menu_and_api');

      await responsivePreflight(page);
      const colleaguePage = await colleague.newPage();
      await loginPage(colleaguePage, config.origin, extended.colleague, extended.password);
      await selectLead(colleaguePage, config, id);

      const memberSearch = page.getByRole('searchbox', { name: 'Find an eligible site member', exact: true });
      await memberSearch.fill('Synthetic Lead Pilot Colleague');
      await memberSearch.press('Enter');
      await expect(detail.getByLabel('Assign to').getByRole('option', { name: 'Synthetic Lead Pilot Colleague', exact: true })).toHaveCount(1);
      checkpoint('assignee_lookup');
      const assign = detail.getByLabel('Assign to');
      const selected = await assign.getByRole('option', { name: 'Synthetic Lead Pilot Colleague', exact: true }).getAttribute('value');
      expect(selected).toMatch(UUID);
      await assign.focus();
      await assign.press('Home');
      for (let step = 0; (await assign.inputValue()) !== selected && step < 12; step++) {
        await assign.press('ArrowDown');
      }
      await expect(assign).toHaveValue(selected!);
      const [assigned] = await Promise.all([
        page.waitForResponse(responseIs(config.origin, `/api/leads/v1/${id}`, 'PATCH')),
        detail.getByRole('button', { name: 'Save changes' }).press('Enter'),
      ]);
      expect(assigned.status()).toBe(200);
      await expect(detail.getByText(/In progress.*Synthetic Lead Pilot Colleague/)).toBeVisible();
      checkpoint('assigned_and_saved');


      // Exercise the real owner management UI and its guard, not raw DB mutation or shared credentials.
      // A fresh owner login goes straight to /admin to retain recent authentication.
      ownerAdmin = await renderedContext(browser, config.origin);
      const admin = await ownerAdmin.newPage();
      await loginPage(admin, config.origin, config.ownerEmail, config.ownerPassword, true);
      await expect(admin).toHaveURL(new URL('/admin', config.origin).href);
      const rolePicker = admin.getByLabel(`Role for ${extended.colleague}`, { exact: true });
      await expect(rolePicker).toHaveValue('admin');
      const saveRole = admin.getByRole('button', { name: `Save role for ${extended.colleague}`, exact: true });
      await expect(saveRole).toBeDisabled();
      await rolePicker.selectOption({ label: 'Viewer' });
      await expect(saveRole).toBeEnabled();
      const [demoted] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return url.origin === config.origin.origin &&
            url.pathname === `/api/identity/admin/members/${selected}/role` &&
            response.request().method() === 'PATCH';
        }),
        saveRole.click(),
      ]);
      expect(demoted.status(), 'm3_fixture_authorized_role_removal').toBe(200);
      const demotion = await demoted.json();
      expect(demotion.updated === true && demotion.role === 'viewer').toBe(true);
      await expect(admin.getByRole('status').filter({ hasText: /^Member role updated\.$/ })).toBeVisible();
      checkpoint('admin_role_changed');
      const revokedListStatuses: number[] = [];
      colleaguePage.on('response', (response) => {
        if (responseIs(config.origin, '/api/leads/v1', 'GET')(response)) revokedListStatuses.push(response.status());
      });
      await colleaguePage.reload();
      await expect.poll(async () => {
        const deniedRoute = ['/account', '/login'].includes(new URL(colleaguePage.url()).pathname);
        const deniedPage = await colleaguePage.getByRole('alert').filter({
          hasText: 'Lead inbox is not available for this site or account.',
        }).isVisible();
        return deniedRoute || deniedPage;
      }).toBe(true);
      expect(revokedListStatuses.every((status) => [401, 403, 404].includes(status))).toBe(true);
      await expect(colleaguePage.getByRole('region', { name: 'Lead details' })).toHaveCount(0);
      await expect(colleaguePage.getByText(message, { exact: true })).toHaveCount(0);
      checkpoint('colleague_access_revoked');

      const refreshed = await selectLead(page, config, id);
      await expect(refreshed.getByText(/In progress.*Unassigned/)).toBeVisible();
      await expect(refreshed.getByText(savedNote, { exact: true })).toBeVisible();
      await expect(refreshed.getByText(message, { exact: true })).toBeVisible();
      const [queue] = await Promise.all([
        page.waitForResponse((response) =>
          responseIs(config.origin, '/api/leads/v1', 'GET')(response) &&
          new URL(response.url()).searchParams.get('assignment') === 'unassigned'
        ),
        page.getByRole('combobox', { name: 'Assignment', exact: true }).selectOption({ label: 'Unassigned' }),
      ]);
      expect(queue.status()).toBe(200);
      expect((await queue.json()).items.some((item: { submissionId: string }) => item.submissionId === id)).toBe(true);
      checkpoint('unassigned_retained');
    } finally {
      await Promise.all([colleague?.close(), ownerAdmin?.close(), ...isolatedBrowsers.map((current) => current.close())]);
    }
  }

  const delivery = await sql(config.database, { kind: 'delivery', submissionId: id });
  expect(delivery).toBe('disabled:queued:0:true');
  expect(await sql(config.database, { kind: 'emailCount', contactEmail })).toBe('0');
  checkpoint('delivery_quiet');
});
