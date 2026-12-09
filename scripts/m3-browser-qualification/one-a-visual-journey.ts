import { randomUUID } from 'node:crypto';
import { source as pinnedAxeSource } from 'axe-core';
import { verifyLocalTls } from './lead-inbox-local-tls.mjs';
import { afterStrictVisualFailure } from './visual-post-failure-discriminator';
import { lookAtMatchedMirror } from './visual-mirror-admission';
import { chromium, expect, type Browser, type Page, type Response } from '@playwright/test';

type Config = { origin: URL; pin: string; wrongPin: string; ownerPassword: string };
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const visualShotOptions = { fullPage:true, animations:'disabled', caret:'hide' } as const;
type PixelState = 'equal'|'encoder_only'|'changed_inside'|'changed_outside'|'changed_mixed'|'dimensions'|'unavailable';
const forceCodes: ForcedPhase[] = [];
const pixelCodes: {phase:'passive'|'adjusted'|'restored',disposition:PixelState,count:number}[] = [];
const checkedWidths: number[] = [];
let afterFailure: unknown = null;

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
  pixelCodes.push({phase,disposition,count:Math.min(count,8_000_000)});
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
  forceCodes.push(code);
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

async function isolatedForcedNegative(auditBrowser: Browser) {
  // Different browser process/context, no mutation of the audited site page,
  // no network, cookies or imported site data. Same pinned engine, scheme,
  // palette, authored text-fill discrepancy and whole axe bundle.
  {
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
  }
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
      try {
        expect(restored.equals(baseline), 'm3_forced_restore_pixels').toBe(true);
      } catch (strictFailure) {
        try { afterFailure = await afterStrictVisualFailure(page, { width:320, forced:true },
          { baseline, firstRestored:restored }); }
        catch { afterFailure = { scope:'m3_post_failed_restore', strict_still_failed:true, unavailable:true }; }
        throw strictFailure;
      }
      forcedPhase('forced_styles_restored');
    }
  }


}


async function responsivePreflight(page: Page, lane: 'passive' | 'restore') {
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
        if (lane === 'passive') await passiveVisualWitness(page);
        else await forcedContrastPreflight(page);
      });
      await checkGeometry();
    }
    checkedWidths.push(width);
  }
  await page.emulateMedia({ forcedColors: 'none' });
  await page.setViewportSize({ width: 1440, height: 920 });
}



async function diagnoseFineSeparate(scope: Awaited<ReturnType<typeof renderedContext>>, config:Config,
  id:string, message:string, note:string, authoritative:unknown) {
  const strict=authoritative as {pixels?:Array<{phase:string;disposition:string;count:number}>;
    after?:{first?:{png_equal?:boolean;decoded_changed?:number;
    dimensions_equal?:boolean;overflow?:boolean;overlaps?:Record<string,number>}}};
  const first=strict?.after?.first;
  if(first?.png_equal!==false||first.dimensions_equal!==true||first.overflow!==false||
      first.decoded_changed!==9||first.overlaps?.details_other!==9||
      Object.entries(first.overlaps).some(([key,count])=>key!=='details_other'&&count!==0)||
      !strict.pixels?.some(p=>p.phase==='restored'&&p.disposition==='changed_inside'&&p.count===9))
    return {status:'not_comparable'};
  let page:Page|undefined;
  try {
    page=await scope.newPage();
    const selected=await selectLead(page,config,id);
    await expect(selected.getByText(note,{exact:true})).toBeVisible();
    await expect(selected.getByText(message,{exact:true})).toBeVisible();
    await expect(selected.getByText(/In progress.*Me/)).toBeVisible();
    const current=new URL(page.url());
    if(current.origin!==config.origin.origin||current.pathname!=='/workspace/leads')return {status:'not_comparable'};
    if(!await page.evaluate(()=>document.documentElement.dataset.theme==='obsidian'))return {status:'not_comparable'};
    await page.addScriptTag({url:new URL('/__m3_fixture__/axe.js',page.url()).href});
    await page.emulateMedia({forcedColors:'none'});
    for(const width of [1440,390,320] as const){
      await page.setViewportSize({width,height:920});
      await expect(selected.getByLabel('Assign to')).toBeVisible();
      if(await selected.evaluate(el=>el.scrollWidth-el.clientWidth)>1||
         await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)>1||
         (await seriousAxe(page)).length) return {status:'not_comparable'};
    }
    const holder:{result:Awaited<ReturnType<typeof lookAtMatchedMirror>>|null}={result:null};
    const mirrorPage=page;
    await withNeutralMeasurementFocus(mirrorPage,async()=>{
      await mirrorPage.emulateMedia({forcedColors:'active'});
      holder.result=await lookAtMatchedMirror(mirrorPage,()=>seriousAxe(mirrorPage));
    });
    const result=holder.result;
    if(!result||!('fine' in result)||!result.fine||!result.invariants||
       result.baseline_png_equal!==false||result.dimensions_equal!==true||
       result.adjusted_equal!==true||result.adjusted_axe_clear!==true||result.invariants.identities!==true||
       result.invariants.focus_viewport!==true||result.fine.overflow||result.fine.decoded_changed!==9||
       result.fine.coarse_details_other!==9) return {status:'not_comparable'};
    // Same bounded coarse symptom, never claim identical changed coordinates
    // or allow a separate read-only mirror result to replace strict acceptance.
    return {status:'matched_symptom',evidence:result};
  } catch {return {status:'unavailable'};}
  finally {if(page)await page.close();}
}

