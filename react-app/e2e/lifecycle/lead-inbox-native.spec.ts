import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { expect, test, type Page, type Response } from '@playwright/test';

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
  // Bounded read-only process, no shell or SQL interpolation, no credentials in argv.
  const { statement, variables } = querySpec(query);
  const host = database.hostname.replace(/^\[|\]$/g, '');
  return new Promise((resolve, reject) => {
    const failed = () => reject(new Error('Read-only lead fixture database verification failed.'));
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

test.use({ trace: 'off', video: 'off', screenshot: 'off', ignoreHTTPSErrors: true });
test.skip(process.env.BASE2_M3_E2E !== '1', 'Explicit loopback-only M3 native pilot required.');

test('native contact intake, private owner triage, stale review and no outbound delivery', async ({
  page,
  context,
  playwright,
}) => {
  test.setTimeout(90_000);
  const config = configuration();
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
  expect(preflight).toBe(`${config.database.pathname.slice(1)}:2:0`);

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

  // The other authenticated owner is independently authorized on its own site, but not this lead.
  const other = await playwright.request.newContext({
    baseURL: config.otherOrigin.origin,
    ignoreHTTPSErrors: true,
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

  const delivery = await sql(config.database, { kind: 'delivery', submissionId: id });
  expect(delivery).toBe('disabled:queued:0:true');
  expect(await sql(config.database, { kind: 'emailCount', contactEmail })).toBe('0');
});
