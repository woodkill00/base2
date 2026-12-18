'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {scopedExpected,missingExpected}=require('./adjacent-sequence-evidence.cjs');
const plan=require('./pr107-adjacent-targets.json');
test('exact approved subset may be smaller than the legacy inventory',()=>{
  const all=new Set(Array.from({length:22},(_,i)=>'chromium/route-'+i));
  const selected=scopedExpected(all,['chromium/route-0','chromium/route-1']);
  assert.equal(selected.size,2);
  assert.deepEqual(missingExpected(selected,new Set(['chromium/route-0','chromium/route-2'])),['chromium/route-1']);
  assert.equal(scopedExpected(all).size,22);
});
test('same-count mixups and duplicate/empty route plans are refused',()=>{
  const all=new Set(['webkit-mobile/records','webkit-mobile/schema']);
  for(const bad of [[],['webkit-mobile/schema','webkit-mobile/schema'],['webkit-mobile/schema','firefox-desktop/records']])
    assert.throws(()=>scopedExpected(all,bad),/invalid-target-scope-plan/);
});
test('targets omit Media and match the reviewed provider evidence gaps',()=>{
  const counts={aws:0,azure:0};
  for(const [k,row] of Object.entries(plan)){
    const [provider,suite,engine]=k.split(':');
    assert.notEqual(suite,'media');
    const selected=new Set(row.scopes.map(x=>x.project+'/'+x.state));
    assert.equal(selected.size,row.scopes.length);
    assert.ok(row.scopes.every(x=>x.project.startsWith(engine)));
    counts[provider]+=selected.size;
  }
  assert.deepEqual(counts,{aws:6,azure:43});
});
