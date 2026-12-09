/** Identical approved palette admission, for separate diagnostic mirror only. */
import {expect,type Page} from '@playwright/test';
import {executeFineMatchedMirror} from './visual-matched-fine-mirror';
type A11yFinding = {
  id: string;
  impact: string;
  nodes: {target:string[];any:{data?:{fgColor?:string;bgColor?:string;contrastRatio?:number}}[]}[];
};

export async function lookAtMatchedMirror(page:Page, wholeAxe:()=>Promise<A11yFinding[]>) {
  const original=await wholeAxe();
  if(!original.length)return { scope:'mirrored_visual_diagnostic', unavailable:true };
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

  if(!verified?.length)return { scope:'mirrored_visual_diagnostic', unavailable:true };
  return executeFineMatchedMirror(page,'matched_discrepancy_only',verified,async()=>(await wholeAxe()).length);
}
