import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { source as pinnedAxeSource } from 'axe-core';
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
      const raw = link.getAttribute('href')?.trim();
      // A same-document accessibility jump is not a route destination.
      if (!raw || raw.startsWith('#')) return false;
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

type LaneState = 'not_run' | 'passed' | 'failed';
type PixelState = 'equal' | 'encoder_only' | 'changed_inside' | 'changed_outside' | 'changed_mixed' | 'dimensions' | 'unavailable';
const visualShotOptions = { fullPage: true, animations: 'disabled', caret: 'hide' } as const;
function acceptanceLane(name: 'visual' | 'downstream' | 'delivery', state: Exclude<LaneState, 'not_run'>, line = 0) {
  process.stdout.write(`base2-m3-lane:${name}:${state}:${line}\n`);
}
function fixedFixtureLine(error: unknown) {
  if (!(error instanceof Error)) return 0;
  const hit = error.stack?.match(/lead-inbox-native\.spec\.ts:(\d{1,4}):\d{1,4}/);
  const line = Number(hit?.[1] ?? 0);
  return line > 0 && line <= 1200 ? line : 0;
}

async function pixelWitness(
  page: Page, phase: 'passive' | 'adjusted' | 'restored',
  before: Buffer, after: Buffer,
) {
  let disposition: PixelState = 'unavailable';
  let count = 0;
  if (before.equals(after)) {
    disposition = 'equal';
  } else if (before.length <= 2_097_152 && after.length <= 2_097_152) {
    try {
      const witness = await page.evaluate(async ({ a, b }) => {
        const canvas = document.querySelector('section[aria-label="Lead details"]');
        if (!canvas || devicePixelRatio !== 1) return null;
        const rect = canvas.getBoundingClientRect();
        const bounds = [rect.x + scrollX, rect.y + scrollY, rect.right + scrollX, rect.bottom + scrollY];
        const blob = (raw: string) => new Blob([Uint8Array.from(atob(raw), c => c.charCodeAt(0))], {type:'image/png'});
        const before = await createImageBitmap(blob(a));
        try {
          const after = await createImageBitmap(blob(b));
          try {
            const width = before.width, height = before.height;
            if (width !== after.width || height !== after.height) return {state:'dimensions',count:0};
            if (!width || !height || width * height > 8_000_000) return null;
            const surface = new OffscreenCanvas(width,height);
            const context = surface.getContext('2d', {willReadFrequently:true});
            if (!context) return null;
            context.drawImage(before,0,0);
            const orig = context.getImageData(0,0,width,height).data;
            context.clearRect(0,0,width,height);
            context.drawImage(after,0,0);
            const next = context.getImageData(0,0,width,height).data;
            let inside = 0, outside = 0;
            for (let i=0;i<orig.length;i+=4) {
              if (orig[i]===next[i] && orig[i+1]===next[i+1] && orig[i+2]===next[i+2] && orig[i+3]===next[i+3]) continue;
              const x = (i / 4) % width, y = Math.floor(i / 4 / width);
              if (x>=bounds[0] && y>=bounds[1] && x<bounds[2] && y<bounds[3]) inside++;
              else outside++;
            }
            return {state:inside ? (outside ? 'changed_mixed':'changed_inside') : (outside ? 'changed_outside':'encoder_only'),
              count:inside+outside};
          } finally { after.close(); }
        } finally { before.close(); }
      }, {a:before.toString('base64'),b:after.toString('base64')});
      if (witness && ['encoder_only','changed_inside','changed_outside','changed_mixed','dimensions'].includes(witness.state)) {
        disposition = witness.state as PixelState;
        count = witness.count;
      }
    } catch { /* A missing discriminator never turns a failing comparison green. */ }
  }
  process.stdout.write(`base2-m3-visual-pixel:${phase}:${disposition}:${count}\n`);
}

// Separate read-only control, same already-neutral native page and forced
// palette. Retain exact original equality check even for a decode-only match.
async function passiveVisualWitness(page: Page) {
  const a = await page.screenshot(visualShotOptions);
  const begin = performance.now();
  await seriousAxe(page);
  await new Promise(resolve => setTimeout(resolve, Math.max(0, 750 - (performance.now() - begin))));
  const b = await page.screenshot(visualShotOptions);
  await pixelWitness(page, 'passive', a, b);
  expect(b.equals(a), 'm3_passive_neutral_raster_drift').toBe(true);
}

