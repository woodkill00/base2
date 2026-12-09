/** Separate synthetic mirror only; never run before/on the authoritative PNG lane. */
import type { ElementHandle, JSHandle, Page } from '@playwright/test';

type Box = readonly [number,number,number,number];
const GROUPS = ['known_text','title','status_summary','note_heading','notice_or_conflict',
  'legend','assignment_label','status_label','editor_label','native_select','native_checkbox',
  'native_editor','save_button','other_interior','outside'] as const;
type Group = typeof GROUPS[number];
type Fine = Exclude<Group,'other_interior'|'outside'>;
type Partition = Record<Fine,Box[]>;
type Geometry = { root: Box; groups: Partition; broad: Box[] };
const CAP = 4096;
const MAX_PNG = 2_097_152;
const MAX_PIXELS = 4_000_000;

function fixed(code:string): never { throw Error(code); }
function includes(box:Box,x:number,y:number) {
  return x>=box[0]&&x<box[2]&&y>=box[1]&&y<box[3];
}

/** Private geometry is never retained in the safe report. Union before/after per group. */
export function boundedFineOverlap(changed: readonly (readonly [number,number])[],
  overflow: boolean, before:Geometry, after:Geometry) {
  if (changed.length>CAP || changed.some(([x,y])=>!Number.isFinite(x)||!Number.isFinite(y))) fixed('mirror_delta_bound');
  const counts=Object.fromEntries(GROUPS.map(k=>[k,0])) as Record<Group,number>;
  let coarse_details_other=0;
  for (const [x,y] of changed) {
    if(includes(after.root,x,y)&&!after.broad.some(r=>includes(r,x,y)))coarse_details_other++;
    if (![before.root,after.root].some(r=>includes(r,x,y))) { counts.outside++;continue; }
    let match=false;
    for (const g of GROUPS) {
      if (g==='outside'||g==='other_interior')continue;
      if ([...before.groups[g],...after.groups[g]].some(r=>includes(r,x,y))){
        counts[g]++;match=true;
      }
    }
    if(!match)counts.other_interior++;
  }
  // Overlaps may intersect. 'other_interior' makes no pseudo/surface ownership claim.
  return { decoded_changed:changed.length,overflow,overlaps:counts,coarse_details_other }
}

type RefState = { inline: string | null; layout: unknown; paint: unknown; pseudo: unknown;
                  typography: unknown; native: unknown };
type Slot = { node: Element; selector: string; state: RefState };
type Mirror = { tracked: Slot[]; initial: RefState[]; before: Geometry; root: Element;
                font: unknown; flash: unknown; sample: () => { states:RefState[];geometry:Geometry;
                  font:unknown;flash:unknown; identities:boolean } | null };