export async function runVisual(config: Config, quiet: (id:string,email:string)=>Promise<void>) {
  const origin = config.origin, pin=/^[A-Za-z0-9+/]{43}=$/;
  if (origin.href !== origin.origin+'/' || origin.origin !== 'https://127.0.0.1:'+origin.port
      || !origin.port || !process.env.NODE_EXTRA_CA_CERTS || !pin.test(config.pin)
      || !pin.test(config.wrongPin) || config.pin===config.wrongPin ||
      ![config.pin,config.wrongPin].every(p=>Buffer.from(p,'base64').toString('base64')===p) ||
      !/^[0-9a-f]{48}$/.test(config.ownerPassword)) throw Error('one_a_visual_scope');
  await verifyLocalTls(origin.origin,config.pin);
  if (await verifyLocalTls(origin.origin,config.wrongPin).then(()=>true,()=>false)) throw Error('one_a_visual_wrong_pin');

  const launchEnv: Record<string,string> = {};
  for(const key of ['PATH','HOME','LANG','LC_ALL','TMPDIR']) {
    const value=process.env[key]; if(value)launchEnv[key]=value;
  }
  const browser=await chromium.launch({env:launchEnv,args:['--ignore-certificate-errors-spki-list='+config.pin]});
  const scope=await renderedContext(browser,origin).catch(async()=>{await browser.close();throw Error('one_a_visual_context');});
  const marker=randomUUID(), contactEmail=`lead-${marker}@example.invalid`;
  const message=`Synthetic M3 contact ${marker}`, savedNote=`Synthetic private note ${marker}`;
  let id='',received=false;
  const lanes={fixture:'not_run',passive:'not_run',restore:'not_run',negative:'not_run',quiet:'not_run',browser_cleanup:'not_run'};
  const witness: Record<string,unknown> = {};
  let first:string|null=null;
  const record=(code:string)=>{ first ??= code; };
  try {
    try {
      const page=await scope.newPage();
  await page.goto(new URL('/contact', config.origin).href);
  await page.getByRole('textbox', { name: 'Name', exact: true }).fill('Synthetic pilot contact');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill(contactEmail);
  await page.getByRole('textbox', { name: 'Message', exact: true }).fill(message);
  const [receiptResponse] = await Promise.all([
    page.waitForResponse(responseIs(config.origin, '/api/forms/contact', 'POST')),
    page.getByRole('button', { name: 'Send message', exact: true }).click(),
  ]);
  expect(receiptResponse.status()).toBe(202);
  id = (await receiptResponse.json()).id;
  expect(id).toMatch(UUID);
  received = true;
  await expect(page.getByText('Your message was received.', { exact: true })).toBeVisible();


      await loginPage(page,origin,'owner@example.invalid',config.ownerPassword);
      const detail=await selectLead(page,config,id);
      await expect(detail.getByText(message,{exact:true})).toBeVisible();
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


      await page.close();
      lanes.fixture='passed';
    } catch { lanes.fixture='failed'; record('fixture_state'); }
    if(lanes.fixture==='passed'){
      for(const lane of ['passive','restore'] as const){
        let page: Page | undefined;
        forceCodes.length=0; pixelCodes.length=0; checkedWidths.length=0; afterFailure=null;
        try {
          page=await scope.newPage();
          const detail=await selectLead(page,config,id);
          await expect(detail.getByText(savedNote,{exact:true})).toBeVisible();
          await expect(detail.getByText(message,{exact:true})).toBeVisible();
          await responsivePreflight(page,lane);
          lanes[lane]='passed';
        } catch {
          lanes[lane]='failed';
          record(pixelCodes.some(row=>row.phase==='restored'&&row.disposition!=='equal')
            ? 'restore_strict_png' : pixelCodes.some(row=>row.phase==='adjusted'&&row.disposition!=='equal')
              ? 'adjusted_strict_png' : pixelCodes.some(row=>row.phase==='passive'&&row.disposition!=='equal')
                ? 'passive_strict_png' : lane==='restore'?'restore_geometry_or_axe':'passive_geometry_or_axe');
        } finally {
          witness[lane]={codes:[...forceCodes],pixels:[...pixelCodes],widths:[...checkedWidths],after:afterFailure};
          if(page) {
            try { await page.close(); }
            catch { lanes[lane]='failed';record('visual_page_cleanup'); }
          }
        }
      }
      const restoredWitness = witness.restore as {pixels?:Array<{phase?:string;disposition?:string}>};
      if(lanes.restore==='failed'&&restoredWitness?.pixels?.some(
            item=>item.phase==='restored'&&item.disposition!=='equal')) {
        try{witness.mirror=await diagnoseFineSeparate(scope,config,id,message,savedNote,witness.restore);}
        catch{witness.mirror={status:'unavailable'};}
      }
      // Distinct no-cookie/no-network page in the already pinned browser,
      // after both measured pages are closed; never repairs either score.
      forceCodes.length=0;
      try { await isolatedForcedNegative(browser);lanes.negative='passed'; }
      catch { lanes.negative='failed';record('genuine_negative_control'); }
      witness.negative=[...forceCodes];
    }
  } finally {
    if(received){
      try {await quiet(id,contactEmail);lanes.quiet='passed';}
      catch {lanes.quiet='failed';record('quiet_delivery');}
    }
    const settled=await Promise.allSettled([scope.close()]);
    try { await browser.close();lanes.browser_cleanup=settled[0].status==='fulfilled'?'passed':'failed';}
    catch {lanes.browser_cleanup='failed';}
    if(lanes.browser_cleanup!=='passed')record('browser_cleanup');
  }
  return {scope:'m3_one_a_visual_only',actual_400_percent:false,first_failed_phase:first,lanes,witness};
}