type A11yFinding = {
  id: string;
  impact: string;
  nodes: { target: string[]; any: { data?: { fgColor?: string; bgColor?: string; contrastRatio?: number } }[] }[];
};
type ForcedPhase = 'default_320_clear' | 'forced_original_clean' | 'forced_discrepancy_matched'
  | 'forced_pixels_identical' | 'forced_reaudit_clear' | 'forced_styles_restored' | 'forced_negative_detected'
  | 'forced_measurement_focus_restored';
function forcedPhase(code: ForcedPhase) {
  process.stdout.write(`base2-m3-forced-audit:${code}\n`);
}

async function seriousAxe(page: Page): Promise<A11yFinding[]> {
  return page.evaluate(async () => {
    const axe = (window as unknown as { axe: { run(): Promise<{ violations: A11yFinding[] }> } }).axe;
    return (await axe.run()).violations.filter(({ impact }) => impact === 'critical' || impact === 'serious');
  });
}

// Freeze only focus state for the strict same-page comparison. No screenshot
// masks/tolerance. Restore exact browser-held focus, selection and scrolling.
async function withNeutralMeasurementFocus(page: Page, action: () => Promise<void>) {
  const snapshot = await page.evaluateHandle(() => {
    const element = document.activeElement;
    if (!(element instanceof HTMLElement) || element.isContentEditable ||
        (element instanceof HTMLInputElement && ['password', 'file'].includes(element.type))) {
      throw new Error('m3_measurement_unknown_focus');
    }
    const edit = element instanceof HTMLTextAreaElement || element instanceof HTMLInputElement ? element : null;
    const selection = edit && edit.selectionStart !== null && edit.selectionEnd !== null
      ? { start: edit.selectionStart, end: edit.selectionEnd, direction: edit.selectionDirection ?? 'none' } : null;
    const scrolls: { node: HTMLElement; left: number; top: number }[] = [];
    for (let node: HTMLElement | null = element; node && node !== document.scrollingElement; node = node.parentElement) {
      if (node.scrollTop || node.scrollLeft || node.scrollHeight > node.clientHeight || node.scrollWidth > node.clientWidth)
        scrolls.push({ node, left: node.scrollLeft, top: node.scrollTop });
    }
    return { element, edit, selection, scrolls, x: scrollX, y: scrollY };
  });
  try {
    await page.evaluate(({ element, x, y, scrolls }) => {
      if (element !== document.body) element.blur();
      if (document.activeElement !== document.body || scrollX !== x || scrollY !== y ||
          scrolls.some(s => s.node.scrollLeft !== s.left || s.node.scrollTop !== s.top)) {
        throw new Error('m3_measurement_focus_not_neutral');
      }
    }, snapshot);
    await action();
  } finally {
    try {
      const restored = await page.evaluate(({ element, edit, selection, scrolls, x, y }) => {
        if (!element.isConnected || scrolls.some(s => !s.node.isConnected)) return false;
        if (element !== document.body) element.focus({ preventScroll: true });
        if (selection && edit) edit.setSelectionRange(selection.start, selection.end, selection.direction);
        for (const s of scrolls) {
          if (s.node.scrollLeft !== s.left || s.node.scrollTop !== s.top)
            s.node.scrollTo({ left: s.left, top: s.top, behavior: 'instant' });
        }
        if (scrollX !== x || scrollY !== y) scrollTo({ left: x, top: y, behavior: 'instant' });
        return document.activeElement === element && scrollX === x && scrollY === y
          && scrolls.every(s => s.node.scrollLeft === s.left && s.node.scrollTop === s.top)
          && (!selection || (edit && edit.selectionStart === selection.start && edit.selectionEnd === selection.end
            && edit.selectionDirection === selection.direction));
      }, snapshot);
      expect(restored, 'm3_measurement_focus_scroll_restore').toBe(true);
      forcedPhase('forced_measurement_focus_restored');
    } finally { await snapshot.dispose(); }
  }
}

