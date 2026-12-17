'use strict';
const fs=require('node:fs'), path=require('node:path');
const profiles=['400-zoom','compact','desktop','high-contrast','landscape-touch','large-text','light','phone-dpr3','reduced-motion','rtl','tablet','ultrawide'].map(x=>'chromium-'+x);
const sig=Buffer.from('89504e470d0a1a0a','hex');
function directory(p){ try { const s=fs.lstatSync(p);return s.isDirectory()&&!s.isSymbolicLink(); } catch { return false; } }
function png(file){
 const s=fs.lstatSync(file);
 if(!s.isFile()||s.isSymbolicLink()||s.size<24||s.size>28_000_000)throw Error('unsafe PNG');
 const b=fs.readFileSync(file);
 if(!b.subarray(0,8).equals(sig)||b.readUInt32BE(8)!==13||b.subarray(12,16).toString()!=='IHDR')throw Error('invalid PNG');
 const size=[b.readUInt32BE(16),b.readUInt32BE(20)];
 if(size.some(n=>n<1||n>16384)||size[0]*size[1]>30_000_000)throw Error('oversize PNG');
 return {b,size};
}
function summarize(root,reference,cmp){
 const folders=directory(root)?fs.readdirSync(root).filter(x=>directory(path.join(root,x))):[];
 if(folders.length>500)throw Error('result inventory over bound');
 return {kind:'media-library-independent-still-diagnostic',nativeVerdict:'not-inferred',rows:profiles.map(project=>{
  const row={project,result:'not-observed',expected:null,actual:null};
  try{
   const expected=png(path.join(reference,'media-library-'+project+'-'+project+'-linux.png'));
   row.expected=expected.size;
   const matches=folders.filter(f=>f.endsWith('-'+project)).map(f=>path.join(root,f,'current-media-library.png')).filter(f=>{
    try{fs.lstatSync(f);return true;}catch(e){if(e.code==='ENOENT')return false;throw e;}
   });
   if(matches.length>1){row.result='duplicate-capture';return row;}
   if(!matches.length)return row;
   const actual=png(matches[0]); row.actual=actual.size;
   if(actual.size.some((x,i)=>x!==expected.size[i]))row.result='dimension-mismatch';
   else row.result=cmp(actual.b,expected.b,{maxDiffPixelRatio:.01})?'pixel-mismatch':'pixels-match-diagnostic';
  }catch{row.result='invalid-or-unavailable-evidence';}
  return row;
 })};
}
if(require.main===module){
 const app=path.join(process.cwd(),'react-app');
 const cmp=require(path.join(app,'node_modules/playwright-core/lib/server/utils/comparators.js')).getComparator('image/png');
 const out=summarize(path.join(app,'test-results'),path.join(app,'e2e/media/media-release.spec.ts-snapshots'),cmp);
 const safe=JSON.stringify(out)+'\n';console.log(safe.trim());
 fs.writeFileSync(path.join(process.argv[2],'library-still-summary.json'),safe,{flag:'wx',mode:0o600});
}
module.exports={summarize,png};
