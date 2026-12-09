/** Post-failure discriminator only, never an acceptance oracle. */
import type { Page } from '@playwright/test';
import { sameFailedFrameOverlap } from './same-failed-frame-overlap';

const OPTIONS = { fullPage: true, animations: 'disabled', caret: 'hide' } as const;
const LIMIT = 4096;
const MAX_PNG_BYTES = 16 * 1024 * 1024;
const MAX_PIXELS = 4_000_000;
const AGE = ['first', 'raf1', 'raf2'] as const;
type Ordinal = typeof AGE[number];
type Region = 'editing' | 'assignment' | 'submitted' | 'notes' | 'details_other' | 'outside';
type State = { layout: unknown; styles: unknown; fonts: unknown; focus: unknown; clocks: unknown; dpr: number };
type Witness = {
  ordinal: Ordinal;
  png_equal: boolean;
  dimensions_equal: boolean;
  decoded_changed: number | null;
  overflow: boolean;
  overlaps: Record<Region, number>;
};
type Identity = { width: 320; forced: true };
const groupNames = ['layout','styles','fonts','focus','clocks'] as const;

async function observe(page: Page): Promise<State | null> {
  return page.evaluate(() => {
    const region = document.querySelector('section[aria-label="Lead details"]');
    if (!region || innerWidth !== 320 || !matchMedia('(forced-colors: active)').matches) return null;
    const nodes = [...region.querySelectorAll('h3,h4,dt,dd,p,legend,label,select,textarea')];
    if (nodes.length > 128 || document.fonts.size > 96) return null;
    const props = ['color','-webkit-text-fill-color','opacity','forced-color-adjust','font-family',
      'font-size','font-weight','letter-spacing','line-height','background-color'] as const;
    const rect = (node: Element | Range) => {
      const r=node.getBoundingClientRect();
      return [r.x,r.y,r.width,r.height];
    };
    const safeDimensions = (node: Element) => [rect(node),node.scrollWidth,node.scrollHeight,
      node.clientWidth,node.clientHeight,node.scrollLeft,node.scrollTop];
    const active = document.activeElement;
    const input = active instanceof HTMLTextAreaElement || active instanceof HTMLInputElement;
    if (input && active instanceof HTMLInputElement && ['file','password'].includes(active.type)) return null;
    const focus = {
      class: active===document.body?'body':active instanceof HTMLTextAreaElement?'textarea':
        active instanceof HTMLInputElement?'input':active instanceof HTMLButtonElement?'button':'other',
      editable: active instanceof HTMLElement && active.isContentEditable,
      selectionCollapsed: input ? active.selectionStart===active.selectionEnd : document.getSelection()?.isCollapsed===true,
    };
    const layout = [[innerWidth,innerHeight,devicePixelRatio,scrollX,scrollY],safeDimensions(region),
      ...nodes.map(node => {
        const range=document.createRange();range.selectNodeContents(node);
        return [...safeDimensions(node),rect(range)];
      })];
    const styles = [region,...nodes].map(node => {
      const css=getComputedStyle(node);
      return [node.getAttribute('style'), ...props.map(p=>css.getPropertyValue(p))];
    });
    const fonts = [document.fonts.status,document.fonts.size,
      [...document.fonts].map(font => font.status).sort()];
    const animations = document.getAnimations(); if (animations.length>128) return null;
    const clocks = animations.map(anim=>anim.playState).sort();
    // These tuples remain in caller memory. Never return/log them from report.
    return {layout, styles, fonts, focus, clocks, dpr:devicePixelRatio};
  });
}

function equalGroups(a: State | null,b: State | null) {
  return Object.fromEntries(groupNames.map(k=>[k,!a||!b?null:JSON.stringify(a[k])===JSON.stringify(b[k])]));
}

