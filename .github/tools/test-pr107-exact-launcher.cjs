'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {targetPlan,verifyListing,command}=require('../release-tools/adjacent-exact-target.cjs');
const fixtures=require('./pr107-adjacent-targets.json');
test('each target is bound to the actual runner before listing',()=>{
  for(const lane of Object.keys(fixtures)){
    const aws=lane.startsWith('aws:');
    const allowed=aws?'7.0.0-1018-aws':'7.0.0-1020-azure';
    const other=aws?'7.0.0-1020-azure':'7.0.0-1018-aws';
    assert.equal(targetPlan(fixtures,lane,'20261129.29.1',allowed),fixtures[lane]);
    assert.throws(()=>targetPlan(fixtures,lane,'20261129.29.1',other));
    assert.throws(()=>targetPlan(fixtures,lane,'new-image',allowed));
  }
});
test('same-count wrong project, title and status fail exact inventory',()=>{
  const p=fixtures['aws:workspace:webkit'], file=p.spec.split('/').at(-1);
  const specs=[...new Set(p.scopes.map(x=>x.test))].map(title=>({title,file,
    tests:[{projectName:'webkit-mobile',expectedStatus:'passed'}]}));
  const good={errors:[],suites:[{title:file,specs}]};
  assert(verifyListing(p,good));
  for(const [key,value] of [['projectName','firefox-desktop'],['expectedStatus','skipped']]){
    const x=structuredClone(good);
    x.suites[0].specs[0].tests[0][key]=value;
    assert(!verifyListing(p,x));
  }
  const x=structuredClone(good);x.suites[0].specs[0].title='different test';
  assert(!verifyListing(p,x));
  assert(!command(p,false,'/tmp/cases').includes('--project=firefox-desktop'));
});