export async function beginVisualMirror(page:Page, baseline:Buffer, selectors:readonly string[]) {
  if (!selectors.length || selectors.length>40 || selectors.some(k=>typeof k!=='string'||k.length>160) ||
      new Set(selectors).size!==selectors.length || baseline.length>MAX_PNG) fixed('mirror_admission_bound');
  const memo: JSHandle<Mirror|null> = await page.evaluateHandle((admitted) => {
    const main=document.querySelector('section[aria-label="Lead inbox"]');
    const root=main?.querySelector('section[aria-label="Lead details"]');
    if (!main||!root||innerWidth!==320||devicePixelRatio!==1||document.activeElement!==document.body||
        document.documentElement.dataset.theme!=='obsidian'||!matchMedia('(forced-colors: active)').matches) return null;
    const slotDefs = {
      title:':scope > h3', status_summary:':scope > p:not([role="status"])',
      note_heading:':scope > h4',notice_or_conflict:':scope > [role="status"], :scope > button',
      legend:':scope > form > fieldset > legend',
      assignment_label:':scope > form > fieldset > label:has(>select)',
      status_label:':scope > form > fieldset > label:has(>input[type="checkbox"])',
      editor_label:':scope > form > fieldset > label:has(>textarea)',
      native_select:':scope > form > fieldset > label > select',
      native_checkbox:':scope > form > fieldset > label > input[type="checkbox"]',
      native_editor:':scope > form > fieldset > label > textarea',
      save_button:':scope > form > fieldset > button[type="submit"]',
    } as const;
    const actual=admitted.map(selector=>[selector,...document.querySelectorAll(selector)] as [string,...Element[]]);
    if(actual.some(([,node,...rest])=>!node||!main.contains(node)||rest.length!==0))return null;
    const box=(rect:DOMRect):Box=>[rect.left+scrollX,rect.top+scrollY,rect.right+scrollX,rect.bottom+scrollY];
    const rects=(node:Element)=>[...node.getClientRects()].map(box);
    const textBoxes=(node:Element)=>[...node.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE).flatMap(n=>{
      const range=document.createRange();range.selectNodeContents(n);return [...range.getClientRects()].map(box);
    });
    const paintProps=['color','-webkit-text-fill-color','forced-color-adjust','background-color','background-image',
      'box-shadow','border-color','outline-color','opacity','filter','backdrop-filter','transform','appearance',
      'accent-color','visibility','content'];
    const fontProps=['font-family','font-size','font-weight','font-style','line-height','letter-spacing',
      'font-kerning','font-feature-settings','font-variation-settings','-webkit-font-smoothing'];
    const cssValues=(css:CSSStyleDeclaration,keys:string[])=>keys.map(k=>css.getPropertyValue(k));
    const refState=(node:Element):RefState=>{
      const style=getComputedStyle(node);
      return {inline:node.getAttribute('style'),
        layout:[rects(node),textBoxes(node),node.clientWidth,node.clientHeight,node.scrollTop,node.scrollLeft],
        paint:cssValues(style,paintProps), pseudo:['::before','::after'].map(tag=>cssValues(getComputedStyle(node,tag),paintProps)),
        typography:cssValues(style,fontProps),
        native:node instanceof HTMLInputElement?[node.checked,node.indeterminate,node.disabled]:
          node instanceof HTMLButtonElement||node instanceof HTMLSelectElement||node instanceof HTMLTextAreaElement?
            [node.disabled]:null};
    };
    const typed=actual.map(([selector,node])=>({node,selector,state:refState(node)}));
    if(new Set(typed.map(slot=>slot.node)).size!==typed.length)return null;
    const fixedNodes=Object.entries(slotDefs).flatMap(([name,selector])=>
      [...root.querySelectorAll(selector)].map(node=>({name,selector,node})));
    if(fixedNodes.length>32||document.fonts.size>96)return null;
    const all=[root,root.parentElement,...fixedNodes.map(s=>s.node)].filter((v):v is Element=>v!==null);
    const initial=[...typed.map(x=>x.state),...all.map(refState)];
    const font=()=>[document.fonts.status,document.fonts.size,[...document.fonts].map(f=>f.status).sort()];
    const flash=()=>[innerWidth,innerHeight,devicePixelRatio,scrollX,scrollY,document.activeElement===document.body,
      !!document.getSelection()?.isCollapsed,document.getAnimations().map(a=>a.playState).sort()];
    const geometry=():Geometry|null=>{
      const groups=Object.fromEntries(Object.keys(slotDefs).map(key=>[key,[]])) as unknown as Partition;
      groups.known_text=typed.filter(x=>root.contains(x.node)).flatMap(x=>textBoxes(x.node));
      for(const [key,selector] of Object.entries(slotDefs)) {
        const all = [...root.querySelectorAll(selector)];
        groups[key as keyof Partition]=all.flatMap(node=>key.endsWith('_label')?textBoxes(node):rects(node));
      }
      if(Object.values(groups).some(g=>g.length>64))return null;
      const broad=[...root.querySelectorAll('textarea,select,dl[aria-label="Submitted form fields"],:scope > ul')]
        .map(n=>box(n.getBoundingClientRect()));
      if(broad.length>40)return null;
      return {root:box(root.getBoundingClientRect()),groups,broad};
    };
    const before=geometry();if(!before||document.getAnimations().length>128)return null;
    const sample=()=>{
      if(!root.isConnected||document.getAnimations().length>128||document.fonts.size>96)return null;
      const now=geometry();if(!now)return null;
      const fixedLater=Object.entries(slotDefs).flatMap(([name,selector])=>
        [...root.querySelectorAll(selector)].map(node=>({name,selector,node})));
      const identities=main.querySelector('section[aria-label="Lead details"]')===root &&
        typed.every(q=>q.node.isConnected&&main.contains(q.node)&&document.querySelectorAll(q.selector).length===1
          &&document.querySelector(q.selector)===q.node) && fixedLater.length===fixedNodes.length
        && fixedNodes.every((q,i)=>q.node.isConnected&&q.node===fixedLater[i].node&&q.name===fixedLater[i].name);
      return {states:[...typed.map(q=>refState(q.node)),...all.map(refState)],geometry:now,font:font(),flash:flash(),identities};
    };
    return {tracked:typed,initial,before,root,font:font(),flash:flash(),sample};
  },selectors);
  let closed=false;
  const release=async()=>{if(!closed){closed=true;await memo.dispose();}};
  return {
    /** Invoke with the separately instrumented mirror's first post-restore frame. */
    async finish(restored: Buffer){
      try {
        if(restored.length>MAX_PNG)fixed('mirror_archive_bound');
        const compared=await memo.evaluate(privateMemo=>{
          if(!privateMemo)return null;
          const later=privateMemo.sample();
          if(!later)return null;
          const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
          const keys=['inline','layout','paint','pseudo','typography','native'] as const;
          const invariants=Object.fromEntries(keys.map(k=>[k,later.identities&&
            privateMemo.initial.every((v,i)=>same(v[k],later.states[i][k]))]));
          return {before:privateMemo.before,after:later.geometry,invariants:{...invariants,
            identities:later.identities,fonts:same(privateMemo.font,later.font),focus_viewport:same(privateMemo.flash,later.flash)}};
        });
        if(!compared)return {scope:'mirrored_visual_diagnostic',unavailable:true};
        const delta=await page.evaluate(async({before,after,cap,max})=>{
          const open=(data:string)=>createImageBitmap(new Blob([Uint8Array.from(atob(data),x=>x.charCodeAt(0))],{type:'image/png'}));
          const [a,b]=await Promise.all([open(before),open(after)]);
          try{
            if(a.width!==b.width||a.height!==b.height)return null;
            if(a.width*a.height>max||a.width<1||a.height<1)throw Error('mirror_bitmap_bound');
            const cv=new OffscreenCanvas(a.width,a.height),ctx=cv.getContext('2d',{willReadFrequently:true});
            if(!ctx)throw Error('mirror_bitmap_context');
            const raw=(bitmap:ImageBitmap)=>{
              ctx.clearRect(0,0,a.width,a.height);ctx.drawImage(bitmap,0,0);
              return new Uint32Array(ctx.getImageData(0,0,a.width,a.height).data.buffer);
            };
            const first=raw(a),last=raw(b),changed:[number,number][]=[];
            for(let i=0;i<first.length;i++)
              if(first[i]!==last[i]){
                if(changed.length===cap)return {changed,overflow:true};
                changed.push([i%a.width+0.5,Math.floor(i/a.width)+0.5]);
              }
            return {changed,overflow:false};
          }finally{a.close();b.close();}
        },{before:baseline.toString('base64'),after:restored.toString('base64'),cap:CAP,max:MAX_PIXELS});
        return {scope:'mirrored_visual_diagnostic',baseline_png_equal:baseline.equals(restored),
          invariants:compared.invariants,dimensions_equal:delta!==null,
          fine:delta===null?null:boundedFineOverlap(delta.changed,delta.overflow,compared.before,compared.after)};
      } finally {await release();}
    },
    dispose:release,
  };
}

