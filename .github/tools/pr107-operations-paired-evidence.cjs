const fs=require('node:fs'),p=require('node:path'),a=require('node:assert/strict');
const {createHash}=require('node:crypto'), {execFileSync}=require('node:child_process');
const h=b=>createHash('sha256').update(b).digest('hex');
const canon=x=>Array.isArray(x)?'['+x.map(canon).join(',')+']':x&&typeof x==='object'?'{'+Object.keys(x).sort().map(k=>JSON.stringify(k)+':'+canon(x[k])).join(',')+'}':JSON.stringify(x);
const [dest,guardPath,source,tree,run,attempt,kernel,render,environment,side,counterpart]=process.argv.slice(2);
const project='chromium-high-contrast',state='operations-cancel',base='react-app/e2e/operations/operations-release.spec.ts-snapshots/';
const hex=/^[0-9a-f]{64}$/;
const read=(f,max)=>{const s=fs.lstatSync(f);a.ok(s.isFile()&&!s.isSymbolicLink()&&s.nlink===1&&s.size>0&&s.size<=max&&fs.realpathSync(f)===p.resolve(f),'unsafe-evidence-file');return fs.readFileSync(f);};
const git=(file)=>execFileSync('git',['show',source+':'+file],{maxBuffer:12*1024*1024,timeout:8000});
const stage=(name,fn)=>{try{return fn()}catch{throw Error(name)}};
const compare=require(p.resolve('react-app/node_modules/playwright-core/lib/server/utils/comparators.js')).getComparator('image/png');
const compareImage=(actual,expected,policy)=>({actualSha256:h(actual),approvedSha256:h(expected),matched:!compare(actual,expected,policy)});
const partial={};
try{
 const controls=stage('sandbox-proof-missing',()=>read(guardPath,32768).toString().split('\n').filter(x=>x.startsWith('{')).map(JSON.parse).filter(x=>x.suite==='operations'));
 const sandbox=controls.find(x=>x.key==='actual-test-renderer-proof')?.value;
 const provider=kernel==='7.0.0-1018-aws'?'aws':kernel==='7.0.0-1020-azure'?'azure':null;
 a.ok(provider&&controls.some(x=>x.key==='operations-provider'&&x.value===provider)&&sandbox?.exactBrowserProcess===true&&sandbox.renderer.seccomp===2&&sandbox.renderer.filters>sandbox.engine.filters&&sandbox.renderer.ns>sandbox.engine.ns,'actual-renderer-qualification-missing');
 a.ok(controls.some(x=>x.key==='operations-full-matrix-receipt'&&x.value?.unchanged===true),'full-matrix-receipt-proof-missing');
 const result=stage('playwright-result-missing',()=>JSON.parse(read(p.join(dest,'results.private.json'),2*1024*1024)));
 const exact=result.suites?.[0]?.specs?.[0];a.equal(result.suites.length,1);a.equal(result.suites[0].specs.length,1);
 a.equal(exact?.title,'operations center is accessible responsive and visually stable');a.equal(exact.tests.length,1);a.equal(exact.tests[0].projectName,project);a.equal(exact.tests[0].results.length,1);
 const testResult=exact.tests[0].results[0];
 const stillName='operations-center-'+project+'.png';
 const folder=p.join(dest,'case-files');
 const rows=fs.readdirSync(folder,{withFileTypes:true}).filter(x=>x.isDirectory()&&x.name!=='attachments');
 a.ok(rows.length===1&&/^[A-Za-z0-9_-]+$/.test(rows[0].name),'wrong-candidate-result-directory');
 const output=p.join(folder,rows[0].name);
 a.ok(['passed','failed'].includes(testResult.status),'native-test-did-not-complete');
 const errors=testResult.errors??[];
 const classify=e=>{
  const s=String(e?.message??'').slice(0,32000).replace(/\x1b\[[0-9;]*[A-Za-z]/g,'');
  let stage='other-native-assertion', property=null, expectedPx=null, receivedPx=null;
  const location=e?.location??{};
  const stackLine=/operations-release\.spec\.ts:(\d{1,4}):\d{1,3}/.exec(String(e?.stack??'').slice(0,32000));
  const sourceLine=String(location.file??'').endsWith('/operations-release.spec.ts')&&Number.isInteger(location.line)&&location.line>0&&location.line<2000?location.line:stackLine?Number(stackLine[1]):null;
  if(/outline-(?:width|offset|style)|genuine keyboard focus change/.test(s)){
   stage='dialog-keyboard-focus';
   property=/outline-(width|offset|style)/.exec(s)?.[1]??null;
   expectedPx=/Expected(?: string)?:\s*"?(\d{1,2})px/.exec(s)?.[1]??null;
   receivedPx=/Received(?: string)?:\s*"?(\d{1,2})px/.exec(s)?.[1]??null;
  }else if(/Sequence operations-cancel (overview|000) needs an independently approved reference/.test(s))stage='dialog-reference';
  else if(s.includes(stillName))stage='center-still';
  else if(/Backdrop must paint|backgroundHit/.test(s))stage='dialog-backdrop';
  else if(/modalPaint|actualCard|paint.foreground|paint.background|CanvasText/.test(s))stage='dialog-forced-palette';
  else if(/Timed out|Timeout/.test(s))stage='timeout';
  return {stage,property,expectedPx,receivedPx,sourceLine};
 };
 const failures=errors.map(classify), errorKinds=failures.map(x=>x.stage);
 Object.assign(partial,{provider,kernel,nativeStatus:testResult.status,rendererSandbox:true,
  fullMatrixReceiptUnchanged:true,firstFailure:failures[0]??null,
  firstNonVisualFailure:failures.find(x=>!['center-still','dialog-reference'].includes(x.stage))??null,errorKinds});
 const still=compareImage(read(p.join(output,'current-'+stillName),12*1024*1024),git(base+'operations-center-'+project+'-'+project+'-linux.png'),{maxDiffPixelRatio:0.01,threshold:0.2});
 partial.still=still;
 const r=stage('dialog-receipt-missing',()=>JSON.parse(read(p.join(output,'sequence-'+state+'.json'),262144)));
 a.ok(r.complete&&r.kind==='sequence-comparison'&&r.schemaVersion===1&&r.sourceCommit===source&&r.sourceTree===tree&&String(r.runId)===run&&String(r.attempt)===attempt,'wrong-dialog-source-or-attempt');
 const ref=p.resolve(base+'sequence-'+state+'-'+project+'-linux.json');
 const refBytes=git(p.relative(process.cwd(),ref));
 const m=JSON.parse(refBytes);const b=r.binding;
 a.ok(b.project===project&&b.state===state&&hex.test(b.environmentHash)&&b.dependencyHash===render&&hex.test(render),'wrong-dialog-binding');
 const nonMetadata=[...new Set([...Object.keys(m.binding),...Object.keys(b)])].filter(k=>!['dependencyHash','environmentHash'].includes(k)&&canon(b[k])!==canon(m.binding[k]));
 a.equal(nonMetadata.length,0,'dialog-binding-changed-outside-metadata');
 a.equal(canon(b.pixelPolicy),canon({maxDiffPixelRatio:0.02,threshold:0.2}));
 const labels=['overview','000'];a.equal(r.results.length,labels.length);
 const frames=labels.map((label,i)=>{
  const f=r.results[i], stem='sequence-'+state+'-'+label, approved=m.images[i];
  a.ok(f.index===i&&f.label===label&&f.actual.file===stem+'-actual.png'&&approved.name===stem+'.png','wrong-dialog-frame-identity');
  const x=compareImage(read(p.join(output,f.actual.file),12*1024*1024),git(base+stem+'-'+project+'-linux.png'),b.pixelPolicy);
  a.ok(x.actualSha256===f.actual.sha256&&x.approvedSha256===approved.sha256,'wrong-dialog-image-digest');
  return {label,...x};
 });
 const row=read(p.join(dest,'native.private.log'),2097152).toString().split('\n').map(x=>x.replace(/\x1b\[[0-9;]*[A-Za-z]/g,'')).filter(x=>x.startsWith('sequence-environment-evidence ')).map(x=>JSON.parse(x.slice('sequence-environment-evidence '.length))).find(x=>x.environmentHash===b.environmentHash);
 a.ok(row?.schemaVersion===1&&typeof row.serializedPreimage==='string'&&row.serializedPreimage.length<=4096&&h(row.serializedPreimage)===b.environmentHash,'runtime-preimage-unavailable-or-wrong');
 a.ok(['before','after'].includes(side)&&/^[0-9]{1,20}$/.test(counterpart)&&b.environmentHash===environment,'saved-counterpart-environment-mismatch');
 const rt=JSON.parse(row.serializedPreimage).runtime;
 a.ok(rt.browserVersion==='159.0.8154.58'&&rt.kernel===kernel&&rt.runnerImage==='ubuntu24'&&rt.runnerVersion==='20261129.29.1'&&rt.node==='v24.20.0'&&hex.test(rt.fontsHash),'runtime-profile-mismatch');
 const report={kind:'operations-scoped-evidence',source,tree,run,attempt,provider,side,counterpart,stage:'scoped-compare',browser:rt.browserVersion,kernel,runnerImage:rt.runnerImage,runnerVersion:rt.runnerVersion,fontsHash:rt.fontsHash,environmentHash:b.environmentHash,dependencyHash:b.dependencyHash,binding:b,priorReferenceSha256:h(refBytes),still,frames,nativeStatus:testResult.status,errorKinds,firstFailure:partial.firstFailure,firstNonVisualFailure:partial.firstNonVisualFailure,rendererSandbox:true,fullMatrixReceiptUnchanged:true};
 // Closed, allowlisted binding compared above with committed metadata; raw images/logs are never published.
 console.log(JSON.stringify(report));
 if(!still.matched||frames.some(x=>!x.matched)||errorKinds.some(x=>x!=='dialog-reference'))process.exitCode=1;
}catch(e){const allowed=/^[a-z0-9-]{1,80}$/.test(e.message)?e.message:'operations-evidence-schema-or-inventory-failure';console.log(JSON.stringify({kind:'operations-scoped-evidence',source,tree,run,attempt,status:'incomplete',reason:allowed,...partial}));process.exitCode=2;}