async function decode(page: Page, ordinal: Ordinal, first: Buffer, later: Buffer): Promise<Witness> {
  if (first.length > MAX_PNG_BYTES || later.length > MAX_PNG_BYTES ||
      first.length < 24 || later.length < 24) throw Error('visual_witness_png_bound');
  const size = (buf:Buffer)=>[buf.readUInt32BE(16),buf.readUInt32BE(20)];
  if (![first,later].every(buf=>buf.subarray(0,8).toString('hex')==='89504e470d0a1a0a' &&
      buf.toString('ascii',12,16)==='IHDR')) throw Error('visual_witness_png_signature');
  const [aw,ah]=size(first),[bw,bh]=size(later);
  if (![aw,ah,bw,bh].every(Number.isSafeInteger) || !aw || !ah || !bw || !bh ||
      aw*ah>MAX_PIXELS || bw*bh>MAX_PIXELS) throw Error('visual_witness_dimension_bound');
  const pixels = await page.evaluate(async ({a,b,limit,maxPixels})=>{
    const zero={editing:0,assignment:0,submitted:0,notes:0,details_other:0,outside:0};
    const png=(data:string)=>createImageBitmap(new Blob([Uint8Array.from(atob(data),c=>c.charCodeAt(0))],{type:'image/png'}));
    const [one,two]=await Promise.all([png(a),png(b)]);
    try {
      if (one.width!==two.width || one.height!==two.height) return { dimensions_equal:false,
        decoded_changed:null,overflow:false,overlaps:zero };
      if (one.width*one.height>maxPixels) throw Error('visual_witness_bitmap_bound');
      const canvas=document.createElement('canvas');canvas.width=one.width;canvas.height=one.height;
      const ctx=canvas.getContext('2d',{willReadFrequently:true}); if(!ctx) throw Error('visual_witness_bitmap_unavailable');
      const image=(bitmap:ImageBitmap)=>{
        ctx.clearRect(0,0,canvas.width,canvas.height);ctx.drawImage(bitmap,0,0);
        return new Uint32Array(ctx.getImageData(0,0,canvas.width,canvas.height).data.buffer);
      };
      const first=image(one),second=image(two);
      const region=document.querySelector('section[aria-label="Lead details"]');if(!region) throw Error('visual_witness_region_unavailable');
      const make=(el: Element) => {
        const r=el.getBoundingClientRect(), d=devicePixelRatio;
        return [(r.left+scrollX)*d,(r.top+scrollY)*d,(r.right+scrollX)*d,(r.bottom+scrollY)*d];
      };
      const outer=make(region);
      const by={editing:'textarea',assignment:'select',submitted:'dl[aria-label="Submitted form fields"]',notes:':scope > ul'};
      const groups=Object.fromEntries(Object.entries(by).map(([key,selector])=>[key,[...region.querySelectorAll(selector)].map(make)]));
      const within=(r:number[],x:number,y:number)=>x>=r[0]&&y>=r[1]&&x<r[2]&&y<r[3];
      let count=0,overflow=false;
      for(let i=0;i<first.length;i++){
        if(first[i]===second[i])continue;
        if(count===limit){overflow=true;break;}
        count++;
        const x=(i%one.width)+0.5,y=Math.floor(i/one.width)+0.5;
        if(!within(outer,x,y)){zero.outside++;continue;}
        let hit=false;
        for(const [name,boxes] of Object.entries(groups)){
          if(boxes.some(r=>within(r,x,y))){zero[name as keyof typeof zero]++;hit=true;}
        }
        if(!hit)zero.details_other++;
      }
      return { dimensions_equal:true, decoded_changed:count,overflow,overlaps:zero };
    }finally{one.close();two.close();}
  },{a:first.toString('base64'),b:later.toString('base64'),limit:LIMIT,maxPixels:MAX_PIXELS});
  return {ordinal,png_equal:first.equals(later),...pixels};
}

function nextFrame(page: Page) {
  return page.evaluate(() => new Promise<void>((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('visual_witness_frame_unavailable')),900);
    requestAnimationFrame(()=>{clearTimeout(timer);resolve();});
  }));
}

/** Invoke only after the existing uninstrumented first restore frame rejected. */
export async function afterStrictVisualFailure(page: Page, identity: Identity,
  authoritative: { baseline: Buffer; firstRestored: Buffer }, admitted: readonly string[]) {
  if (identity.width!==320 || identity.forced!==true ||
      authoritative.firstRestored.equals(authoritative.baseline)) return null;
  const first=await observe(page);
  if (!first) return { scope:'m3_post_failed_restore', strict_still_failed:true, unavailable:true };
  const oldResult=await decode(page,'first',authoritative.baseline,authoritative.firstRestored);
  const direct_fine=await sameFailedFrameOverlap(page,authoritative.baseline,authoritative.firstRestored,admitted,oldResult);
  const observations=[];
  for (const ordinal of AGE.slice(1)) {
    await nextFrame(page);
    const image=await page.screenshot(OPTIONS);
    // Intentionally after the PNG capture. These observations cannot alter
    // the failed first frame or imply the original gate passed.
    const state=await observe(page);
    observations.push({frame:await decode(page,ordinal,authoritative.baseline,image),state:equalGroups(first,state)});
  }
  return { scope:'m3_post_failed_restore', strict_still_failed:true, first:oldResult, post:observations, direct_fine };
}

/** Auxiliary clean page only. No mutation, product auth or Axe gate changes. */
export async function passivePair(page: Page, between: () => Promise<void>) {
  const first=await page.screenshot(OPTIONS);
  const start=Date.now();
  await between();
  const rest=Math.max(0,750-(Date.now()-start)); if(rest) await new Promise(resolve=>setTimeout(resolve,rest));
  const second=await page.screenshot(OPTIONS);
  return decode(page,'first',first,second);
}

/** Optional mirrored auxiliary page only; layout reads here must never precede
 * the accepted lane's first strict restore frame. Path/colors stay private. */
export async function mirrorStatePair(page: Page, operation: () => Promise<void>) {
  const before=await observe(page);
  await operation();
  const after=await observe(page);
  return equalGroups(before,after);
}
