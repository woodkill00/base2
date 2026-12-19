'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {execFileSync} = require('node:child_process');
const {validJourneyBinding} = require('../release-tools/adjacent-native-plan.cjs');

const SUITES = {
  journeys: ['e2e/journeys/public-journeys.spec.ts-snapshots', 3, /^journey-contact-received$/, .001],
  volcano: ['e2e/layout/volcano-preservation.spec.ts-snapshots', 22, /^named-route-[a-f0-9]{20}$/, 0],
  workspace: ['e2e/workspace/workspace-release.spec.ts-snapshots', 24, /^workspace-(?:exports|imports|records|schema)$/, .01],
};
const FORM_DIGESTS={"named-route-f07688a6603ccb2cfb12":{"old":"7408933f7ff48a1e86d0b2337f74e85cf2a4c0aba81b03b3f7c2d3dbe19dccca","new":"d0c57404324d4ec0e8be20b52f6bf88f8552f89a6b5902440b9cbc06ff744fe4"},"named-route-4aca76737b8f900cafe4":{"old":"c378cc9ecc9f3e07a1c67ad85021f60167ab84e8bfa7c0320e04a2a93ed2bca9","new":"b476370cb8eda4495b21b251209ad6965b96877700e247a52803e095ad3027a9"}};
const LIMIT = 512*1024;
const PNG = 28_000_000;
const HEX = /^[a-f0-9]{64}$/;
const SHA = /^[a-f0-9]{40}$/;
const SAFE = /^[a-z0-9-]{1,64}$/;
const LABEL = /^(?:overview|[0-9]{3})$/;
const sha = b => crypto.createHash('sha256').update(b).digest('hex');
const canonical = v => Array.isArray(v) ? v.map(canonical) :
  v && typeof v === 'object' ? Object.fromEntries(Object.keys(v).sort().map(k=>[k,canonical(v[k])])) : v;
const eq=(a,b)=>JSON.stringify(canonical(a))===JSON.stringify(canonical(b));
const requireRow=(ok, tag)=>{if(!ok) throw new Error(tag);};

