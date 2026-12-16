'use strict';
const fs=require('node:fs'), path=require('node:path'), crypto=require('node:crypto');
const {execFileSync}=require('node:child_process');
const A=require('node:assert/strict');
const source='1ed1924ab2abb80bfdc75169e4d7363ef551d8fe';
const tree='2493545a2be2d358ebbe544f9b9023bf6bae2b92';
const parent='bd5fcac33de8bb1af2333d35feab72c619147a38';
const baseline='cfd6829656bd519f0543d9d7ae34b723abba50f7';
const dependency='3e08b93224ba510e2efbdfb383c100132631a57631626139572ba2b7d756f260';
const environment='e27489af4d49231a589cf8948e9f2862ff4f7fd014992453550138b60ad1321b';
const original='6bcac68bbc90e1086e9df38e3c9240e426033cee10c14e8f5c7ae92d4ec12178';
const sourceRun='49917800013';
const sourceJob='153848072835';
const zipDigest='c6be183bd96b8203325bd350d5a534e31209a6da653e70985a95b8f03c3af4d1';
const dirs='react-app/e2e/journeys/public-journeys.spec.ts-snapshots/';
const label='sequence-journey-contact-received';
const legacy=label+'-chromium-linux';
const exact=label+'-env-'+environment+'-chromium-linux';
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
const canonical=v=>Array.isArray(v)?'['+v.map(canonical).join(',')+']':
  v!==null&&typeof v==='object'?'{' + Object.keys(v).sort().map(k=>JSON.stringify(k)+':'+canonical(v[k])).join(',')+'}':JSON.stringify(v);
