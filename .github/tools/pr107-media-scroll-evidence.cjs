const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const dir=process.argv[2],root=path.join(process.cwd(),'react-app','test-results'),app=path.join(process.cwd(),'react-app');
const snap='e2e/media/media-release.spec.ts-snapshots';
const cmp=require(path.join(app,'node_modules/playwright-core/lib/server/utils/comparators.js')).getComparator('image/png');
const canonical = v => Array.isArray(v) ? '['+v.map(canonical).join(',')+']' :
 v!==null && typeof v==='object' ? '{'+Object.keys(v).sort().map(k=>JSON.stringify(k)+':'+canonical(v[k])).join(',')+'}' : JSON.stringify(v);
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
function checked(f,max=28_000_000){const s=fs.lstatSync(f);assert(s.isFile()&&!s.isSymbolicLink()&&s.size>0&&s.size<max);return fs.readFileSync(f);}
const read=f=>JSON.parse(checked(f,4_000_000));
const log=checked(path.join(dir,'media.private.log'),16_000_000).toString();
const safeKeys = new Set(['native-result','actual-test-renderer-proof','isolated-browser-preflight','guarded-run-blocked','native-forced-stop']);
const events = new Map();
for (const line of log.split(/\r?\n/)) {
  if (!line.startsWith('{"key":')) continue;
  try { const row=JSON.parse(line); if(safeKeys.has(row.key)) events.set(row.key,row.value); } catch {}
}
const sandbox=events.get('actual-test-renderer-proof');
assert(sandbox&&sandbox.exactBrowserProcess===true&&sandbox.renderer.seccomp===2, 'Actual Media renderer proof missing');
assert.equal(events.get('isolated-browser-preflight')?.result,'passed');
const result=events.get('native-result');
assert(result&&[0,1].includes(result.exit)&&!result.signal&&!events.has('native-forced-stop'),'Native Media result incomplete');
assert.equal(Number(process.argv[3]),result.exit);
const approved=checked(path.join(dir,'approved-003.png'));
assert.equal(sha(approved),'78bc1e4fa7986e5957511b686e69a5f6026a33cbae1fe6d98fdf7a8d83580191');
const scopes=[],seen=new Set();let used=0;
assert(fs.lstatSync(root).isDirectory()&&!fs.lstatSync(root).isSymbolicLink(),'Native results folder unavailable or unsafe');
for(const sub of fs.readdirSync(root).sort()){
 const folder=path.join(root,sub);if(!fs.lstatSync(folder).isDirectory())continue;
 for(const file of fs.readdirSync(folder).filter(x=>/^sequence-media-.+[.]json$/.test(x)).sort()){
  const r=read(path.join(folder,file));const b=r.binding??{},state=b.state,p=b.project,scope=String(p)+'/'+String(state);
  if(seen.has(scope))throw Error('Duplicate native scope');seen.add(scope);
  const row={scope,refusal:r.manifestError??null,total:0,passed:0,failed:[],bindingDiff:[]};
  scopes.push(row);
  try{
   assert(r.complete&&r.kind==='sequence-comparison'&&r.sourceCommit===process.env.GITHUB_SHA&&r.sourceTree===process.env.MEDIA_SOURCE_TREE&&r.runId===process.env.GITHUB_RUN_ID&&r.attempt===process.env.GITHUB_RUN_ATTEMPT);
   assert(/^[a-z0-9-]+$/.test(p)&&/^media-(library|picker|detail-(ready|pending|deleted|restored))$/.test(state));
   assert.equal(file,'sequence-'+state+'.json');
   const name=path.basename(r.referenceManifest??'');
   assert(r.referenceManifest===snap+'/'+name&&name.startsWith('sequence-'+state)&&name.endsWith('-'+p+'-linux.json'));
   const mraw=checked(path.join(app,r.referenceManifest));assert.equal(sha(mraw),r.referenceManifestSha256);
   const m=JSON.parse(mraw), a=m.binding;
   row.bindingDiff=[...new Set([...Object.keys(a),...Object.keys(b)])].filter(k=>canonical(a[k])!==canonical(b[k])).sort();
   const disallowed=row.bindingDiff.filter(k=>!['environmentHash','dependencyHash'].includes(k));
   if(disallowed.length){row.blocked='non-metadata-drift:'+disallowed.join(',');continue;}
   assert.equal(a.pixelPolicy.threshold,.2);
   assert(a.pixelPolicy.maxDiffPixelRatio>=0&&a.pixelPolicy.maxDiffPixelRatio<=.01);
   const seenFrames=new Set();
   assert(r.results.length===m.images.length&&r.results.length>0&&r.results.length<=64);
   for(const x of r.results){
    const n=x.label; assert(/^(overview|[0-9]{3})$/.test(n)&&!seenFrames.has(n));seenFrames.add(n);
    const e=m.images.find(y=>y.name==='sequence-'+state+'-'+n+'.png');assert(e);
    const originalPath=path.join(app,snap,e.name.replace(/\.png$/,'-'+p+'-linux.png'));
    let ref=checked(originalPath);
    const filename=x.actual?.file;
    assert(filename==='sequence-'+state+'-'+n+'-actual.png');
    const actual=checked(path.join(folder,filename));assert.equal(sha(actual),x.actual.sha256);
    let prior=ref;
    if(p==='chromium-landscape-touch'&&state==='media-library'&&n==='003'){
      const old='f41ab4b26180e4779da41e8b9222c8e166d95641942d5c808e1985fb7c6e2545';
      assert.equal(sha(ref),old);
      if(e.sha256!==old){
        assert.equal(e.sha256,sha(approved));
        assert(/^[a-f0-9]{64}$/.test(b.environmentHash)&&name==='sequence-'+state+'-env-'+b.environmentHash+'-'+p+'-linux.json');
        ref=checked(path.join(app,snap,e.name.replace(/\.png$/,'-env-'+b.environmentHash+'-'+p+'-linux.png')));
        assert.equal(sha(ref),sha(approved));
      }
      prior=approved;used++;
    }else assert.equal(sha(ref),e.sha256);
    const error=cmp(actual,prior,a.pixelPolicy)?.errorMessage;
    row.total++;
    if(error)row.failed.push({frame:n,error:'pixel-or-dimension-mismatch'});else row.passed++;
   }
  }catch(e){row.blocked=e.code==='ENOENT'?'reference-or-capture-file-missing':'receipt-or-reference-invalid';}
 }
}
const summary={kind:'media-full-matrix-evidence',nativeExit:result.exit,sandbox,scopeCount:scopes.length,usedApproved003:used,scopeResults:scopes,
 passedFrames:scopes.reduce((a,x)=>a+x.passed,0),failedFrames:scopes.reduce((a,x)=>a+x.failed.length,0)};
fs.writeFileSync(path.join(dir,'sequence-summary.json'),JSON.stringify(summary)+'\n',{flag:'wx',mode:0o600});
console.log(JSON.stringify(summary));
if(summary.passedFrames!==141||scopes.length!==35||used!==1||scopes.some(x=>x.blocked||x.failed.length))process.exitCode=1;
