'use strict';
// Diagnostic only: never makes a native or approval verdict from pixel matches.
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto');
const hash = x => crypto.createHash('sha256').update(x).digest('hex');
const canon = x => Array.isArray(x) ? x.map(canon) : x && typeof x==='object' ?
  Object.fromEntries(Object.keys(x).sort().map(k => [k,canon(x[k])])) : x;
const equal = (a,b) => JSON.stringify(canon(a))===JSON.stringify(canon(b));
const states = {'workspace-records':9,'workspace-schema':13};
const azure='503b42d335a0508fb38b3ae2d143732ddf1c11c7d099bc3a102053d105c60f32';
const snap='e2e/workspace/workspace-release.spec.ts-snapshots';
const hex=/^[a-f0-9]{64}$/;
function need(ok, reason){ if (!ok) throw Error(reason); }
function read(root,name,max=1048576){
 const p=path.resolve(root,name),s=fs.lstatSync(p);
 need(p.startsWith(root+path.sep)&&fs.realpathSync(p)===p&&s.isFile()&&s.size>0&&s.size<=max,'unsafe-or-oversize-file');
 const fd=fs.openSync(p,fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK);
 try{
  const file=fs.fstatSync(fd);
  need(file.isFile()&&file.size===s.size&&file.ino===s.ino&&file.dev===s.dev,'invalid-file');
  const bytes=Buffer.alloc(file.size+1);
  const n=fs.readSync(fd,bytes,0,bytes.length,0);
  need(n===s.size,'file-changed-during-read');
  return bytes.subarray(0,n);
 }finally{fs.closeSync(fd);}
}
function stateEvidence({root,cases,id,compare,state,count}){
 const candidates=fs.readdirSync(cases,{withFileTypes:true});
 need(candidates.length<=32&&!candidates.some(x=>x.isSymbolicLink()),'unexpected-case-inventory');
 const receipt='sequence-'+state+'.json';
 const matches=candidates.filter(e=>e.isDirectory()&&fs.existsSync(path.join(cases,e.name,receipt)));
 need(matches.length===1,'missing-or-duplicate-case-receipt');
 const folder=path.join(cases,matches[0].name);
 const r=JSON.parse(read(folder,receipt));
 const ident=[r.sourceCommit,r.sourceTree,r.runId,r.attempt];
 need(r.kind==='sequence-comparison'&&r.schemaVersion===1&&r.complete===true&&equal(ident,id),'incomplete-or-wrong-receipt');
 const b=r.binding, legacy=snap+'/sequence-'+state+'-chromium-compact-linux.json';
 need(b.project==='chromium-compact'&&b.state===state&&hex.test(b.environmentHash)&&b.environmentHash!==azure&&
   b.dependencyHash==='7324a51bb803bfa5439a6256e52179dc101b4a301de98f40602da957c2789e2f','unexpected-runtime-binding');
 const exact=legacy.replace('-chromium-compact','-env-'+b.environmentHash+'-chromium-compact');
 need([legacy,exact].includes(r.referenceManifest)&&hash(read(root,r.referenceManifest))===r.referenceManifestSha256,'selected-manifest-digest');
 const az=legacy.replace('-chromium-compact','-env-'+azure+'-chromium-compact');
 const m=JSON.parse(read(root,az)), mproof=read(root,az.replace(/\.json$/,'.review.json'));
 need(hash(mproof)===m.review.recordSha256&&JSON.parse(mproof).decision==='approved-sequence','invalid-reference-review');
 const differing=Array.from(new Set([...Object.keys(b),...Object.keys(m.binding)])).filter(k=>!equal(b[k],m.binding[k])).sort();
 need(equal(differing,['environmentHash'])&&equal(b.pixelPolicy,{maxDiffPixelRatio:.01,threshold:.2}),'non-environment-binding-drift');
 need(Array.isArray(r.results)&&r.results.length===count&&m.images.length===count,'wrong-frame-count');
 let bytes=0;
 const frames=r.results.map((frame,i)=>{
  const label=i===0?'overview':String(i-1).padStart(3,'0'), name='sequence-'+state+'-'+label;
  const approved=m.images[i], actual=frame.actual;
  need(frame.index===i&&frame.label===label&&actual.file===name+'-actual.png'&&approved.name===name+'.png','frame-identity-mismatch');
  const ref=read(root,snap+'/'+name+'-chromium-compact-linux.png',28_000_000), raw=read(folder,actual.file,28_000_000);
  bytes+=ref.length+raw.length;
  need(bytes<=128*1024*1024&&hash(ref)===approved.sha256&&hash(raw)===actual.sha256,'frame-digest-or-budget');
  return {label,approvedSha256:approved.sha256,actualSha256:actual.sha256,match:!compare(raw,ref,b.pixelPolicy)};
 });
 return {state,receipt:'present',binding:b,manifestError:r.manifestError,frames,matched:frames.filter(f=>f.match).length};
}
if(require.main===module){
 const [root0,cases0,source,tree,run,attempt,exit]=process.argv.slice(2),root=fs.realpathSync(root0);
 const compare=require(path.join(root,'node_modules/playwright-core/lib/server/utils/comparators.js')).getComparator('image/png');
 need([source,tree].every(x=>/^[a-f0-9]{40}$/.test(x))&&[run,attempt].every(x=>/^[1-9][0-9]{0,19}$/.test(x))&&/^[0-9]{1,3}$/.test(exit),'wrong-run-identity');
 const rows=Object.entries(states).map(([state,count])=>{
  try{return stateEvidence({root,cases:fs.realpathSync(cases0),id:[source,tree,run,attempt],compare,state,count});}
  catch(e){return {state,receipt:'unusable',cause:/^[a-z-]{1,70}$/.test(e.message)?e.message:'capture-unavailable'};}
 });
 const matched=rows.reduce((a,r)=>a+(r.matched||0),0), complete=rows.every(r=>r.receipt==='present');
 console.log(JSON.stringify({kind:'compact-workspace-aws-comparison',source,tree,run,attempt,nativeExit:Number(exit),expected:22,matched,complete,rows}));
 if(!complete||matched!==22)process.exitCode=2;
}
module.exports={stateEvidence};