async function isolatedForcedNegative() {
  // Different browser process/context, no mutation of the audited site page,
  // no network, cookies or imported site data. Same pinned engine, scheme,
  // palette, authored text-fill discrepancy and whole axe bundle.
  const auditBrowser = await chromium.launch();
  try {
    const context = await auditBrowser.newContext({
      ignoreHTTPSErrors: false, serviceWorkers: 'block', viewport: { width: 320, height: 920 },
    });
    try {
      await context.route('**/*', route => route.abort());
      expect((await context.cookies()).length, 'm3_forced_negative_disposable_context').toBe(0);
      const audit = await context.newPage();
      await audit.emulateMedia({ forcedColors: 'active' });
      await audit.setContent('<!doctype html><html lang="en" style="color-scheme:light dark"><title>Synthetic palette control</title><body style="background:Canvas;color:CanvasText"><main><h1>Synthetic palette control</h1><section aria-label="Lead inbox"><h2 style="color:#f4efed">Known system text contrast control</h2></section></main></body></html>');
      await audit.addScriptTag({ content: pinnedAxeSource });
      const expected = await audit.evaluate(() => {
        const h = document.querySelector('section > h2')!;
        const computed = getComputedStyle(h);
        const axe = (window as unknown as { axe: { version: string } }).axe;
        return axe.version === '4.9.1' && matchMedia('(forced-colors: active)').matches
          && computed.color === 'rgb(0, 0, 0)' && computed.forcedColorAdjust === 'auto'
          && computed.getPropertyValue('-webkit-text-fill-color') === 'rgb(244, 239, 237)'
          && getComputedStyle(document.body).backgroundColor === 'rgb(255, 255, 255)';
      });
      expect(expected, 'm3_forced_negative_wrong_palette').toBe(true);
      const before = await seriousAxe(audit);
      expect(before.length, 'm3_forced_negative_expected_discrepancy').toBe(1);
      expect(before[0].id, 'm3_forced_negative_expected_discrepancy').toBe('color-contrast');
      expect(before[0].nodes.length, 'm3_forced_negative_expected_discrepancy').toBe(1);
      const image = await audit.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide' });
      await audit.locator('section > h2').evaluate(h => {
        (h as HTMLElement).style.setProperty('-webkit-text-fill-color', getComputedStyle(h).color, 'important');
      });
      expect((await audit.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide' })).equals(image),
        'm3_forced_negative_palette_pixels_changed').toBe(true);
      expect((await seriousAxe(audit)).length, 'm3_forced_negative_palette_measurement').toBe(0);
      await genuineForcedNegative(audit);
    } finally { await context.close(); }
  } finally { await auditBrowser.close(); }
}

async function genuineForcedNegative(page: Page) {
  // Genuine poor forced-color contrast must still be detected unmodified.
  // This temporary synthetic reference never exists during a pass measurement.
  let inserted = false;
  try {
    await page.evaluate(() => {
      const id = 'm3-fixture-deliberate-low-contrast';
      if (document.getElementById(id)) throw new Error('m3_forced_negative_collision');
      const control = document.createElement('p');
      control.id = id;
      control.textContent = 'Synthetic contrast control';
      control.style.cssText = 'forced-color-adjust:none;color:#e0e0e0;background:#fff;font:16px sans-serif;';
      document.querySelector('section[aria-label="Lead inbox"]')!.appendChild(control);
    });
    inserted = true;
    const observed = await seriousAxe(page);
    expect(observed.length, 'm3_forced_negative_other_rule').toBe(1);
    expect(observed[0].nodes.length, 'm3_forced_negative_other_target').toBe(1);
    const controlFound = observed.some(rule => rule.id === 'color-contrast' &&
      rule.nodes.some(n => n.target.length === 1 && n.target[0] === '#m3-fixture-deliberate-low-contrast'
        && (n.any[0]?.data?.contrastRatio ?? 20) < 4.5));
    expect(controlFound, 'm3_forced_genuine_negative_missed').toBe(true);
    forcedPhase('forced_negative_detected');
  } finally {
    if (inserted) await page.evaluate(() => document.getElementById('m3-fixture-deliberate-low-contrast')?.remove());
  }
}

// Review-only path for one exact pinned Chromium/axe discrepancy. Do not
// accept authored fill, authored contrast, unknown elements, or another rule.
async function forcedContrastPreflight(page: Page) {
  await page.emulateMedia({ forcedColors: 'active' });
  const original = await seriousAxe(page);
  if (!original.length) {
    forcedPhase('forced_original_clean');
  } else {
    expect(original.length, 'm3_forced_unknown_rule').toBe(1);
    expect(original[0].id, 'm3_forced_unknown_rule').toBe('color-contrast');
    const nodes = original[0].nodes;
    expect(nodes.length, 'm3_forced_target_count').toBeGreaterThan(0);
    expect(nodes.length, 'm3_forced_target_count').toBeLessThanOrEqual(40);
    const safe = nodes.map((node) => {
      const sample = node.any[0]?.data;
      return { target: node.target, fg: sample?.fgColor, bg: sample?.bgColor, ratio: sample?.contrastRatio };
    });

    const verified = await page.evaluate((samples) => {
      const lead = document.querySelector('section[aria-label="Lead inbox"]');
      const details = lead?.querySelector('section[aria-label="Lead details"]');
      if (!lead || !details || document.documentElement.dataset.theme !== 'obsidian'
          || !matchMedia('(forced-colors: active)').matches) return null;
      const axe = (window as unknown as { axe: { version: string } }).axe;
      if (axe.version !== '4.9.1') return null;

      // CSSOM reports the product index's ::file-selector-button all:revert
      // expansion. It cannot apply to any admitted target below. Anything else,
      // including inaccessible CSS, is unknown and fails closed.
      function noAuthorFill(rules: CSSRuleList): boolean {
        return Array.from(rules).every((rule) => {
          if (rule instanceof CSSStyleRule &&
              (rule.style.getPropertyValue('-webkit-text-fill-color') || rule.cssText.includes('-webkit-text-fill-color'))) {
            return rule.selectorText === '::file-selector-button';
          }
          return !('cssRules' in rule) || noAuthorFill((rule as CSSGroupingRule).cssRules);
        });
      }
      try {
        if (!Array.from(document.styleSheets).every(sheet => noAuthorFill(sheet.cssRules))) return null;
      } catch { return null; }
      if (document.querySelector('[style*="-webkit-text-fill-color"], svg [fill] text, svg text[fill]')) return null;

      const leadTargets = [
        ':scope > header > h2', ':scope > header > h2 + p',
        '.gap-4 > label', '.gap-4 > label > select',
        'form.items-end > label', 'form.items-end > label > input[type="search"]',
        'form.items-end > button[type="submit"]',
        'ul[aria-label="Lead results"] > li > button[type="button"]',
        'ul[aria-label="Lead results"] > li > span',
      ];
      const detailTargets = [
        ':scope > h3', ':scope > h4', ':scope > p',
        'dl[aria-label="Submitted form fields"] > div > dt',
        'dl[aria-label="Submitted form fields"] > div > dd',
        ':scope > ul > li > p',
        'fieldset > legend', 'fieldset > label', 'fieldset > label > select',
        'fieldset > label > textarea',
      ];
      const allowed = new Set([
        ...lead.querySelectorAll(leadTargets.join(',')),
        ...details.querySelectorAll(detailTargets.join(',')),
      ]);
      if (!allowed.size || getComputedStyle(document.body).backgroundColor !== 'rgb(255, 255, 255)') return null;
      const seen = new Set<Element>();
      const accepted: { selector: string; style: string | null }[] = [];
      for (const sample of samples) {
        if (sample.target.length !== 1 || typeof sample.target[0] !== 'string' || sample.target[0].length > 160) return null;
        const selector = sample.target[0];
        const found = document.querySelectorAll(selector);
        const node = found[0];
        if (found.length !== 1 || !allowed.has(node) || seen.has(node)) return null;
        const style = getComputedStyle(node);
        if (style.forcedColorAdjust !== 'auto' || style.color !== 'rgb(0, 0, 0)'
            || style.getPropertyValue('-webkit-text-fill-color') !== 'rgb(244, 239, 237)'
            || style.getPropertyValue('-webkit-text-stroke-width') !== '0px'
            || sample.bg !== '#ffffff'
            || !['#f4efed', '#f6f2f1'].includes(sample.fg ?? '')
            || ![1.11, 1.14].includes(sample.ratio ?? 0)) return null;
        for (let e: Element | null = node; e && e !== document.documentElement; e = e.parentElement) {
          const backdrop = getComputedStyle(e);
          // The glass action can paint translucent white (0.4); over the
          // verified white Canvas, that still composites to exactly white.
          // Do not admit a chromatic/gray backdrop or a painted image.
          const whiteOrClear = backdrop.backgroundColor === 'rgb(255, 255, 255)'
            || backdrop.backgroundColor === 'rgba(0, 0, 0, 0)'
            || /^rgba\(255, 255, 255, (?:0(?:\.\d+)?|1)\)$/.test(backdrop.backgroundColor);
          if (!whiteOrClear || backdrop.backgroundImage !== 'none') return null;
        }
        seen.add(node);
        accepted.push({ selector, style: node.getAttribute('style') });
      }
      return accepted;
    }, safe);
    expect(verified?.length, 'm3_forced_unverified_target').toBe(nodes.length);
    forcedPhase('forced_discrepancy_matched');
    const shot = () => page.screenshot(visualShotOptions);
    const baseline = await shot();
    try {
      await page.evaluate((targets) => {
        for (const { selector } of targets) {
          const node = document.querySelector<HTMLElement>(selector);
          if (!node || node.style.getPropertyValue('-webkit-text-fill-color')) throw new Error('m3_forced_mutation_blocked');
          node.style.setProperty('-webkit-text-fill-color', 'rgb(0, 0, 0)', 'important');
        }
      }, verified!);
      // No image escapes memory, no baseline/pixel tolerance is introduced.
      const adjusted = await shot();
      await pixelWitness(page, 'adjusted', baseline, adjusted);
      expect(adjusted.equals(baseline), 'm3_forced_render_changed').toBe(true);
      forcedPhase('forced_pixels_identical');
      expect((await seriousAxe(page)).length, 'm3_forced_remaining_axe').toBe(0);
      forcedPhase('forced_reaudit_clear');
    } finally {
      await page.evaluate((targets) => {
        for (const { selector, style } of targets) {
          const node = document.querySelector(selector);
          if (!node) throw new Error('m3_forced_restore_missing');
          if (style === null) node.removeAttribute('style');
          else node.setAttribute('style', style);
        }
      }, verified!);
      const restored = await shot();
      await pixelWitness(page, 'restored', baseline, restored);
      expect(restored.equals(baseline), 'm3_forced_restore_pixels').toBe(true);
      forcedPhase('forced_styles_restored');
    }
  }


}

async function responsivePreflight(page: Page) {
  await page.addScriptTag({ url: new URL('/__m3_fixture__/axe.js', page.url()).href });
  await page.emulateMedia({ forcedColors: 'none' });
  for (const width of [1440, 390, 320] as const) {
    await page.setViewportSize({ width, height: 920 });
    const region = page.getByRole('region', { name: 'Lead details' });
    const checkGeometry = async () => {
      await expect(region.getByLabel('Assign to')).toBeVisible();
      expect(await region.evaluate((element) => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
    };
    await checkGeometry();
    expect((await seriousAxe(page)).length, `serious/critical accessibility violations at ${width} CSS px (normal palette)`).toBe(0);
    if (width === 320) {
      forcedPhase('default_320_clear');
      await withNeutralMeasurementFocus(page, async () => {
        await page.emulateMedia({ forcedColors: 'active' });
        await passiveVisualWitness(page);
        await forcedContrastPreflight(page);
      });
      await isolatedForcedNegative();
      await checkGeometry();
    }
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

  let visual: LaneState = 'not_run';
  let downstream: LaneState = 'not_run';
  let deliveryLane: LaneState = 'not_run';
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

      // Same guarded owner context and origin, separate document as for the
      // stale-review page. No extra login, saved credential, or fixture seed.
      // All visual CSS/focus mutations stay off the owner role workflow page.
      const visualPage = await context.newPage();
      let visualFailureLine = 0;
      try {
        const visualLead = await selectLead(visualPage, config, id);
        await expect(visualLead.getByText(savedNote, { exact: true })).toBeVisible();
        await responsivePreflight(visualPage);
        visual = 'passed';
      } catch (error) {
        visual = 'failed';
        visualFailureLine = fixedFixtureLine(error);
      } finally {
        // If isolation cannot be torn down, do not continue the write flow.
        await visualPage.close();
      }
      acceptanceLane('visual', visual, visualFailureLine);

      let downstreamFailureLine = 0;
      try {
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
      downstream = 'passed';
      } catch (error) {
        downstream = 'failed';
        downstreamFailureLine = fixedFixtureLine(error);
      }
      acceptanceLane('downstream', downstream, downstreamFailureLine);
    } finally {
      await Promise.all([colleague?.close(), ownerAdmin?.close(), ...isolatedBrowsers.map((current) => current.close())]);
    }
  }

  let deliveryFailureLine = 0;
  try {
    const delivery = await sql(config.database, { kind: 'delivery', submissionId: id });
    expect(delivery).toBe('disabled:queued:0:true');
    expect(await sql(config.database, { kind: 'emailCount', contactEmail })).toBe('0');
    checkpoint('delivery_quiet');
    deliveryLane = 'passed';
  } catch (error) {
    deliveryLane = 'failed';
    deliveryFailureLine = fixedFixtureLine(error);
  }
  acceptanceLane('delivery', deliveryLane, deliveryFailureLine);
  expect(visual === 'passed' && downstream === 'passed' && deliveryLane === 'passed',
    'm3_independent_acceptance_lanes_not_all_green').toBe(true);
});
