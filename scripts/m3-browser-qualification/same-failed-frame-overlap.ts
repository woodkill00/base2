/** Read-only post-failure context for the SAME original before/restored frames.
 * No acceptance logic, recapture, tolerances, masks, persisted images or CSS writes.
 */
import type { Page } from '@playwright/test';

type Pixel = { ordinal?: string; png_equal: boolean; dimensions_equal: boolean;
  decoded_changed:number|null; overflow:boolean; overlaps: Record<string,number> };
const MAX_PNG=2_097_152, MAX_PIXELS=4_000_000, MAX_COUNT=4096;
const EMPTY=Object.freeze({scope:'same_failed_frames_post_geometry',status:'unavailable'} as const);

export async function sameFailedFrameOverlap(page:Page, before:Buffer, restored:Buffer,
    previouslyAdmitted:readonly string[], authoritative:Pixel) {
  if(before.equals(restored)||authoritative.png_equal!==false||authoritative.dimensions_equal!==true||
     authoritative.overflow!==false||authoritative.decoded_changed!==9||
     authoritative.overlaps.details_other!==9||
     Object.entries(authoritative.overlaps).some(([k,v])=>k!=='details_other'&&v!==0)||
     previouslyAdmitted.length===0||previouslyAdmitted.length>40||
     previouslyAdmitted.some(k=>typeof k!=='string'||!k.length||k.length>160)||
     new Set(previouslyAdmitted).size!==previouslyAdmitted.length) return EMPTY;
  const valid=(x:Buffer)=>x.length>=24&&x.length<=MAX_PNG&&x.subarray(0,8).toString('hex')==='89504e470d0a1a0a'&&
    x.toString('ascii',12,16)==='IHDR'&&x.readUInt32BE(16)>0&&x.readUInt32BE(20)>0&&
    x.readUInt32BE(16)*x.readUInt32BE(20)<=MAX_PIXELS;
  if(!valid(before)||!valid(restored))return EMPTY;
  try{
    const result=await page.evaluate(async ({a,b,admitted,cap,maxPixels})=>{
      type Box=[number,number,number,number];
      if(innerWidth!==320||devicePixelRatio!==1||
         document.documentElement.dataset.theme!=='obsidian'||document.activeElement!==document.body||
         !matchMedia('(forced-colors: active)').matches||location.pathname!=='/workspace/leads')return null;
      const lead=document.querySelector('section[aria-label="Lead inbox"]');
      const root=lead?.querySelector('section[aria-label="Lead details"]');
      if(!lead||!root||document.querySelectorAll('section[aria-label="Lead details"]').length!==1)return null;
      const view=[innerWidth,innerHeight,devicePixelRatio,scrollX,scrollY,document.activeElement===document.body];
      const listed=admitted.map(selector=>[...document.querySelectorAll(selector)]);
      if(listed.some(a=>a.length!==1||!lead.contains(a[0]))||
         new Set(listed.map(a=>a[0])).size!==listed.length) return null;
      const box=(r:DOMRect):Box=>[r.left+scrollX,r.top+scrollY,r.right+scrollX,r.bottom+scrollY];
      const direct=(element:Element):Box[]=>[...element.childNodes].filter(x=>x.nodeType===Node.TEXT_NODE).flatMap(node=>{
        const range=document.createRange();range.selectNodeContents(node);return [...range.getClientRects()].map(box);
      });
      const elems=(selector:string)=>[...root.querySelectorAll(selector)];
      const text=(selector:string)=>elems(selector).flatMap(direct);
      const controls=(selector:string)=>elems(selector).flatMap(node=>[...node.getClientRects()].map(box));
      const groups={
        admitted_text:listed.flatMap(([node])=>root.contains(node)?direct(node):[]),
        title_text:text(':scope > h3'),
        summary_text:text(':scope > p:not([role="status"])'),
        notes_heading_text:text(':scope > h4'),
        status_notice_text:text(':scope > [role="status"]'),
        legend_text:text(':scope > form > fieldset > legend'),
        assignment_label_text:text(':scope > form > fieldset > label:has(>select)'),
        status_label_text:text(':scope > form > fieldset > label:has(>input[type="checkbox"])'),
        editor_label_text:text(':scope > form > fieldset > label:has(>textarea)'),
        native_select:controls(':scope > form > fieldset > label > select'),
        native_checkbox:controls(':scope > form > fieldset > label > input[type="checkbox"]'),
        native_editor:controls(':scope > form > fieldset > label > textarea'),
        save_button:controls(':scope > form > fieldset > button[type="submit"]'),
      };
      if(Object.values(groups).some(rects=>rects.length>64))return null;
      const broad=[...root.querySelectorAll('textarea,select,dl[aria-label="Submitted form fields"],:scope > ul')]
        .map(n=>box(n.getBoundingClientRect()));
      if(broad.length>64)return null;
      const bounds=box(root.getBoundingClientRect());
      const contains=(r:Box,x:number,y:number)=>x>=r[0]&&x<r[2]&&y>=r[1]&&y<r[3];
      const zero=Object.fromEntries([...Object.keys(groups),'unattributed_interior','outside'].map(k=>[k,0]));
      const read=(s:string)=>createImageBitmap(new Blob([Uint8Array.from(atob(s),v=>v.charCodeAt(0))],{type:'image/png'}));
      const first=await read(a);
      try{
        const last=await read(b);
        try{
          if(first.width!==last.width||first.height!==last.height||
             (first.width!==320&&first.width!==321)||first.height<1||first.width*first.height>maxPixels) return null;
          const cv=new OffscreenCanvas(first.width,first.height);
          const ctx=cv.getContext('2d',{willReadFrequently:true});if(!ctx)return null;
          const rgba=(i:ImageBitmap)=>{
            ctx.clearRect(0,0,cv.width,cv.height);ctx.drawImage(i,0,0);
            return new Uint32Array(ctx.getImageData(0,0,cv.width,cv.height).data.buffer);
          };
          const original=rgba(first), now=rgba(last);
          let count=0,coarseDetailsOther=0;
          for(let i=0;i<original.length;i++){
            if(original[i]===now[i])continue;
            if(count===cap)return null;
            count++;
            const x=i%cv.width+.5,y=Math.floor(i/cv.width)+.5;
            if(!contains(bounds,x,y)){zero.outside++;continue;}
            if(!broad.some(r=>contains(r,x,y)))coarseDetailsOther++;
            let hit=false;
            for(const [label,rects] of Object.entries(groups)) {
              if(rects.some(r=>contains(r,x,y))){zero[label]++;hit=true;}
            }
            if(!hit)zero.unattributed_interior++;
          }
          const later=[innerWidth,innerHeight,devicePixelRatio,scrollX,scrollY,document.activeElement===document.body];
          if(JSON.stringify(later)!==JSON.stringify(view)||
             root!==document.querySelector('section[aria-label="Lead details"]')||
             JSON.stringify(box(root.getBoundingClientRect()))!==JSON.stringify(bounds))return null;
          return {decoded_changed:count,coarse_details_other:coarseDetailsOther,overlaps:zero};
        }finally{last.close();}
      }finally{first.close();}
    },{a:before.toString('base64'),b:restored.toString('base64'),admitted:previouslyAdmitted,cap:MAX_COUNT,maxPixels:MAX_PIXELS});
    if(!result||result.decoded_changed!==9||result.coarse_details_other!==9||result.overlaps.outside!==0)return EMPTY;
    return {scope:'same_failed_frames_post_geometry',status:'observed',...result} as const;
  }catch{return EMPTY;}
}
