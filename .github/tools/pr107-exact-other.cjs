'use strict';
// This entry point runs inside the existing non-root, loopback-only namespace.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {spawnSync}=require('node:child_process');
const {targetPlan,verifyListing,command}=require('../release-tools/adjacent-exact-target.cjs');
try{
  assert(process.getuid()>0);
  const nic=fs.readFileSync('/proc/net/dev','ascii').trimEnd().split('\n').slice(2);
  assert.deepEqual(nic.map(x=>x.split(':')[0].trim()),['lo']);
  assert.equal(fs.readFileSync('/proc/net/route','ascii').trimEnd().split('\n').length,1);
  const [, ,lane, out]=process.argv;
  assert.equal(process.argv.length,4);
  assert(['aws:workspace:webkit','azure:journeys:firefox','azure:journeys:webkit'].includes(lane));
  assert(path.isAbsolute(out)&&path.isAbsolute(process.env.PLAYWRIGHT_BROWSERS_PATH));
  const plan=targetPlan(require('./pr107-adjacent-targets.json'),lane,process.env.ImageVersion,os.release());
  assert.equal(require(path.join(process.cwd(),'node_modules/@playwright/test/package.json')).version,'1.58.2');
  const env={...process.env,npm_config_offline:'true'};
  for(const k of ['PW_TEST_CONNECT_WS_ENDPOINT','PW_TEST_CONNECT_WS_HEADERS','NODE_OPTIONS','GH_TOKEN','GITHUB_TOKEN']) delete env[k];
  const list=spawnSync(process.execPath,command(plan,true,out),{encoding:'utf8',env,timeout:45000,maxBuffer:4*1024*1024});
  assert(!list.error&&list.status===0&&verifyListing(plan,JSON.parse(list.stdout)));
  console.log('Exact non-Chromium inventory verified: '+lane+' tests='+plan.tests);
  const run=spawnSync(process.execPath,command(plan,false,out),{env,stdio:'inherit',timeout:410000,killSignal:'SIGKILL'});
  process.exitCode=Number.isInteger(run.status)?run.status:run.error?.code==='ETIMEDOUT'?124:2;
}catch{
  console.error('::error::Targeted non-Chromium preflight refused launcher, runner or test inventory.');
  process.exitCode=2;
}