type MatchedTarget = { selector:string; style:string|null };
type MeasureMarker = 'matched_discrepancy_only';

export async function executeFineMatchedMirror(page:Page, marker:MeasureMarker,
  verified:readonly MatchedTarget[], wholeAdjustedAxe: () => Promise<number>) {
  // Require the same separately verified strict allowlist/palette admission;
  // never take selector claims from UI, URLs, or a raw persisted audit report.
  if(marker!=='matched_discrepancy_only'||!verified.length||verified.length>40||
     verified.some(v=>typeof v.selector!=='string'||v.selector.length>160||
       !(v.style===null||typeof v.style==='string'&&v.style.length<=2048)))fixed('mirror_plan_refused');
  const opts={fullPage:true,animations:'disabled',caret:'hide'} as const;
  const baseline=await page.screenshot(opts);
  // Intentionally additional style/layout reads, on the matched mirror ONLY.
  const session=await beginVisualMirror(page,baseline,verified.map(v=>v.selector));
  let adjusted_equal=false, adjusted_axe_clear=false, failed=false, applied=false;
  try {
    try {
      await page.evaluate(targets=>{
        const nodes=targets.map(({selector,style})=>{
          const node=document.querySelector<HTMLElement>(selector);
          if(!node||node.getAttribute('style')!==style||node.style.getPropertyValue('-webkit-text-fill-color'))
            throw Error('mirror_mutation_refused');
          return node;
        });
        for(const node of nodes)node.style.setProperty('-webkit-text-fill-color','rgb(0, 0, 0)','important');
      },verified);
      applied=true;
      adjusted_equal=(await page.screenshot(opts)).equals(baseline);
      adjusted_axe_clear=(await wholeAdjustedAxe())===0;
    }catch{failed=true;}
    finally{
      if(applied)await page.evaluate(targets=>{
        for(const {selector,style} of targets){
          const node=document.querySelector(selector);
          if(!node)throw Error('mirror_restore_lost');
          if(style===null)node.removeAttribute('style');
          else node.setAttribute('style',style);
        }
      },verified);
    }
    if (failed||!adjusted_equal||!adjusted_axe_clear)
      return {scope:'mirrored_visual_diagnostic', unavailable:true};
    const restored=await page.screenshot(opts);
    const observed=await session.finish(restored);
    return {...observed,adjusted_equal,adjusted_axe_clear};
  }finally{await session.dispose();}
}