function regular(root, f, limit) {
  const abs = path.resolve(root, f);
  requireRow(abs.startsWith(root+path.sep) && fs.realpathSync(abs)===abs, 'unsafe-evidence-path');
  const info = fs.lstatSync(abs);
  requireRow(info.isFile() && info.size>0 && info.size<=limit, 'invalid-evidence-size');
  return fs.readFileSync(abs);
}
function committed(checkout, source, name, limit) {
  const data=execFileSync('git',['-C',checkout,'show',source+':react-app/'+name],{
    maxBuffer:limit+1,timeout:6000,stdio:['ignore','pipe','pipe']});
  requireRow(data.length>0&&data.length<=limit,'invalid-evidence-size');
  return data;
}
function compareRow({suite, id, receipt, filename, readActual, readCommitted, compare, allowExactFormRelink=false}) {
  const [snap,, validState, approvedRatio] = SUITES[suite];
  requireRow(receipt?.kind==='sequence-comparison' && receipt.schemaVersion===1 &&
    receipt.complete===true && receipt.sourceCommit===id.source && receipt.sourceTree===id.tree &&
    receipt.runId===id.run && receipt.attempt===id.attempt, 'missing-or-wrong-attempt');
  const binding=receipt.binding;
  requireRow(binding&&SAFE.test(binding.project)&&validState.test(binding.state)
    &&HEX.test(binding.dependencyHash)&&HEX.test(binding.environmentHash), 'unexpected-scope');
  if(suite==='journeys') requireRow(validJourneyBinding(binding),'wrong-journey-binding');
  const {project,state}=binding;
  requireRow(filename==='sequence-'+state+'.json','unexpected-scope');
  const legacy='sequence-'+state+'-'+project+'-linux.json';
  const scoped='sequence-'+state+'-env-'+binding.environmentHash+'-'+project+'-linux.json';
  const selected=receipt.referenceManifest;
  requireRow(selected===snap+'/'+legacy || selected===snap+'/'+scoped, 'wrong-reference-manifest');
  const reference=readCommitted(selected,LIMIT);
  requireRow(sha(reference)===receipt.referenceManifestSha256,'reference-digest-mismatch');
  const manifest=JSON.parse(reference);
  const expected=manifest.binding;
  requireRow(manifest.schemaVersion===1&&expected&&expected.project===project&&expected.state===state,'wrong-reference-manifest');
  const differingFields=[...new Set([...Object.keys(binding),...Object.keys(expected)])]
    .filter(k=>!eq(binding[k],expected[k])).sort();
  requireRow(differingFields.every(k=>['dependencyHash','environmentHash'].includes(k)), 'non-metadata-binding-drift');
  const policy=expected.pixelPolicy;
  requireRow(policy&&Object.keys(policy).sort().join(',')==='maxDiffPixelRatio,threshold'&&
    policy.threshold===.2&&Number.isFinite(policy.maxDiffPixelRatio)&&
    policy.maxDiffPixelRatio===approvedRatio,'unexpected-approved-pixel-policy');
  requireRow(Array.isArray(receipt.results)&&Array.isArray(manifest.images)&&
    receipt.results.length===manifest.images.length&&receipt.results.length>0&&receipt.results.length<=64,'incomplete-frame-inventory');
  const row={project,state,suite,referenceSha256:sha(reference),differingFields,
    dependencyHash:binding.dependencyHash,environmentHash:binding.environmentHash,frames:[]};
  let size=0;
  const seen=new Set();
  for (const [i,frame] of receipt.results.entries()) {
    const label=frame.label, stem='sequence-'+state+'-'+label;
    const approved=manifest.images[i];
    requireRow(LABEL.test(label)&&!seen.has(label)&&frame.index===i&&approved?.name===stem+'.png'&&
      HEX.test(approved.sha256)&&frame.actual?.file===stem+'-actual.png'&&HEX.test(frame.actual.sha256),
      'wrong-frame-identity');
    seen.add(label);
    const ref=readCommitted(snap+'/'+stem+'-'+project+'-linux.png',PNG);
    const actual=readActual(frame.actual.file,PNG);
    size+=actual.length+ref.length;
    const refSha=sha(ref);
    const pin=FORM_DIGESTS[state];
    const relink=allowExactFormRelink && suite==='volcano' && project==='chromium' && (label==='overview'||label==='000')
      && pin && approved.sha256===pin.old && refSha===pin.new;
    requireRow(size<=128*1024*1024&&(refSha===approved.sha256||relink)&&sha(actual)===frame.actual.sha256,'frame-digest-or-budget');

    const difference=compare(actual,ref,policy);
    const item={label,approvedSha256:refSha,actualSha256:frame.actual.sha256,match:!difference,...(relink?{historicalManifestFrameSha256:approved.sha256}:{})};
    if(suite==='volcano' && difference && typeof compare.describe==='function') item.geometry=compare.describe(actual,ref,difference);
    row.frames.push(item);
  }
  return row;
}
function baselineScopes(checkout, approvedBase, suite, engine) {
  const [snap, expectedTotal, stateMatches] = SUITES[suite];
  const data=execFileSync('git',['-C',checkout,'ls-tree','-r','--name-only','-z',approvedBase,'react-app/'+snap],{
    maxBuffer:2*1024*1024,timeout:5000,stdio:['ignore','pipe','pipe']});
  const all=new Set();
  for(const file of data.toString('ascii').split('\0')){
    const rel=file.replace(/^react-app\//,'');
    if(!rel.startsWith(snap+'/sequence-')||!rel.endsWith('-linux.json')||rel.includes('-env-')) continue;
    const manifest=JSON.parse(committed(checkout,approvedBase,rel,LIMIT));
    const b=manifest.binding;
    requireRow(b&&SAFE.test(b.project)&&stateMatches.test(b.state),'invalid-approved-scope');
    if(suite==='journeys') requireRow(validJourneyBinding(b),'wrong-journey-binding');
    requireRow(rel===snap+'/sequence-'+b.state+'-'+b.project+'-linux.json','invalid-approved-scope');
    const scope=b.project+'/'+b.state;
    requireRow(!all.has(scope),'invalid-approved-scope');
    all.add(scope);
  }
  requireRow(all.size===expectedTotal,'invalid-approved-scope-count');
  return new Set([...all].filter(x=>engine==='all'||
    (engine==='chromium'?x.startsWith('chromium'):engine==='other'?(x.startsWith('firefox')||x.startsWith('webkit')):x.startsWith(engine))));
}

function scopedExpected(baseline, requested) {
  if (requested === undefined) return baseline;
  requireRow(Array.isArray(requested) && requested.length > 0 && requested.length <= 80,
    'invalid-target-scope-plan');
  const set = new Set(requested);
  requireRow(set.size === requested.length && [...set].every(k => typeof k === 'string' && baseline.has(k)),
    'invalid-target-scope-plan');
  return set;
}

function missingExpected(expected, seen) {
  return [...expected].filter(k => !seen.has(k)).sort();
}

function collect({suite,id,output,checkout,exits,compare,approvedBase,engine="all",target}) {
  requireRow(SUITES[suite]&&["all","chromium","other","firefox","webkit"].includes(engine)&&SHA.test(id.source)&&SHA.test(id.tree)&&SHA.test(approvedBase)&&/^[1-9][0-9]{0,19}$/.test(id.run)&&
    /^[1-9][0-9]{0,5}$/.test(id.attempt),'invalid-run-identity');
  const head=execFileSync('git',['-C',checkout,'rev-parse','HEAD','HEAD^{tree}'],{encoding:'ascii',timeout:5000}).trim().split(/\s+/);
  requireRow(eq(head,[id.source,id.tree]),'checkout-identity-mismatch');
  const baselinePath='react-app/'+SUITES[suite][0];
  try {
    execFileSync('git',['-C',checkout,'merge-base','--is-ancestor',approvedBase,id.source],{timeout:5000,stdio:'pipe'});
    execFileSync('git',['-C',checkout,'diff','--quiet',approvedBase,id.source,'--',baselinePath],{timeout:5000,stdio:'pipe'});
  } catch { throw new Error('approved-baseline-not-unchanged-ancestor'); }
  requireRow(Array.isArray(exits)&&exits.length>=1&&exits.length<=3&&exits.every(x=>Number.isInteger(x)&&x>=0&&x<=255),'invalid-native-exit');
  const expected=scopedExpected(baselineScopes(checkout,approvedBase,suite,engine),target);
  requireRow(expected.size>0,"invalid-approved-scope-count");
  let entries=0;
  let exactFormPolicy=false;
  if(suite==='volcano' && target===undefined) {
    const policy=JSON.parse(fs.readFileSync(process.env.BASE2_EXACT_FORM_PINS));
    requireRow(policy.source===id.source&&policy.tree===id.tree,'wrong-form-proposal-source');
    const states={Contact:'named-route-f07688a6603ccb2cfb12',Signup:'named-route-4aca76737b8f900cafe4'};
    requireRow(policy.capturePairs.length===2 && new Set(policy.capturePairs.map(x=>x.case)).size===2 &&
      policy.capturePairs.every(x=>states[x.case] && x.reviewFrame==='overview' && x.alsoRepresents==='000' &&
      FORM_DIGESTS[states[x.case]].old===x.approvedSha256 && FORM_DIGESTS[states[x.case]].new===x.observedSha256),
      'wrong-form-proposal-source');
    exactFormPolicy=true;
  }
  const rows=[], seen=new Set(), rejects=new Set();
  function walk(dir, depth) {
    requireRow(depth<=5,'directory-depth-limit');
    for(const entry of fs.readdirSync(dir,{withFileTypes:true}).sort((a,b)=>a.name.localeCompare(b.name))){
      requireRow(++entries<=15000,'capture-inventory-limit');
      const abs=path.join(dir,entry.name);
      if(entry.isSymbolicLink()) throw new Error('symlink-in-capture');
      if(entry.isDirectory()){walk(abs,depth+1);continue;}
      if(!/^sequence-[a-z0-9-]{1,180}\.json$/.test(entry.name)) continue;
      try {
        const receipt=JSON.parse(regular(dir,entry.name,LIMIT));
        if(receipt.kind!=='sequence-comparison') continue;
        const row=compareRow({suite,id,receipt,filename:entry.name,compare,allowExactFormRelink:target!==undefined||exactFormPolicy,
          readActual:(f,max)=>regular(dir,f,max),readCommitted:(f,max)=>committed(checkout,approvedBase,f,max)});
        const scope=row.project+'/'+row.state;
        requireRow(expected.has(scope),'unexpected-engine-or-scope');
        requireRow(!seen.has(scope),'duplicate-scope');
        seen.add(scope); if(target===undefined && suite==='volcano'){
          const policy=JSON.parse(fs.readFileSync(process.env.BASE2_EXACT_FORM_PINS));
          requireRow(policy.source===id.source&&policy.tree===id.tree,'wrong-form-proposal-source');
          const formState={Contact:'named-route-f07688a6603ccb2cfb12',Signup:'named-route-4aca76737b8f900cafe4'};
          const pin=policy.capturePairs.find(p=>formState[p.case]===row.state);
          if(pin) for(const frame of row.frames){
            if((frame.label==='overview'||frame.label==='000')&&!frame.match&&
               frame.approvedSha256===pin.approvedSha256&&frame.actualSha256===pin.observedSha256)
              frame.ownerApprovedExactReplacementMatch=true;
          }
        }
        rows.push(row);
      } catch(e){
        const safe=/^(?:missing-or-wrong-attempt|unexpected-scope|wrong-journey-binding|wrong-reference-manifest|reference-digest-mismatch|non-metadata-binding-drift|unexpected-approved-pixel-policy|incomplete-frame-inventory|unexpected-engine-or-scope|wrong-frame-identity|frame-digest-or-budget|duplicate-scope)$/.test(e?.message??'');
        rejects.add(safe?e.message:'receipt-or-reference-unavailable');
      }
      requireRow(rows.length<=80,'scope-limit');
    }
  }
  walk(output,0);
  const missingScopes=missingExpected(expected,seen);
  if(missingScopes.length) rejects.add('incomplete-required-scope-count');
  const frameMatches=rows.flatMap(r=>r.frames).filter(f=>f.match).length;
  const frameCount=rows.reduce((n,r)=>n+r.frames.length,0);
  if(frameMatches!==frameCount) rejects.add('existing-tolerance-mismatch');
  return {kind:'base2-adjacent-evidence',schemaVersion:1,suite,engine,...id,approvedBase,nativeExits:exits,scopeCount:rows.length,
    expectedScopes:expected.size,missingScopes,frameCount,frameMatches,blockers:[...rejects].sort(),rows};
}

if (require.main===module) {
  try {
    const [suite,app,output,exits,engine='all',lane,...unexpected]=process.argv.slice(2);
    requireRow(unexpected.length===0,'invalid-target-scope-plan');
    let target;
    if(lane !== undefined) {
      requireRow(lane===`aws:${suite}:${engine}` || lane===`azure:${suite}:${engine}`,
        'invalid-target-scope-plan');
      const plan=require('./pr107-adjacent-targets.json');
      requireRow(Object.hasOwn(plan,lane),'invalid-target-scope-plan');
      target=plan[lane].scopes.map(row=>row.project+'/'+row.state);
    }
    const checkout=fs.realpathSync(app), root=fs.realpathSync(output);
    const compare=require(path.join(checkout,'react-app/node_modules/playwright-core/lib/server/utils/comparators.js')).getComparator('image/png');
    const result=collect({suite,checkout,output:root,exits:JSON.parse(exits),compare,engine,target,
      approvedBase:process.env.BASE2_APPROVED_REFERENCE_BASE,
      id:{source:process.env.BASE2_EVIDENCE_SOURCE,tree:process.env.BASE2_EVIDENCE_TREE,
           run:process.env.GITHUB_RUN_ID,attempt:process.env.GITHUB_RUN_ATTEMPT}});
    console.log(JSON.stringify(result));
    if(result.blockers.length) process.exitCode=2;
  } catch(e){
    const known=/^(?:invalid-run-identity|checkout-identity-mismatch|approved-baseline-not-unchanged-ancestor|invalid-native-exit|directory-depth-limit|capture-inventory-limit|scope-limit|symlink-in-capture|invalid-approved-scope|invalid-approved-scope-count|wrong-journey-binding|invalid-target-scope-plan)$/;
    console.log(JSON.stringify({kind:'base2-adjacent-evidence',status:'incomplete',reason:known.test(e?.message)?e.message:'evidence-reader-unavailable'}));
    process.exitCode=2;
  }
}
module.exports={compareRow,SUITES,baselineScopes,scopedExpected,missingExpected,collect};
