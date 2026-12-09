import { randomUUID } from 'node:crypto';
import { verifyLocalTls } from './lead-inbox-local-tls.mjs';
import { chromium, expect, type Browser, type Page, type Response, type BrowserContext } from '@playwright/test';

// Import-only test body. The future launcher owns private subprocess/recipe,
// seed identity, runtime image, and masked verdict. No page-accessible broker.
type FailurePhase = 'contact' | 'positive_access' | 'assignment' | 'canonical_before' |
  'admin_entry' | 'role_picker' | 'save_patch' | 'admin_ack' | 'canonical_after' |
  'reload_denial' | 'owner_history_queue' | 'quiet_delivery' | 'browser_cleanup';
type Phase = 'role_positive' | 'role_assignment' | 'role_change_ack' | 'role_reload_denied' | 'owner_unassigned';
type Verify = {
  before(submission: string, chosenAssignee: string): Promise<void>;
  after(): Promise<void>;
  close(): Promise<void>;
};
type Config = {
  origin: URL;
  pin: string;
  wrongPin: string;
  ownerEmail: string;
  ownerPassword: string;
  colleagueEmail: string;
  colleaguePassword: string;
};
type Hooks = {
  // Before must match chosenAssignee to seed's privately known colleague, then
  // use the same ephemeral canonical process for both phases. Do not accept
  // the browser's DOM/actor assertion as a trusted user identity.
  witness: Verify;
  quiet(submission: string, contactEmail: string): Promise<void>;
  checkpoint(phase: Phase): void;
};
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const PIN = /^[A-Za-z0-9+/]{43}=$/;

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

