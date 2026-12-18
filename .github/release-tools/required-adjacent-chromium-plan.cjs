'use strict';
const path=require('node:path');
const crypto=require('node:crypto');
const W=['compact','phone-dpr3','landscape-touch','tablet','desktop','ultrawide','large-text','400-zoom','light','high-contrast'];
const spec=(config,projects,count,port,seconds,expected,reporter='line,json') =>
  Object.freeze({config,projects:Object.freeze(projects),count,port,seconds,expected,reporter});
const diagnostic='workspace-compact-diagnostic';
const PLANS=Object.freeze({
  'workspace-high-contrast-diagnostic':spec('playwright.workspace-release.config.mjs',['chromium-high-contrast'],2,4187,180,'2c961620ffdc0295d2d59b819d6f6a82f21d8b5e07197481164bf458d63cf42f'),
  [diagnostic]:spec('playwright.workspace-release.config.mjs',['chromium-compact'],1,4187,180,'fafd843ebf77ee65d34cc2b46bc8e81032a91b4fd2ccba2caf8565feca965da9'),
  journeys:spec('playwright.journeys.config.mjs',['chromium'],40,4194,360,'3947457e531bc7fcd815ca26988ce70afed22827fb3502f797b6b44a1b672b0b'),
  volcano:spec('playwright.volcano.config.mjs',['chromium'],102,4192,300,'f04d71f651032fef2d3d29771d800662c448edb47f705bf12c155f2c183864c4','line,json,./e2e/layout/evidence-reporter.mjs'),
  workspace:spec('playwright.workspace-release.config.mjs',W.map(x=>'chromium-'+x),50,4187,420,'c1d093fdb2339bb862f16acf015c52d2a1cf7f2bc8761bbd5c1b9841812b4ddd'),
});
function planFor(suite) {
  if (!Object.hasOwn(PLANS,suite)) throw Error('invalid-required-chromium-suite');
  return PLANS[suite];
}
function command(suite, listing, output) {
  const p=planFor(suite);
  const args=['node_modules/@playwright/test/cli.js','test','--config='+p.config,
    '--update-snapshots=none',...p.projects.map(n=>'--project='+n)];
  if(suite===diagnostic||suite==='workspace-high-contrast-diagnostic') args.push('e2e/workspace/workspace-release[.]spec[.]ts$', '--grep',
    suite===diagnostic
      ? 'workspace records and schema are accessible, responsive, and visually stable$'
      : 'workspace (records and schema|imports and exports) are accessible, responsive, and visually stable$');
  return listing ? [...args,'--list','--reporter=json'] :
    [...args,'--reporter='+p.reporter,'--output',path.join(output,'case-files')];
}
function receiptInventory(document, plan) {
  if(!Array.isArray(document?.suites)||!Array.isArray(document?.errors)||
     document.errors.length>256) throw Error('invalid-required-chromium-reporter');
  const signatures=[], ids=new Set();
  const walk=(suites, ancestry=[], level=0)=>{
    if(!Array.isArray(suites)||level>10||suites.length>300) throw Error('invalid-required-chromium-reporter');
    for(const suite of suites){
      if(typeof suite.title!=='string'||suite.title.length>400) throw Error('invalid-required-chromium-reporter');
      const scope=[...ancestry,suite.title];
      if(!Array.isArray(suite.specs)) throw Error('invalid-required-chromium-reporter');
      for(const item of suite.specs){
        if(typeof item.title!=='string'||item.title.length>500||
          !/^[\w/.-]{1,256}\.spec\.[cm]?[jt]sx?$/.test(item.file)||item.file.startsWith('/')||
          item.file.includes('..')||!/^[a-f0-9]{20}-[a-f0-9]{20}$/.test(item.id)||
          !Array.isArray(item.tests)||item.tests.length===0||item.tests.length>16)
          throw Error('invalid-required-chromium-reporter');
        for(const test of item.tests){
          const project=test.projectName, status=test.expectedStatus;
          const identity=project+'/'+item.id;
          if(!plan.projects.includes(project)||test.projectId!==project||ids.has(identity)||
             !['passed','skipped','failed'].includes(status)||signatures.length>=plan.count)
            throw Error('invalid-required-chromium-inventory');
          ids.add(identity);
          signatures.push(JSON.stringify([project,item.id,scope,item.file,item.title,status]));
        }
      }
      walk(suite.suites||[],scope,level+1);
    }
  };
  walk(document.suites);
  if(signatures.length!==plan.count) throw Error('invalid-required-chromium-inventory');
  return crypto.createHash('sha256').update(signatures.sort().join('\n')).digest('hex');
}
function validateInventory(document, suite, listing) {
  const plan=planFor(suite), digest=receiptInventory(document,plan);
  if(digest!==plan.expected) throw Error('required-chromium-inventory-digest-changed');
  if(listing && document.errors.length!==0) throw Error('invalid-required-chromium-reporter');
  if(!listing){
    const fields=['expected','unexpected','flaky','skipped'];
    if(!fields.every(k=>Number.isInteger(document.stats?.[k])&&document.stats[k]>=0) ||
       fields.reduce((n,k)=>n+document.stats[k],0)!==plan.count)
      throw Error('incomplete-required-chromium-reporter');
  }
  return digest;
}
function childEnvironment(incoming, endpoint, output){
  const env={...incoming};
  for(const k of ['PW_TEST_CONNECT_WS_ENDPOINT','PW_TEST_CONNECT_WS_HEADERS','NODE_OPTIONS','BASE2_LAYOUT_BASELINE',
    'PLAYWRIGHT_BROWSERS_PATH','PLAYWRIGHT_JSON_OUTPUT_FILE','PLAYWRIGHT_JSON_OUTPUT_NAME',
    'PLAYWRIGHT_JSON_OUTPUT_DIR','GH_TOKEN','GITHUB_TOKEN','BASE2_REQUIRED_SOURCE_COMMIT',
    'BASE2_REQUIRED_SOURCE_TREE','BASE2_REQUIRED_BUDGET_SECONDS','BASE2_REVIEW_RECEIPT',
    'BASE2_MEDIA_NATIVE_RUNNER_REQUIRED']) delete env[k];
  const attempt=(env.GITHUB_RUN_ID||'0')+'-'+(env.GITHUB_RUN_ATTEMPT||'0');
  if(!/^[0-9]{1,19}-[0-9]{1,4}$/.test(attempt)) throw Error('invalid-attempt');
  env.LAYOUT_ATTEMPT='required-chromium-'+attempt;
  env.JOURNEY_ATTEMPT='required-chromium-'+attempt;
  env.npm_config_offline='true';
  if(endpoint!==null){
    const url=new URL(endpoint);
    if(url.protocol!=='ws:'||url.hostname!=='127.0.0.1'||!url.port||url.username||url.password||url.search||url.hash||
       !/^\/[a-zA-Z0-9-]{1,80}$/.test(url.pathname)) throw Error('invalid-private-browser-endpoint');
    env.PW_TEST_CONNECT_WS_ENDPOINT=endpoint;
    env.PLAYWRIGHT_JSON_OUTPUT_NAME=path.join(output,'results.private.json');
  }
  return env;
}
function nativeCompletion(document,suite){
  const verified=validateInventory(document,suite,false), p=planFor(suite);
  const cases=[];
  const walk=suites=>{
    for(const scope of suites){
      for(const item of scope.specs) for(const test of item.tests)
        cases.push({id:item.id,project:test.projectName,test});
      walk(scope.suites||[]);
    }
  };
  walk(document.suites);
  const passed=x=>x.test.expectedStatus==='passed'&&x.test.status==='expected'&&
    Array.isArray(x.test.results)&&x.test.results.length===1&&x.test.results[0].status==='passed';
  const first=cases.find(x=>!passed(x));
  return {verified,complete:!first&&document.errors.length===0&&document.stats.expected===p.count&&
    document.stats.unexpected===0&&document.stats.flaky===0&&document.stats.skipped===0};
}
function failureCategory(errors,fallback){
  const messages=Array.isArray(errors)?errors.slice(0,8).map(e=>
    typeof e?.message==='string'?e.message.slice(0,8192):'').join(' '):'';
  return /invalid-reference-set|missing-reference-set|sequence-reference-environment-mismatch|needs an independently approved reference/i.test(messages)?'sequence-binding':
    /browserType\.launch|browserType\.connect/i.test(messages)?'browser-launch':
    /ERR_CONNECTION_REFUSED|ECONNREFUSED/.test(messages)?'fixture-connection-refused':
    /toHaveScreenshot/.test(messages)?'still-image-assertion':
    /expect\(received\)|Error: expect\(/.test(messages)?'native-assertion':fallback;
}
// A partial report can explain a red run, but can never make it pass.
function partialNativeFailure(document,suite,listing){
  validateInventory(listing,suite,true);
  const known=new Set(), observed=new Set();
  let nodes=0, actionable=null, fallback=null;
  function walk(rows,collect,depth=0){
    if(!Array.isArray(rows)||depth>10) return;
    for(const row of rows){
      if(++nodes>4096) return;
      for(const item of (Array.isArray(row?.specs)?row.specs.slice(0,256):[])){
        if(!/^[a-f0-9]{20}-[a-f0-9]{20}$/.test(item?.id)) continue;
        for(const test of (Array.isArray(item.tests)?item.tests.slice(0,16):[]))
          collect(test,item.id);
      }
      walk(row?.suites,collect,depth+1);
    }
  }
  walk(listing.suites,(test,id)=>known.add(test.projectName+'/'+id));
  nodes=0;
  walk(document?.suites,(test,id)=>{
    const project=test?.projectName, key=project+'/'+id;
    if(!known.has(key)||test.projectId!==project||observed.has(key)) return;
    observed.add(key);
    const attempts=Array.isArray(test.results)?test.results.slice(0,16):[];
    for(const r of attempts){
      if(!['failed','timedOut','interrupted'].includes(r?.status)) continue;
      const cause=r.status==='timedOut'?'native-timeout':
        failureCategory(r.errors,r.status==='interrupted'?'native-case-interrupted':'native-cause-unavailable');
      const ms=typeof r.startTime==='string'&&r.startTime.length<=40?Date.parse(r.startTime):NaN;
      const t=Number.isFinite(ms)?ms:Number.MAX_SAFE_INTEGER;
      if(!actionable||t<actionable.t) actionable={value:{caseId:id,project,cause},t};
    }
    if(!fallback && (!attempts.length||attempts.every(r=>r?.status==='skipped')))
      fallback={caseId:id,project,cause:attempts.length?'native-case-skipped':'native-result-missing'};
  });
  if(actionable)return actionable.value;
  if(Array.isArray(document?.errors)&&document.errors.length)
    return {caseId:null,project:null,cause:failureCategory(document.errors,'native-global-error')};
  return fallback;
}
module.exports={planFor,command,receiptInventory,validateInventory,childEnvironment,nativeCompletion,partialNativeFailure};
