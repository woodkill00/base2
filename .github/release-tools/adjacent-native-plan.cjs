'use strict';
const path = require('node:path');
const workspaceProjects = ['compact','phone-dpr3','landscape-touch','tablet','desktop','ultrawide',
  'large-text','400-zoom','light','high-contrast'].map(name => 'chromium-' + name);
const freeze = x => Object.freeze({...x, projects:Object.freeze(x.projects)});
const PLANS = Object.freeze({
  journeys:freeze({config:'playwright.journeys.config.mjs',spec:'e2e/journeys/public-journeys.spec.ts',
    filter:'light preference, enlarged text and keyboard contact submission',projects:['chromium'],
    port:4194,count:1,timeout:360000}),
  volcano:freeze({config:'playwright.volcano.config.mjs',spec:'e2e/layout/volcano-preservation.spec.ts',
    filter:'Volcano guest route |original Volcano reference',projects:['chromium'],
    port:4192,count:46,timeout:300000,reporter:'line,json,./e2e/layout/evidence-reporter.mjs'}),
  workspace:freeze({config:'playwright.workspace-release.config.mjs',spec:'e2e/workspace/workspace-release.spec.ts',
    filter:'workspace (records and schema|imports and exports) are accessible, responsive, and visually stable',
    projects:workspaceProjects,port:4187,count:20,timeout:420000}),
});
function planFor(name) {
  if (!Object.hasOwn(PLANS,name)) throw Error('invalid-adjacent-suite');
  return PLANS[name];
}
function command(name, listing, destination) {
  const plan=planFor(name);
  const selected=['node_modules/@playwright/test/cli.js','test','--config='+plan.config,plan.spec,
    '--grep',plan.filter,'--update-snapshots=none',...plan.projects.map(p=>'--project='+p)];
  return listing ? [...selected,'--list','--reporter=list'] :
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
module.exports={planFor,command,childEnvironment};
