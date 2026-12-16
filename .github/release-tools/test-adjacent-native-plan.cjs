'use strict';
const assert=require('node:assert/strict');
const {planFor,command,childEnvironment,verifyJourneyListing}=require('./adjacent-native-plan.cjs');
const {resultCode}=require('./adjacent-native-guard.cjs');
for (const [name,projects,count,port] of [['journeys',1,1,4194],['volcano',1,46,4192],['workspace',10,20,4187]]) {
  const allowed=planFor(name);
  assert.equal(allowed.projects.length,projects); assert.equal(allowed.count,count); assert.equal(allowed.port,port);
  for(const list of [true,false]) {
    const args=command(name,list,'/tmp/private');
    assert.equal(args[0],'node_modules/@playwright/test/cli.js');
    assert.equal(args.includes('--list'),list);
    if(list) assert(args.includes(name==='journeys'?'--reporter=json':'--reporter=list'));
    assert(args.includes('--update-snapshots=none'));
    assert.deepEqual(args.filter(x=>x.startsWith('--project=')), allowed.projects.map(p=>'--project='+p));
    assert(args.filter(x=>x.startsWith('--project=')).every(x=>/^--project=chromium(?:-[a-z0-9-]+)?$/.test(x)));
    assert(!args.includes('test:media-release'));
  }
}
for (const suite of ['media','firefox','webkit','unknown','../workspace','__proto__']) assert.throws(()=>planFor(suite),/invalid-adjacent-suite/);
const base={PW_TEST_CONNECT_WS_ENDPOINT:'ws://127.0.0.1:9999/wrong',PW_TEST_CONNECT_WS_HEADERS:'credential',
  NODE_OPTIONS:'--require option',GITHUB_TOKEN:'token',GH_TOKEN:'token',BASE2_LAYOUT_BASELINE:'1',
  GITHUB_RUN_ID:'22',GITHUB_RUN_ATTEMPT:'1'};
const absent=childEnvironment(base,null,'/tmp/private');
for (const key of ['PW_TEST_CONNECT_WS_ENDPOINT','PW_TEST_CONNECT_WS_HEADERS','NODE_OPTIONS','GH_TOKEN','GITHUB_TOKEN','BASE2_LAYOUT_BASELINE'])
  assert(!Object.hasOwn(absent,key));
const scoped=childEnvironment(base,'ws://127.0.0.1:4920/opaque','/tmp/private');
assert.equal(scoped.PW_TEST_CONNECT_WS_ENDPOINT,'ws://127.0.0.1:4920/opaque');
assert.equal(scoped.PLAYWRIGHT_JSON_OUTPUT_NAME,'/tmp/private/results.private.json');
assert.equal(scoped.npm_config_offline,'true');
assert(!Object.hasOwn(scoped,'PW_TEST_CONNECT_WS_HEADERS'));
for (const url of ['wss://127.0.0.1:1/id','ws://localhost:1/id','ws://example.test:1/id','ws://127.0.0.1:1/id?token=x',
  'ws://u:p@127.0.0.1:1/id','ws://127.0.0.1/id','ws://127.0.0.1:1/id#f']) assert.throws(()=>childEnvironment(base,url,'/tmp/private'),/invalid-private-browser-endpoint/);
assert.equal(resultCode({exit:0},false,null),2);
assert.equal(resultCode({exit:0},true,null),0);
assert.equal(resultCode({exit:0},true,124),124);
assert.equal(resultCode({exit:7},false,null),7);
console.log('Adjacent protected plan, sandbox-proof verdict, immutable engine scope, and credential scrub assertions passed.');

const bare='contact missing service fails visibly and retry sends exactly once';
const listed=(projects, group='public journeys 390px', title=bare, file='public-journeys.spec.ts')=>({
  errors:[],suites:[{title:'public-journeys.spec.ts',suites:[{title:group,specs:[{title,file,
    tests:projects.map(p=>({projectName:p,expectedStatus:'passed'}))}]}]}],
});
assert(verifyJourneyListing(listed(['chromium']),'chromium'));
assert(verifyJourneyListing(listed(['firefox','webkit']),'other'));
assert(!verifyJourneyListing(listed(['chromium'],'public journeys 1440px'),'chromium'));
assert(!verifyJourneyListing(listed(['chromium'],'public journeys 390px','light preference, enlarged text and keyboard contact submission'),'chromium'));
assert(!verifyJourneyListing(listed(['chromium'],'public journeys 390px',bare+' suffix'),'chromium'));
assert(!verifyJourneyListing(listed(['chromium'],'public journeys 390px',bare,'unrelated.spec.ts'),'chromium'));
assert(!verifyJourneyListing(listed(['firefox','firefox']),'other'));
assert(!verifyJourneyListing(listed(['firefox','chromium']),'other'));
assert(!verifyJourneyListing(listed(['firefox']),'other'));
assert(!verifyJourneyListing(listed(['chromium']),'other'));
const skipped=listed(['chromium']);
skipped.suites[0].suites[0].specs[0].tests[0].expectedStatus='skipped';
assert(!verifyJourneyListing(skipped,'chromium'));
console.log('Exact Journeys group/title/file/projects and no-skip listing cases passed.');
