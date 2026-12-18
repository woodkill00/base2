'use strict';
const fs=require('node:fs'), path=require('node:path'), crypto=require('node:crypto');
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
const pngMax=32*1024*1024;
function read(root,p,max=pngMax){
 const f=path.join(root,p); if(!fs.existsSync(f))return null;
 const s=fs.lstatSync(f);if(s.isSymbolicLink()||!s.isFile()||s.size<1||s.size>max||fs.realpathSync(f)!==f)throw Error('unsafe-or-oversize-evidence');
 return fs.readFileSync(f);
}
function dimensions(b){
 if(!b||b.length<24||b.subarray(0,8).toString('hex')!=='89504e470d0a1a0a'||b.toString('ascii',12,16)!=='IHDR')throw Error('invalid-png');
 const w=b.readUInt32BE(16),h=b.readUInt32BE(20);if(!w||!h||w>8192||h>16384||w*h>33000000)throw Error('png-pixel-budget');
 return [w,h];
}
// Native Playwright 1.58.2 pixelmatch paints counted pixels opaque red.
function regionsFor(diff, expectedSize, expectedCount, decode) {
 const [w,h]=dimensions(diff);
 if(w!==expectedSize[0]||h!==expectedSize[1])throw Error('unexpected-diff-dimensions');
 const {data}=decode(diff);
 if(data.length!==4*w*h)throw Error('invalid-diff-data');
 const grid=Array.from({length:8},()=>Array(8).fill(0));
 let count=0,minX=w,minY=h,maxX=-1,maxY=-1;
 for(let y=0;y<h;y++)for(let x=0;x<w;x++){
  const i=4*(y*w+x);
  if(data[i]!==255||data[i+1]!==0||data[i+2]!==0||data[i+3]!==255)continue;
  count++;grid[Math.floor(y*8/h)][Math.floor(x*8/w)]++;
  minX=Math.min(minX,x);minY=Math.min(minY,y);maxX=Math.max(maxX,x);maxY=Math.max(maxY,y);
 }
 if(count!==expectedCount)throw Error('diff-count-does-not-match-native');
 return {matchedNativePixelCount:count, bounds:[minX,minY,maxX+1,maxY+1], grid};
}
function collect(root,caseDirs,compare,decode){
 const dirs=fs.readdirSync(caseDirs,{withFileTypes:true});
 if(dirs.length>16||dirs.some(d=>d.isSymbolicLink()))throw Error('unsafe-case-inventory');
 const paths=dirs.filter(d=>d.isDirectory()).map(d=>path.join(caseDirs,d.name));
 const pairs={'records-schema':['records','schema'],'imports-exports':['imports','exports']};
 const cases=new Map(), duplicates=new Set();
 for(const drive of paths){
  let details;
  try{
   const summary=read(drive,'workspace-release-summary.json',1048576);
   details=summary?JSON.parse(summary):null;
  }catch{continue;}
  if(!details||!Object.hasOwn(pairs,details.scenario))continue;
  if(cases.has(details.scenario)){duplicates.add(details.scenario);continue;}
  cases.set(details.scenario,{drive,details});
 }
 return Object.entries(pairs).flatMap(([pair,views])=>views.map(view=>{
  const current=cases.get(pair);
  if(!current||duplicates.has(pair))return {view,comparison:'evidence-unavailable',
    reason:duplicates.has(pair)?'duplicate-workspace-case':'missing-workspace-case'};
  const {drive,details}=current;
  const phase=typeof details.phase==='string'&&/^(?:scenario-setup|assertions-completed(?:-with-failures)?|(?:records|schema|imports|exports)-(?:forced-color-state|selected-tab|boundary-inventory|(?:border-width|border-style|contrast-ratio)-[1-9][0-9]?|screenshot|post-assert-capture|retained|keyboard-(?:focus|toggle|restore)))$/.test(details.phase)?details.phase:null;
  const controlKind=['schema-card','export-choice','form-control','tab-or-button'].includes(details.controlKind)?details.controlKind:null;
  try{
   const logical='workspace-'+view+'-chromium-high-contrast', reference=logical+'-chromium-high-contrast-linux.png';
   const from='e2e/workspace/workspace-release.spec.ts-snapshots/'+reference;
   const expected=read(root,from), expectedSize=dimensions(expected);
   const reports=Array.isArray(details?.captures)&&details.scenario===pair?
     details.captures.filter(x=>x.view===view&&x.reference===logical+'.png'&&['passed','failed'].includes(x.comparison)): [];
   const natives=[logical+'-actual.png',logical+'-chromium-high-contrast-linux-actual.png'].map(f=>read(drive,f)).filter(Boolean);
   if(natives.length>1)throw Error('ambiguous-native-image');
   const actual=natives[0]??read(drive,'workspace-'+view+'-post-assert.png');
   const control=details?.forcedColorControls?.[view], n=control?.count, ratio=control?.minimumRatio;
   const forcedColorBoundary=Number.isInteger(n)&&n>4&&n<=100&&Number.isFinite(ratio)&&ratio>=3&&ratio<=21?
     {count:n,minimumRatio:ratio}:null;
   const item={view,reference,phase,controlKind,expectedSize,expectedSha256:sha(expected),forcedColorBoundary,
     keyboardFocusVerified:details?.keyboardFocusVerified===true,
     nativeStillVerdict:reports.length===1?reports[0].comparison:'unavailable',
     actualKind:natives.length?'playwright-assertion':actual?'separate-post-assert-capture':'unavailable'};
   if(!actual)return {...item,comparison:'actual-image-missing'};
   const actualSize=dimensions(actual);
   const diff=compare(actual,expected,{threshold:.2,maxDiffPixelRatio:.01});
   const mismatch=String(diff?.errorMessage??'').match(/(\d+) pixels? \(ratio ([\d.]+) of all image pixels\)/i);
   let pixelRegions=null, pixelRegionsStatus='not-applicable';
   if(natives.length&&Buffer.isBuffer(diff?.diff)&&mismatch&&expectedSize.join()===actualSize.join()){
    try{pixelRegions=regionsFor(diff.diff,actualSize,Number(mismatch[1]),decode);pixelRegionsStatus='verified';}
    catch(e){pixelRegionsStatus='unavailable';}
   }
   return {...item,pixelRegions,pixelRegionsStatus,actualSize,actualSha256:sha(actual),comparison:!diff?'within-existing-threshold':expectedSize.join()!==actualSize.join()?'dimensions-differ':'pixels-differ',
     differingPixels:mismatch?Number(mismatch[1]):null, differingRatio:mismatch?Number(mismatch[2]):null,
     diffSha256:Buffer.isBuffer(diff?.diff)?sha(diff.diff):null};
  }catch(e){return {view,phase,comparison:'evidence-unavailable',reason:/^[a-z-]{1,70}$/.test(e.message)?e.message:'invalid-capture'};}
 }));
}
if(require.main===module){
 const [, , root0,cases0,nativeExit]=process.argv; const root=fs.realpathSync(root0);
 const compare=require(path.join(root,'node_modules/playwright-core/lib/server/utils/comparators.js')).getComparator('image/png');
 const decode=require(path.join(root,'node_modules/playwright-core/lib/utilsBundle.js')).PNG.sync.read;
 let rows, reason=null;
 try{rows=collect(root,fs.realpathSync(cases0),compare,decode);}
 catch(e){rows=[];reason=/^[a-z-]{1,70}$/.test(e.message)?e.message:'capture-unavailable';}
 console.log(JSON.stringify({kind:'workspace-high-contrast-still-evidence',nativeExit:Number(nativeExit),rows,reason}));
 if(rows.length!==4||rows.some(x=>!x.actualSha256))process.exitCode=2;
}
module.exports={collect,dimensions,regionsFor};
