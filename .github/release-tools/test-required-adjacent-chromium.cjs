'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {planFor,command,validateInventory,childEnvironment}=require('./required-adjacent-chromium-plan.cjs');
const {resultCode}=require('./required-adjacent-chromium-guard.cjs');
const root=process.argv[2];
assert(root);
for(const [suite,file,n,cap] of [['journeys','journeys',40,360],['volcano','volcano',102,300],
    ['workspace','workspace-release',50,420]]){
  const report=JSON.parse(fs.readFileSync(path.join(root,file+'-chromium.json'),'utf8'));
  const p=planFor(suite);
  assert.equal(p.count,n); assert.equal(p.seconds,cap);
  assert.equal(validateInventory(report,suite,true),p.expected);
  const both=structuredClone(report);
  both.stats={expected:n,unexpected:0,flaky:0,skipped:0};
  assert.equal(validateInventory(both,suite,false),p.expected);
  both.stats.expected--;
  assert.throws(()=>validateInventory(both,suite,false),/incomplete-required/);
  const first=(suites)=>suites.flatMap(row=>[...(row.specs||[]),...first(row.suites||[])]);
  assert.equal(first(report.suites).flatMap(spec=>spec.tests).length,n);
  const drift=structuredClone(report);
  first(drift.suites)[0].title+=' changed';
  assert.throws(()=>validateInventory(drift,suite,true),/digest-changed/);
  const wrongEngine=structuredClone(report);
  first(wrongEngine.suites)[0].tests[0].projectName='firefox';
  assert.throws(()=>validateInventory(wrongEngine,suite,true),/invalid-required-chromium-inventory/);
  for(const listing of [true,false]){
    const argv=command(suite,listing,'/tmp/evidence');
    assert(!argv.includes('--grep'));
    assert(!argv.some(x=>x.endsWith('.spec.ts')));
    assert(argv.includes('--update-snapshots=none'));
    assert.deepEqual(argv.filter(x=>x.startsWith('--project=')),p.projects.map(n=>'--project='+n));
    assert.equal(argv.includes('--list'),listing);
    assert.equal(argv.includes('--reporter=json'),listing);
  }
}
for(const name of ['media','firefox','webkit','../journeys','__proto__']) assert.throws(()=>planFor(name),/invalid-required/);
const inherited={PW_TEST_CONNECT_WS_ENDPOINT:'ws://127.0.0.1:12/leak',PW_TEST_CONNECT_WS_HEADERS:'x',
  BASE2_REVIEW_RECEIPT:'x',BASE2_MEDIA_NATIVE_RUNNER_REQUIRED:'1',GITHUB_TOKEN:'x',GH_TOKEN:'x',
  PLAYWRIGHT_BROWSERS_PATH:'/opt/fake',GITHUB_RUN_ID:'1',GITHUB_RUN_ATTEMPT:'1'};
const listingEnv=childEnvironment(inherited,null,'/tmp/evidence');
for(const key of ['PW_TEST_CONNECT_WS_ENDPOINT','PW_TEST_CONNECT_WS_HEADERS','BASE2_REVIEW_RECEIPT',
    'BASE2_MEDIA_NATIVE_RUNNER_REQUIRED','GITHUB_TOKEN','GH_TOKEN','PLAYWRIGHT_BROWSERS_PATH'])
  assert(!Object.hasOwn(listingEnv,key));
const runningEnv=childEnvironment(inherited,'ws://127.0.0.1:24/new','/tmp/evidence');
assert.equal(runningEnv.PW_TEST_CONNECT_WS_ENDPOINT,'ws://127.0.0.1:24/new');
assert(!Object.hasOwn(runningEnv,'PW_TEST_CONNECT_WS_HEADERS'));
assert.throws(()=>childEnvironment(inherited,'ws://remote.example:24/new','/tmp/evidence'),/private-browser-endpoint/);
assert.equal(resultCode({exit:0},true,null),0);
assert.equal(resultCode({exit:0},false,null),2);
assert.equal(resultCode({exit:7},false,null),7);
assert.equal(resultCode({exit:0},true,124),124);
console.log('Required full Chromium case digests, route isolation, and fail-closed outcomes passed.');
const {nativeCompletion,partialNativeFailure}=require('./required-adjacent-chromium-plan.cjs');
const inventory=JSON.parse(fs.readFileSync(path.join(root,'workspace-release-chromium.json'),'utf8'));
const allSpecs=(rows)=>rows.flatMap(row=>[...row.specs,...allSpecs(row.suites||[])]);
const working=structuredClone(inventory);
working.stats={expected:48,unexpected:1,flaky:0,skipped:1};
const specs=allSpecs(working.suites);
for(const item of specs)for(const itemTest of item.tests)
  Object.assign(itemTest,{status:'expected',results:[{status:'passed'}]});
specs[0].tests[0].results=[{status:'skipped'}];
const test=specs[1].tests[0];
Object.assign(test,{status:'unexpected',results:[{status:'failed',errors:[{message:'invalid-reference-set secret-payload'}]}]});
const expected={caseId:specs[1].id,project:test.projectName,cause:'sequence-binding'};
assert.equal(nativeCompletion(working,'workspace').complete,false);
assert.deepEqual(partialNativeFailure(working,'workspace',inventory),expected);
const partial=structuredClone(working);
partial.stats.expected--;
assert.throws(()=>nativeCompletion(partial,'workspace'),/incomplete-required/);
assert.deepEqual(partialNativeFailure(partial,'workspace',inventory),expected);
const global=structuredClone(inventory);
global.stats={expected:0,unexpected:0,flaky:0,skipped:0};
global.errors=[{message:'Worker setup failed with secret-payload'}];
assert.throws(()=>nativeCompletion(global,'workspace'),/incomplete-required/);
assert.deepEqual(partialNativeFailure(global,'workspace',inventory),
  {caseId:null,project:null,cause:'native-global-error'});
assert.equal(partialNativeFailure({suites:[{specs:[{id:'a'.repeat(20)+'-'+'a'.repeat(20),tests:[test]}]}]},'workspace',inventory),null);
assert(!JSON.stringify(partialNativeFailure(working,'workspace',inventory)).includes('secret-payload'));
console.log('Workspace skip, incomplete inventory, global error and foreign-test evidence regressions passed.');