async function selectLead(page: Page, config: Config, id: string) {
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

type RevokedBoundary = 'settings_security' | 'inbox_denial' | 'not_observed';

async function verifyRevokedNativeRole(page: Page, origin: URL, privateMarker: string) {
  // The caller already proved this same session could read the known lead,
  // and the real owner Admin UI successfully changed that actor to viewer.
  const safeDeny = new Set([401, 403, 404]);
  const pending = new Map<import('@playwright/test').Request, 'refresh' | 'lead'>();
  const counters = { refresh_ok: 0, refresh_other: 0, lead_denied: 0, lead_2xx: 0, lead_other: 0 };
  const saturate = (key: keyof typeof counters) => {
    counters[key] = Math.min(16, counters[key] + 1);
  };
  let overflow = false;
  const recordRequest = (request: import('@playwright/test').Request) => {
    const target = new URL(request.url());
    if (target.origin !== origin.origin) return;
    const kind = target.pathname === '/api/auth/refresh' && request.method() === 'POST' ? 'refresh'
      : (target.pathname === '/api/leads/v1' || target.pathname.startsWith('/api/leads/v1/')) &&
          request.method() === 'GET' ? 'lead' : null;
    if (!kind) return;
    if (pending.size >= 16) { overflow = true; return; }
    pending.set(request, kind);
  };
  const recordResponse = (response: Response) => {
    const kind = pending.get(response.request());
    if (!kind) return;
    pending.delete(response.request());
    const status = response.status();
    if (kind === 'refresh') saturate(status === 200 ? 'refresh_ok' : 'refresh_other');
    else if (status >= 200 && status < 300) saturate('lead_2xx');
    else saturate(safeDeny.has(status) ? 'lead_denied' : 'lead_other');
  };
  const recordFailure = (request: import('@playwright/test').Request) => {
    const kind = pending.get(request);
    if (!kind) return;
    pending.delete(request);
    saturate(kind === 'refresh' ? 'refresh_other' : 'lead_other');
  };
  let observed: RevokedBoundary = 'not_observed';
  page.on('request', recordRequest);
  page.on('response', recordResponse);
  page.on('requestfailed', recordFailure);
  try {
    const before = new URL(page.url());
    expect(before.origin === origin.origin && before.pathname === '/workspace/leads', 'm3_revocation_prior_context').toBe(true);
    const reloaded = await page.reload();
    expect(reloaded?.status(), 'm3_revocation_reload').toBe(200);
    // A fresh reader must be authenticated. Never read a refresh response body,
    // any cookie, browser token/storage, credential header or raw network log.
    await expect.poll(async (): Promise<RevokedBoundary> => {
      const current = new URL(page.url());
      if (overflow || pending.size || current.origin !== origin.origin
        || counters.refresh_ok === 0 || counters.refresh_other || counters.lead_2xx || counters.lead_other) {
        return 'not_observed';
      }
      if (current.pathname === '/settings/security' && !current.search && !current.hash) {
        const settings = page.getByRole('region', { name: 'Sign-in & security details', exact: true });
        const heading = await page.getByRole('heading', {name:'Sign-in & security',level:1,exact:true}).isVisible();
        const sessions = await settings.getByRole('heading',{name:'Sessions',exact:true}).isVisible();
        return heading && sessions ? 'settings_security' : 'not_observed';
      }
      if (current.pathname === '/workspace/leads' && counters.lead_denied > 0
          && await page.getByRole('alert').filter({hasText:'Lead inbox is not available for this site or account.'}).isVisible()) {
        return 'inbox_denial';
      }
      return 'not_observed';
    }, { timeout: 12_000, message: 'm3_revocation_current_boundary_and_status' }).not.toBe('not_observed');

    const current = new URL(page.url());
    // Set the fixed output label only after both the reloaded document and
    // the application UI boundary were reached in the exact authenticated lane.
    const boundary = current.pathname === '/settings/security' ? 'settings_security' : 'inbox_denial';
    await expect(page.getByRole('region', { name: 'Lead details', exact: true })).toHaveCount(0);
    await expect(page.getByText(privateMarker, { exact: true })).toHaveCount(0);
    expect(current.origin === origin.origin && current.href === page.url() && pending.size === 0 && !overflow
      && counters.refresh_ok > 0 && counters.refresh_other === 0
      && counters.lead_2xx === 0 && counters.lead_other === 0, 'm3_revocation_window_stayed_denied').toBe(true);
    observed = boundary;
  } finally {
    page.off('request', recordRequest);
    page.off('response', recordResponse);
    page.off('requestfailed', recordFailure);
    void observed; // No runtime response payload or path enters the verdict.
  }
}


export async function oneARoleJourney(input: Config, hooks: Hooks) {
  const origin = input.origin;
  if (origin.origin !== `https://127.0.0.1:${origin.port}` || !origin.port
      || !/^[0-9]+$/.test(origin.port) || origin.href !== origin.origin + '/'
      || !process.env.NODE_EXTRA_CA_CERTS || typeof input.pin !== 'string' || typeof input.wrongPin !== 'string'
      || ![input.pin,input.wrongPin].every(pin => PIN.test(pin) && Buffer.from(pin,'base64').toString('base64')===pin)
      || input.pin === input.wrongPin || input.ownerEmail !== 'owner@example.invalid'
      || input.colleagueEmail !== 'colleague@example.invalid'
      || ![input.ownerPassword,input.colleaguePassword].every(value=>/^[0-9a-f]{48}$/.test(value))
      || input.ownerPassword === input.colleaguePassword)
    throw Error('one_a_scope_refused');
  await verifyLocalTls(origin.origin, input.pin);
  const wrongAccepted = await verifyLocalTls(origin.origin, input.wrongPin).then(() => true, () => false);
  if (wrongAccepted) throw Error('one_a_wrong_pin_accepted');
  const launchEnv: Record<string,string> = {};
  for (const key of ['PATH','HOME','LANG','LC_ALL','TMPDIR']) {
    const value = process.env[key];
    if (value) launchEnv[key] = value;
  }
  const browser = await chromium.launch({
    env: launchEnv,
    args: ['--ignore-certificate-errors-spki-list=' + input.pin],
  });
  const config = input;
  const emit = hooks.checkpoint;
  let owner: BrowserContext | undefined;
  let colleague: BrowserContext | undefined;
  let ownerAdmin: BrowserContext | undefined;
  let id: string | undefined;
  let received = false;
  let phase: FailurePhase = 'contact';
  let first_failed_phase: FailurePhase | null = null;
  const markFailure = (value: FailurePhase) => { first_failed_phase ??= value; };
  let role = 'not_run', canonical = 'not_run', delivery = 'not_run', cleanup = 'not_run';
  const marker = randomUUID();
  const message = `Synthetic M3 contact ${marker}`;
  const savedNote = `Synthetic private note ${marker}`;
  const contactEmail = `lead-${marker}@example.invalid`;
  try {
    owner = await renderedContext(browser, origin);
    const page = await owner.newPage();
  await page.goto(new URL('/contact', config.origin).href);
  await page.getByRole('textbox', { name: 'Name', exact: true }).fill('Synthetic pilot contact');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill(contactEmail);
  await page.getByRole('textbox', { name: 'Message', exact: true }).fill(message);
  const [receiptResponse] = await Promise.all([
    page.waitForResponse(responseIs(config.origin, '/api/forms/contact', 'POST')),
    page.getByRole('button', { name: 'Send message', exact: true }).click(),
  ]);
  expect(receiptResponse.status()).toBe(202);
  const receipt = await receiptResponse.json();
  expect(typeof receipt?.id === 'string' && UUID.test(receipt.id)).toBe(true);
  id = receipt.id as string;
  expect(id).toMatch(UUID);
  await expect(page.getByText('Your message was received.', { exact: true })).toBeVisible();
  received = true;


    phase = 'positive_access';
    await loginPage(page, origin, config.ownerEmail, config.ownerPassword);
    const detail = await selectLead(page, config, id);
    await expect(detail.getByText(message, { exact: true })).toBeVisible();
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
    colleague = await renderedContext(browser, origin);
    const colleaguePage = await colleague.newPage();
    await loginPage(colleaguePage, origin, input.colleagueEmail, input.colleaguePassword);
    const colleagueDetail = await selectLead(colleaguePage, config, id);
    await expect(colleagueDetail.getByText(message, { exact: true })).toBeVisible();
    emit('role_positive');
      phase = 'assignment';
      const memberSearch = page.getByRole('searchbox', { name: 'Find an eligible site member', exact: true });
      await memberSearch.fill('Synthetic Lead Pilot Colleague');
      await memberSearch.press('Enter');
      await expect(detail.getByLabel('Assign to').getByRole('option', { name: 'Synthetic Lead Pilot Colleague', exact: true })).toHaveCount(1);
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
      emit('role_assignment');



    phase = 'canonical_before';
    try { await hooks.witness.before(id, selected!); }
    catch { canonical = 'failed'; throw Error('one_a_repository_before'); }
      // Exercise the real owner management UI and its guard, not raw DB mutation or shared credentials.
      // A fresh owner login goes straight to /admin to retain recent authentication.
      phase = 'admin_entry';
      ownerAdmin = await renderedContext(browser, config.origin);
      const admin = await ownerAdmin.newPage();
      await loginPage(admin, config.origin, config.ownerEmail, config.ownerPassword, true);
      await expect(admin).toHaveURL(new URL('/admin', config.origin).href);
      phase = 'role_picker';
      const rolePicker = admin.getByLabel(`Role for ${input.colleagueEmail}`, { exact: true });
      await expect(rolePicker).toHaveValue('admin');
      const saveRole = admin.getByRole('button', { name: `Save role for ${input.colleagueEmail}`, exact: true });
      await expect(saveRole).toBeDisabled();
      await rolePicker.selectOption({ label: 'Viewer' });
      await expect(saveRole).toBeEnabled();
      phase = 'save_patch';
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
      phase = 'admin_ack';
      await expect(admin.getByRole('status').filter({ hasText: /^Member role updated\.$/ })).toBeVisible();
      emit('role_change_ack');

    phase = 'canonical_after';
    try { await hooks.witness.after(); canonical = 'passed'; }
    catch { canonical = 'failed'; markFailure(phase); }
    phase = 'reload_denial';
    await verifyRevokedNativeRole(colleaguePage, origin, message);
    emit('role_reload_denied');
      phase = 'owner_history_queue';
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
      emit('owner_unassigned');

    role = 'passed';
  } catch {
    role = 'failed';
    markFailure(phase);
  } finally {
    if (received && id) {
      try { await hooks.quiet(id, contactEmail); delivery = 'passed'; }
      catch { delivery = 'failed'; markFailure('quiet_delivery'); }
    }
    const settled = await Promise.allSettled([hooks.witness.close(), owner?.close(), colleague?.close(), ownerAdmin?.close()]);
    try {
      await browser.close();
      cleanup = settled.every(value => value.status === 'fulfilled') ? 'passed' : 'failed';
    } catch { cleanup = 'failed'; }
    if (cleanup !== 'passed') markFailure('browser_cleanup');
  }
  // Browser+IPC closure is NOT owned Compose volume/network teardown.
  return { role, canonical, delivery, browser_cleanup: cleanup, first_failed_phase, visual_run: false };
}
