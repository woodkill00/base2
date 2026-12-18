const assert=require('node:assert/strict');
const {spawn,spawnSync}=require('node:child_process');
const path=require('node:path');
const {planFor,command,validateInventory,childEnvironment,nativeCompletion,partialNativeFailure}=require('./required-adjacent-chromium-plan.cjs');
const os=require('node:os');
const fs=require('node:fs');
const http=require('node:http');
const proof=(key,value)=>console.log(JSON.stringify({lane:'required-adjacent-chromium',suite:
  ['journeys','volcano','workspace','workspace-compact-diagnostic','workspace-high-contrast-diagnostic'].includes(process.argv[2]) ? process.argv[2] : null,key,value}));
function status(pid) {
  try {
    const s=fs.readFileSync('/proc/'+pid+'/status','utf8');
    const a=k=>s.split('\n').find(x=>x.startsWith(k+':'))?.split(':')[1]?.trim();
    return {uid:Number(a('Uid')?.split(/\s+/)[1]),ns:a('NSpid')?.split(/\s+/).length||0,seccomp:Number(a('Seccomp')),filters:Number(a('Seccomp_filters'))};
  } catch {return null;}
}
async function evidence(session,proc,exclude) {
  const rows=(await session.send('SystemInfo.getProcessInfo')).processInfo;
  if(!rows.some(x=>x.type==='browser'&&x.id===proc.pid))return null;
  const engine=status(proc.pid);
  for(const row of rows.filter(x=>x.type==='renderer'&&!exclude.has(x.id))) {
    const actual=status(row.id);
    if(actual&&engine&&actual.uid===process.getuid()&&engine.uid===process.getuid()&&actual.seccomp===2&&actual.filters>engine.filters&&actual.ns>engine.ns)
      return {engine,renderer:actual,exactBrowserProcess:true};
  }
  return null;
}
function resultCode(result, proof, forcedExit) {
  if (forcedExit !== null) return forcedExit;
  if (result.exit === 0 && !proof) return 2;
  return result.exit ?? (128+(require('node:os').constants.signals[result.signal]||0));
}
exports.resultCode = resultCode;
function bounded(operation, timeout=1500) {
  let timer;
  return Promise.race([Promise.resolve().then(operation),
    new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('cleanup timeout')),timeout);})])
    .finally(()=>clearTimeout(timer));
}
if (require.main === module) (async()=>{
  const fixture=http.createServer((_,r)=>r.end('guarded-fixture'));
  let phase='inventory',bs,browser,monitor,native,watchdog,actualRenderer,privateLog;
  let forcedExit=null;
  function terminate(signal='SIGTERM') {
    if(native?.pid) try { process.kill(-native.pid,signal); } catch {}
  }
  function interrupt(code, signal='SIGTERM') {
    forcedExit ??= code;
    process.exitCode = forcedExit;
    terminate(signal);
    setTimeout(()=>terminate('SIGKILL'),3000).unref();
  }
  for(const [sig,code] of [['SIGTERM',143],['SIGINT',130]]) {
    process.once(sig,()=>interrupt(code,sig));
  }
  try {
    assert.notEqual(process.getuid(),0);
    assert.equal(process.argv.length,6);
    const [expectedHead,expectedTree,deadlineText]=process.argv.slice(3);
    if(!/^[a-f0-9]{40}$/.test(expectedHead)||!/^[a-f0-9]{40}$/.test(expectedTree)||
       !/^[1-9][0-9]{0,9}$/.test(deadlineText)) throw Error('invalid-required-source');
    const deadline=Number(deadlineText);
    const remaining=()=>Math.floor((deadline-os.uptime())*1000);
    const requireBudget=margin=>{
      if(remaining()<margin) { interrupt(124); throw Error('required-deadline-exhausted'); }
    };
    const verifySource=()=>{
      function git(...args){
        const r=spawnSync('/usr/bin/git',['-c','core.fsmonitor=false','-c','core.hooksPath=/dev/null',...args],
          {cwd:process.cwd(),env:{...process.env,GIT_OPTIONAL_LOCKS:'0'},encoding:'utf8',
            timeout:Math.min(4000,Math.max(500,remaining()-7000)),maxBuffer:1024*1024});
        if(r.error||r.status!==0) throw Error('required-source-unavailable');
        return r.stdout.trim();
      }
      if(git('rev-parse','HEAD','HEAD^{tree}')!==expectedHead+'\n'+expectedTree||
         git('status','--porcelain=v1','--untracked-files=all')!=='')
        throw Error('required-source-changed');
    };
    const suite=process.argv[2], plan=planFor(suite);
    const project=path.join(process.cwd(),'react-app');
    const destination=path.join(process.cwd(),'.artifacts','adjacent-required-chromium',
      process.env.GITHUB_RUN_ID+'-'+process.env.GITHUB_RUN_ATTEMPT,suite);
    requireBudget(18000);
    verifySource();
    fs.mkdirSync(path.dirname(destination),{recursive:true,mode:0o700});
    if(fs.realpathSync(path.dirname(destination))!==path.dirname(destination))
      throw Error('unsafe-required-evidence-directory');
    fs.mkdirSync(destination,{mode:0o700});
    const list=spawnSync(process.execPath,command(suite,true,destination),{
      cwd:project,env:childEnvironment(process.env,null,destination),encoding:'utf8',
      timeout:Math.min(45000, Math.max(1000,remaining()-16000)),maxBuffer:4*1024*1024});
    if(list.stdout) fs.writeFileSync(path.join(destination,'list.private.json'),list.stdout,{flag:'wx',mode:0o600});
    if(list.stderr) fs.writeFileSync(path.join(destination,'list.stderr.private.log'),list.stderr,{flag:'wx',mode:0o600});
    if(list.error?.code==='ETIMEDOUT'){interrupt(124);throw Error('required-deadline-exhausted');}
    if(list.error||list.status!==0) throw Error('unexpected-adjacent-inventory');
    const listing=JSON.parse(list.stdout);
    const listedDigest=validateInventory(listing,suite,true);
    verifySource();
    proof('required-inventory',{sourceCommit:expectedHead,sourceTree:expectedTree,
      runId:process.env.GITHUB_RUN_ID,runAttempt:process.env.GITHUB_RUN_ATTEMPT,
      cases:plan.count,inventorySha256:listedDigest});
    if(suite==='workspace-compact-diagnostic'||suite==='workspace-high-contrast-diagnostic'){
      phase='workspace-font-fingerprint';
      requireBudget(35000);
      const loader=require(path.join(project,'node_modules/playwright/lib/transform/transform.js'));
      const sequence=await loader.requireOrImport(path.join(project,'e2e/sequence-reference.ts'));
      const originalPrint=console.log;
      let runtime;
      try {console.log=()=>{}; runtime=sequence.sequenceRuntime('159.0.8154.58');}
      finally {console.log=originalPrint;}
      const expected='412380f8c3c4e1c6534e03ae8d96752b8cbbae3dc899f8a0c37ab5a093265c44';
      const observed=/^[a-f0-9]{64}$/.test(runtime?.fontsHash)?runtime.fontsHash:null;
      proof('workspace-font-fingerprint',{expected,observed,match:observed===expected,browserObserved:false});
      if(observed!==expected) throw Error('workspace-font-fingerprint-mismatch');
      verifySource();
    }
    requireBudget(20000);
    phase='sandbox-launch';
    const protectedPW='/var/lib/base2-adjacent-tools/playwright-core';
    for(let below=protectedPW;;below=path.dirname(below)){
      const st=fs.lstatSync(below);
      if(!st.isDirectory()||st.uid!==0||(st.mode&0o022)) throw Error('untrusted-protected-playwright');
      if(below==='/')break;
    }
    assert.equal(require(protectedPW+'/package.json').version,'1.58.2');
    assert.equal(require(path.join(project,'node_modules/playwright-core/package.json')).version,'1.58.2');
    const {chromium}=require(protectedPW);
    bs=await chromium.launchServer({headless:true,chromiumSandbox:true,host:'127.0.0.1',executablePath:'/opt/google/chrome/chrome',timeout:12000});
    const proc=bs.process();
    phase='policy-and-binary';
    assert.equal(fs.realpathSync('/proc/'+proc.pid+'/exe'),'/opt/google/chrome/chrome');
    assert.match(fs.readFileSync('/proc/'+proc.pid+'/attr/apparmor/current','utf8').trim(),/^chrome(?: \([a-z]+\))?$/);
    assert.equal(require('node:crypto').createHash('sha256').update(fs.readFileSync('/proc/'+proc.pid+'/exe')).digest('hex'),
      '092687bd554ab5982cee5f63fb2c3b447463591401fa182a7e31b4a130013c99');
    assert(!proc.spawnargs.includes('--no-sandbox'));
    browser=await chromium.connect(bs.wsEndpoint(),{timeout:6000});
    assert.equal(browser.version(),'159.0.8154.58');
    const cdp=await browser.newBrowserCDPSession();
    phase='sandbox-and-loopback';
    await new Promise((yes,no)=>{fixture.once('error',no);fixture.listen(0,'127.0.0.1',yes);});
    const page=await browser.newPage();
    await page.goto('http://127.0.0.1:'+fixture.address().port,{timeout:6000});
    assert.equal(await page.locator('body').innerText(),'guarded-fixture');
    assert(await evidence(cdp,proc,new Set()),'sandbox renderer unavailable');
    const before=new Set((await cdp.send('SystemInfo.getProcessInfo')).processInfo
                         .filter(x=>x.type==='renderer').map(x=>x.id));
    await page.close();
    proof('isolated-browser-preflight',{result:'passed',chrome:browser.version(),image:process.env.ImageVersion,kernel:require('node:os').release()});
    phase='native-adjacent-chromium';
    if (forcedExit !== null) throw new Error('terminated before native suite');
    requireBudget(10000);
    verifySource();
    privateLog=fs.openSync(path.join(destination,'native.private.log'),'wx',0o600);
    native=spawn(process.execPath,command(suite,false,destination),{
      cwd:project, detached:true, env:childEnvironment(process.env,bs.wsEndpoint(),destination),
      stdio:['ignore',privateLog,privateLog],
    });
    let busy=false;
    monitor=setInterval(async()=>{
      if(busy||actualRenderer)return;
      busy=true;
      try {
        const targets=(await cdp.send('Target.getTargets')).targetInfos;
        if (targets.some(row=>row.type==='page' && row.url.startsWith('http://127.0.0.1:'+plan.port+'/')))
          actualRenderer=await evidence(cdp,proc,before);
      }catch{}finally{busy=false;}
    },150);
    watchdog=setTimeout(()=>interrupt(124),Math.max(1,remaining()-8000));
    const result=await new Promise((resolve,reject)=>{
      native.once('error',reject);
      native.once('exit',(exit,signal)=>resolve({exit,signal}));
    });
    clearTimeout(watchdog);
    proof('native-result',result);
    proof('actual-test-renderer-proof',actualRenderer||'unavailable');
    let complete=false;
    if(forcedExit===null){
      requireBudget(6000);
      verifySource();
      try {
        const reportPath=path.join(destination,'results.private.json');
        const info=fs.lstatSync(reportPath);
        if(!info.isFile()||info.size<1||info.size>8*1024*1024)
          throw Error('incomplete-required-chromium-reporter');
        const report=JSON.parse(fs.readFileSync(reportPath,'utf8'));
        const failure=partialNativeFailure(report,suite,listing);
        if(failure) proof('first-native-failure',failure);
        const verdict=nativeCompletion(report,suite);
        complete=verdict.complete;
        proof('required-native-inventory',{cases:plan.count,inventorySha256:verdict.verified,complete,
          expected:report.stats.expected,unexpected:report.stats.unexpected,flaky:report.stats.flaky,
          skipped:report.stats.skipped});
      } catch {
        proof('required-native-inventory',{cases:plan.count,complete:false,reason:'incomplete-reporter'});
      }
    }
    if(forcedExit !== null) proof('native-forced-stop',{exitCode:forcedExit});
    process.exitCode=resultCode(result,actualRenderer&&complete,forcedExit);
  } catch(error) {
    const raw=String(error?.message||'');
    const category=/No usable sandbox/i.test(raw) ? 'chromium-no-usable-sandbox' :
      /Operation not permitted|Failed to move to new namespace/i.test(raw) ? 'chromium-namespace-denied' :
      /sandbox renderer unavailable/i.test(raw) ? 'sandbox-renderer-unavailable' :
      /unexpected-adjacent-inventory|required-chromium-inventory/i.test(raw) ? 'required-chromium-inventory-changed' :
      /required-deadline-exhausted/i.test(raw) ? 'required-deadline-exhausted' :
      /required-source/i.test(raw) ? 'required-source-unverified' :
      /untrusted-protected-playwright/i.test(raw) ? 'adjacent-protected-playwright-untrusted' : 'unclassified';
    proof('guarded-run-blocked',{phase,category});
    process.exitCode=forcedExit ?? 2;
  } finally {
    clearTimeout(watchdog);
    clearInterval(monitor);
    terminate('SIGKILL');
    if(privateLog!==undefined)fs.closeSync(privateLog);
    if(browser) await bounded(()=>browser.close()).catch(()=>{process.exitCode ||= 2;});
    if(bs) await bounded(()=>bs.close()).catch(async()=>{
      process.exitCode ||= 2;
      await bounded(()=>bs.kill()).catch(()=>{});
    });
    if(fixture.listening) await bounded(()=>new Promise(done=>fixture.close(done)))
      .catch(()=>{fixture.closeAllConnections();process.exitCode ||= 2;});
  }
})();