const json=(v)=>JSON.stringify(v,null,2)+'\n';
const readJson=f=>{const s=fs.lstatSync(f); A(s.isFile()&&!s.isSymbolicLink()&&s.size>0&&s.size<200000);return JSON.parse(fs.readFileSync(f));};
const digestOk=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
function decide(originalManifest,receipt){
 const r=receipt;
 A.equal(r.schemaVersion,1); A.equal(r.kind,'base2-adjacent-evidence');
 A.deepEqual([r.source,r.tree,String(r.run),String(r.attempt),r.approvedBase,r.suite,r.engine],[source,tree,sourceRun,'1',source,'journeys','chromium']);
 A.deepEqual([r.scopeCount,r.expectedScopes,r.frameCount,r.frameMatches,r.blockers,r.nativeExits],[1,1,4,4,[],[1]]);
 A.equal(r.rows.length,1);
 const row=r.rows[0], m=originalManifest, b=m.binding;
 A.deepEqual([row.project,row.state,row.suite,row.referenceSha256,row.dependencyHash,row.environmentHash],['chromium','journey-contact-received','journeys',original,dependency,environment]);
 A.deepEqual(row.differingFields,['dependencyHash','environmentHash']);
 A.deepEqual([m.schemaVersion,b.project,b.state,b.route,b.target],[1,'chromium','journey-contact-received','/contact','content-scrollport']);
 A.equal(b.test,'contact missing service fails visibly and retry sends exactly once');
 A.deepEqual(b.pixelPolicy,{maxDiffPixelRatio:.001,threshold:.2});
 A(Array.isArray(b.schedule)&&b.schedule.length===3&&Array.isArray(m.images)&&m.images.length===4);
 A.equal(row.frames.length,4);
 ['overview','000','001','002'].forEach((l,i)=>{
   const f=row.frames[i], im=m.images[i];
   A.equal(f.label,l); A.equal(im.name,label+'-'+l+'.png');
   A(digestOk(im.sha256)&&digestOk(f.actualSha256)&&f.match===true);
   A.equal(f.approvedSha256,im.sha256);
   // Test receipt has zero byte-exact matches; never claim exact equality.
   A.notEqual(f.actualSha256,f.approvedSha256);
 });
 const binding={...b,dependencyHash:dependency,environmentHash:environment};
 const changed=Object.keys(binding).filter(k=>canonical(binding[k])!==canonical(b[k])).sort();
 A.deepEqual(changed,['dependencyHash','environmentHash']);
 return {binding,images:m.images};
}
function git(root,args){return execFileSync('git',['-C',root,...args],{timeout:8000,maxBuffer:30000000,stdio:['ignore','pipe','pipe']});}
function main(){
 const [root,receiptFile,out,reviewRun,reviewRecord]=process.argv.slice(2);
 A(root&&receiptFile&&out);
 const emitMode=Boolean(reviewRun||reviewRecord);
 if(emitMode) A(/^[1-9][0-9]{0,19}$/.test(reviewRun)&&reviewRun!==sourceRun&&reviewRecord);
 const get=(rev,n)=>git(root,['show',rev+':'+dirs+n]);
 const raw=get(baseline,legacy+'.json');
 A.equal(sha(raw),original);
 if(emitMode){
   A.deepEqual(git(root,['rev-parse','HEAD','HEAD^{tree}','HEAD^']).toString().trim().split(/\s+/),[source,tree,parent]);
   git(root,['merge-base','--is-ancestor',baseline,source]);
   git(root,['diff','--exit-code',baseline,parent,'--',dirs]);
   const azure=label+'-env-581f652daee83b0ef564d1d9c935533d3551f50e67d704a3810fc6ac1429d2cd-chromium-linux';
   const additions=['.json','.review.json'].map(ext=>'A\t'+dirs+azure+ext).sort();
   A.deepEqual(git(root,['diff','--name-status','--no-renames',parent,source]).toString().trim().split('\n').sort(),additions);
   A.equal(sha(get(source,azure+'.json')),'a48d918b774609e8363f5f7088b990a8c767c4bc169aace73ec9c6b691ee1512');
   A.equal(sha(get(source,azure+'.review.json')),'e969fb781c74ba743525b17db30938512b2081c9c6670fe910b663f049b1f084');
 }
 const old=JSON.parse(raw);
 const oldReview=get(baseline,legacy+'.review.json');
 const oldDecision=JSON.parse(oldReview);
 A.equal(sha(oldReview),old.review.recordSha256);
 A.equal(oldDecision.decision,'approved-sequence');
 A.equal(oldDecision.bindingSha256,sha(canonical(old.binding)));
 A.equal(oldDecision.imagesSha256,sha(canonical(old.images)));
 const plan=decide(old,readJson(receiptFile));
 for(const im of plan.images){
   const file=im.name.replace(/\.png$/,'-chromium-linux.png');
   A.equal(sha(get(baseline,file)),im.sha256);
   if(emitMode) A.equal(sha(get(source,file)),im.sha256);
 }
 const summary={schemaVersion:1,decision:emitMode?'approved-metadata-only':'review-requested',
    source,tree,parent,baseline,sourceRun,sourceJob,artifactId:17054102495,zipDigest,reviewRun:reviewRun??null,
    scope:'chromium/journey-contact-received',unchangedPngs:4,matchedTolerance:4,byteIdentical:0,
    pixelPolicy:plan.binding.pixelPolicy,changes:['dependencyHash','environmentHash'],environment,dependency,
    bindingSha256:sha(canonical(plan.binding)),imagesSha256:sha(canonical(plan.images)),standaloneStill:'not-certified',
    outputNames:[exact+'.json',exact+'.review.json']};
 if(emitMode){
   const gate=readJson(reviewRecord);
   A.deepEqual(gate,{decision:'approved',environmentId:30904031875,ownerId:43331523,reviewRun,sourceRun});
   const review={schemaVersion:1,decision:'approved-sequence',sourceCommit:source,sourceTree:tree,
      bindingSha256:summary.bindingSha256,imagesSha256:summary.imagesSha256,
      limitations:'captured neutral state only; unrelated overlays and states excluded'};
   const reviewBytes=json(review);
   fs.writeFileSync(path.join(out,exact+'.review.json'),reviewBytes,{flag:'wx',mode:0o600});
   fs.writeFileSync(path.join(out,exact+'.json'),json({
      schemaVersion:1,...plan,review:{sourceCommit:source,sourceTree:tree,recordSha256:sha(reviewBytes)}
   }),{flag:'wx',mode:0o600});
 }
 fs.writeFileSync(path.join(out,'contact-review-receipt.json'),json(summary),{flag:'wx',mode:0o600});
 console.log(JSON.stringify(summary));
}
if(require.main===module) main();
module.exports={decide};
