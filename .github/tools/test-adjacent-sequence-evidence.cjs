const test=require('node:test'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const {compareRow,SUITES}=require('./adjacent-sequence-evidence.cjs');
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
function fixture(suite='workspace',state='workspace-schema'){
  const [prefix,,,ratio]=SUITES[suite];
  const id={source:'a'.repeat(40),tree:'b'.repeat(40),run:'123',attempt:'1'};
  const binding={project:'chromium',state,dependencyHash:'c'.repeat(64),environmentHash:'d'.repeat(64),
      fixtureVersion:9,pixelPolicy:{threshold:.2,maxDiffPixelRatio:ratio}};
  if(suite==='journeys') Object.assign(binding,{test:'contact missing service fails visibly and retry sends exactly once',
    route:'/contact',target:'content-scrollport',schedule:[{viewport:[390,900,1]}]});
  const prefixName='sequence-'+state, stem=prefixName+'-overview', pixel=Buffer.from('legitimate sample hash');
  let manifest;
  const receipt={kind:'sequence-comparison',schemaVersion:1,complete:true,sourceCommit:id.source,
    sourceTree:id.tree,runId:id.run,attempt:id.attempt,binding,
    referenceManifest:prefix+'/'+prefixName+'-chromium-linux.json',
    results:[{index:0,label:'overview',actual:{file:stem+'-actual.png',sha256:sha(pixel)}}]};
  function setManifest(change={}){
    const b={...binding,dependencyHash:'e'.repeat(64),...change};
    manifest=Buffer.from(JSON.stringify({schemaVersion:1,binding:b,images:[{name:stem+'.png',sha256:sha(pixel)}]}));
    receipt.referenceManifestSha256=sha(manifest);
  }
  setManifest();
  const opts={suite,id,receipt,filename:prefixName+'.json',readActual:f=>{assert.equal(f,stem+'-actual.png');return pixel;},
    readCommitted:f=>{assert.ok(f===receipt.referenceManifest||f===prefix+'/'+stem+'-chromium-linux.png');return f===receipt.referenceManifest?manifest:pixel;},
    compare:(a,b,policy)=>{assert.equal(policy.maxDiffPixelRatio,ratio);assert.deepEqual(a,b);return null;}};
  return {opts,setManifest,pixel};
}
test('approved policy and metadata drift all three lanes',()=>{
  for(const [suite,state] of [['workspace','workspace-schema'],['journeys','journey-contact-received'],['volcano','named-route-0123456789abcdef0123']]){
    const {opts}=fixture(suite,state);
    const r=compareRow(opts);assert.deepEqual(r.differingFields,['dependencyHash']);assert.equal(r.frames[0].match,true);
  }
});
test('refuses wrong source and changed geometry without touching frames',()=>{
  const {opts,setManifest}=fixture();
  opts.receipt.sourceTree='f'.repeat(40); assert.throws(()=>compareRow(opts),/wrong-attempt/);
  opts.receipt.sourceTree=opts.id.tree;setManifest({fixtureVersion:12});
  assert.throws(()=>compareRow(opts),/non-metadata-binding-drift/);
});
test('only exact expected receipt/approved image digest admitted',()=>{
  const {opts}=fixture();
  const old=opts.receipt.referenceManifest;opts.receipt.referenceManifest='../private/invalid.json';
  assert.throws(()=>compareRow(opts),/wrong-reference-manifest/);opts.receipt.referenceManifest=old;
  opts.readActual=()=>Buffer.from('secret invalid change');
  assert.throws(()=>compareRow(opts),/frame-digest-or-budget/);
});
test('verified comparison can fail without changing old policy or claiming native success',()=>{
  const {opts}=fixture();
  opts.compare=()=>({errorMessage:'sensitive path should not leave private capture'});
  const r=compareRow(opts);
  assert.equal(r.frames[0].match,false);
  assert.ok(!JSON.stringify(r).includes('sensitive'));
});
test('admission refuses unapproved relaxed thresholds',()=>{
  const {opts,setManifest}=fixture();
  opts.receipt.binding.pixelPolicy.maxDiffPixelRatio=.1;setManifest();
  assert.throws(()=>compareRow(opts),/unexpected-approved-pixel-policy/);
});

test('Journeys capture must bind the approved leaf, route, engine and every 390x900x1 frame',()=>{
  for(const change of [
    {test:'light preference, enlarged text and keyboard contact submission'},
    {project:'chromium-landscape-touch'}, {route:'/search'}, {target:'dialog'},
    {schedule:[]}, {schedule:[{viewport:[1440,900,1]}]},
    {schedule:[{viewport:[390,900,1]},{viewport:[390,900,3]}]},
  ]){
    const {opts}=fixture('journeys','journey-contact-received');
    Object.assign(opts.receipt.binding,change);
    opts.readCommitted=()=>{throw new Error('should reject before reading reference');};
    assert.throws(()=>compareRow(opts),/wrong-journey-binding/);
  }
});
