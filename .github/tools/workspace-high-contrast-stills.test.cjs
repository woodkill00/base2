'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {collect}=require('./workspace-high-contrast-stills.cjs');
const views=['records','schema','imports','exports'];
function fixture(t) {
 const root=fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(),'workspace-evidence-')));
 t.after(()=>fs.rmSync(root,{recursive:true,force:true}));
 const cases=path.join(root,'cases');
 const refs=path.join(root,'e2e/workspace/workspace-release.spec.ts-snapshots');
 fs.mkdirSync(cases);fs.mkdirSync(refs,{recursive:true});
 const png=Buffer.from('89504e470d0a1a0a0000000d494844520000000100000001','hex');
 for(const view of views)fs.writeFileSync(path.join(refs,'workspace-'+view+'-chromium-high-contrast-chromium-high-contrast-linux.png'),png);
 function dir(name,details,view){
  const d=path.join(cases,name);fs.mkdirSync(d);
  if(details)fs.writeFileSync(path.join(d,'workspace-release-summary.json'),JSON.stringify(details));
  if(view)fs.writeFileSync(path.join(d,'workspace-'+view+'-post-assert.png'),png);
  return d;
 }
 return {cases,dir,collect:()=>collect(root,cases,()=>null,()=>null)};
}
test('partial case preserves actual image, failure phase, and four rows',t=>{
 const f=fixture(t);
 f.dir('first',{scenario:'records-schema',phase:'schema-contrast-ratio-7',controlKind:'schema-card'},'records');
 f.dir('missing-summary');
 const r=f.collect();
 assert.deepEqual(r.map(x=>x.view),views);
 assert.equal(r[0].actualKind,'separate-post-assert-capture');
 assert.equal(r[0].nativeStillVerdict,'unavailable');
 assert.equal(r[0].keyboardFocusVerified,false);
 assert.equal(r[1].phase,'schema-contrast-ratio-7');
 assert.equal(r[1].controlKind,'schema-card');
 assert.equal(r[1].comparison,'actual-image-missing');
 assert.equal(r[2].reason,'missing-workspace-case');
});
test('duplicate scenario does not suppress independent case or certify ambiguous proof',t=>{
 const f=fixture(t);
 f.dir('one',{scenario:'records-schema'},'records');
 f.dir('duplicate',{scenario:'records-schema'},'records');
 f.dir('other',{scenario:'imports-exports',phase:'/secret console output',controlKind:'/secret control',keyboardFocusVerified:true},'exports');
 const r=f.collect();
 assert.equal(r[0].reason,'duplicate-workspace-case');
 assert.equal(r[1].actualSha256,undefined);
 assert.equal(r[3].phase,null);
 assert.equal(r[3].controlKind,null);
 assert.equal(r[3].keyboardFocusVerified,true);
 assert.equal(r[3].actualKind,'separate-post-assert-capture');
});
test('unsafe or malformed individual case cannot suppress healthy peer',t=>{
 const f=fixture(t);
 const bad=f.dir('bad');
 fs.writeFileSync(path.join(bad,'workspace-release-summary.json'),'{broken');
 f.dir('ok',{scenario:'imports-exports',phase:'exports-keyboard-toggle'},'exports');
 const r=f.collect();
 assert.equal(r[0].reason,'missing-workspace-case');
 assert.equal(r[3].phase,'exports-keyboard-toggle');
 assert.throws(()=>{fs.symlinkSync(bad,path.join(f.cases,'link'));f.collect();},/unsafe-case-inventory/);
});
