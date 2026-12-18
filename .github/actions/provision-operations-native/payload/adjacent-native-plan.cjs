'use strict';
const path = require('node:path');
const JOURNEY_SUITE='public journeys 390px';
const JOURNEY_CASE='contact missing service fails visibly and retry sends exactly once';
const JOURNEY_SPEC='public-journeys.spec.ts';
const JOURNEY_FILTER=JOURNEY_SUITE+' '+JOURNEY_CASE+'$';
const JOURNEY_ENGINES=Object.freeze({chromium:Object.freeze(['chromium']),other:Object.freeze(['firefox','webkit'])});
function verifyJourneyListing(report, engine) {
  const expected=Object.hasOwn(JOURNEY_ENGINES,engine) && JOURNEY_ENGINES[engine];
  if (!expected || !Array.isArray(report?.errors) || report.errors.length ||
      !Array.isArray(report.suites)) return false;
  const rows=[];
  const walk=(suites, trail=[])=>{
    for (const suite of suites) {
      const scope=[...trail,suite.title];
      for (const spec of (suite.specs||[]))
        for (const test of (spec.tests||[])) rows.push([scope,spec.title,spec.file,test.projectName,test.expectedStatus]);
      walk(suite.suites||[],scope);
    }
  };
  try {walk(report.suites);} catch {return false;}
  if (rows.length!==expected.length) return false;
  const seen=new Set();
  for(const [scope,title,file,project,status] of rows){
    if (scope.length!==2 || scope[0]!==JOURNEY_SPEC || scope[1]!==JOURNEY_SUITE ||
        title!==JOURNEY_CASE || file!==JOURNEY_SPEC || status!=='passed' ||
        !expected.includes(project) || seen.has(project)) return false;
    seen.add(project);
  }
  return seen.size===expected.length;
}
function validJourneyBinding(binding) {
  return binding?.test===JOURNEY_CASE && binding.state==='journey-contact-received'
    && binding.route==='/contact' && binding.target==='content-scrollport'
    && ['chromium','firefox','webkit'].includes(binding.project)
    && Array.isArray(binding.schedule) && binding.schedule.length>0
    && binding.schedule.every(row=>Array.isArray(row?.viewport)&&row.viewport.length===3
      && row.viewport[0]===390 && row.viewport[1]===900 && row.viewport[2]===1);
}


const workspaceProjects = ['compact','phone-dpr3','landscape-touch','tablet','desktop','ultrawide',
  'large-text','400-zoom','light','high-contrast'].map(name => 'chromium-' + name);
const freeze = x => Object.freeze({...x, projects:Object.freeze(x.projects)});
const PLANS = Object.freeze({
  operations:freeze({config:'playwright.operations-release.config.mjs',spec:'e2e/operations/operations-release.spec.ts',
    filter:'(^| )operations center is accessible responsive and visually stable$',
    projects:['chromium-high-contrast'],port:4179,count:1,timeout:225000}),
  journeys:freeze({config:'playwright.journeys.config.mjs',spec:'e2e/journeys/public-journeys.spec.ts',
    filter:JOURNEY_FILTER,projects:JOURNEY_ENGINES.chromium,
    port:4194,count:1,timeout:360000}),
  volcano:freeze({config:'playwright.volcano.config.mjs',spec:'e2e/layout/volcano-preservation.spec.ts',
    filter:" (?:Volcano\\ guest\\ route\\ /contact\\ at\\ 390px|Volcano\\ guest\\ route\\ /signup\\ at\\ 390px)$",projects:['chromium'],
    port:4192,count:2,timeout:300000,reporter:'line,json,./e2e/layout/evidence-reporter.mjs'}),
  workspace:freeze({config:'playwright.workspace-release.config.mjs',spec:'e2e/workspace/workspace-release.spec.ts',
    filter:'workspace (records and schema|imports and exports) are accessible, responsive, and visually stable',
    projects:workspaceProjects,port:4187,count:20,timeout:420000}),
});
function planFor(name) {
  if (!Object.hasOwn(PLANS,name)) throw Error('invalid-adjacent-suite');
  return PLANS[name];
}
function command(name, listing, destination, operationsFrontend=false) {
  const plan=planFor(name);
  if(operationsFrontend && name!=='operations') throw Error('operations-frontend-only');
  const config=operationsFrontend?'../.github/operations-chrome159.config.mjs':plan.config;
  const selected=['node_modules/@playwright/test/cli.js','test','--config='+config,plan.spec,
    '--grep',plan.filter,'--update-snapshots=none',...plan.projects.map(p=>'--project='+p)];
  return listing ? [...selected,'--list',['journeys','operations'].includes(name)?'--reporter=json':'--reporter=list'] :
    [...selected,'--reporter='+(plan.reporter||'line,json'),'--output',path.join(destination,'case-files')];
}
function childEnvironment(incoming, endpoint, output) {
  const env={...incoming};
  for (const key of ['PW_TEST_CONNECT_WS_ENDPOINT','PW_TEST_CONNECT_WS_HEADERS','NODE_OPTIONS',
    'PLAYWRIGHT_JSON_OUTPUT_FILE','PLAYWRIGHT_JSON_OUTPUT_NAME','PLAYWRIGHT_JSON_OUTPUT_DIR',
    'BASE2_LAYOUT_BASELINE','GH_TOKEN','GITHUB_TOKEN']) delete env[key];
  const attempt=(env.GITHUB_RUN_ID||'0')+'-'+(env.GITHUB_RUN_ATTEMPT||'0');
  if (!/^[0-9]{1,19}-[0-9]{1,4}$/.test(attempt)) throw Error('invalid-attempt');
  env.LAYOUT_ATTEMPT='adjacent-chromium-'+attempt;
  env.JOURNEY_ATTEMPT='adjacent-chromium-'+attempt;
  env.npm_config_offline='true';
  if (endpoint !== null) {
    const u=new URL(endpoint);
    if (u.protocol!=='ws:' || u.hostname!=='127.0.0.1' || !u.port ||
        u.username || u.password || u.search || u.hash ||
        !/^\/[a-zA-Z0-9-]{1,80}$/.test(u.pathname)) throw Error('invalid-private-browser-endpoint');
    env.PW_TEST_CONNECT_WS_ENDPOINT=endpoint;
    env.PLAYWRIGHT_JSON_OUTPUT_NAME=path.join(output,'results.private.json');
  }
  return env;
}
function verifyOperationsListing(report) {
  if (!Array.isArray(report?.errors) || report.errors.length || !Array.isArray(report.suites)) return false;
  const [file]=report.suites;
  if (report.suites.length!==1 || file?.title!=='operations-release.spec.ts' || (file.suites||[]).length ||
      !Array.isArray(file.specs) || file.specs.length!==1) return false;
  const [spec]=file.specs;
  if (spec.title!=='operations center is accessible responsive and visually stable' ||
      spec.file!=='operations-release.spec.ts' || !Array.isArray(spec.tests) || spec.tests.length!==1) return false;
  return spec.tests[0].projectName==='chromium-high-contrast' && spec.tests[0].expectedStatus==='passed';
}
function operationsProvider(image,kernel) {
  if (image!=='20261129.29.1') throw Error('operations-runner-image-unqualified');
  if (kernel==='7.0.0-1018-aws') return 'aws';
  if (kernel==='7.0.0-1020-azure') return 'azure';
  throw Error('operations-runner-kernel-unqualified');
}
module.exports={verifyOperationsListing,operationsProvider,planFor,command,childEnvironment,verifyJourneyListing,validJourneyBinding};
