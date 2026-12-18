const assert=require('node:assert/strict');
const {spawn,spawnSync}=require('node:child_process');
const path=require('node:path');
const {planFor,command,childEnvironment,verifyJourneyListing,verifyOperationsListing,operationsProvider}=require('./adjacent-native-plan.cjs');
const fs=require('node:fs');
const http=require('node:http');
const {CHROMIUM}=require('./adjacent-exact-target.cjs');
function proofSuite(mode){
  if(mode==='operations-frontend') return 'operations';
  if(['journeys','volcano','workspace','operations'].includes(mode)) return mode;
  return Object.hasOwn(CHROMIUM,mode)?CHROMIUM[mode].split(':')[1]:null;
}
const proof=(key,value)=>console.log(JSON.stringify({lane:'adjacent-chromium',suite:proofSuite(process.argv[2]),key,value}));
exports.proofSuite=proofSuite;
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
    assert.equal(process.argv.length,3);
    const mode=process.argv[2];
    const exact=require('./adjacent-exact-target.cjs');
    const lane=Object.hasOwn(exact.CHROMIUM,mode)?exact.CHROMIUM[mode]:null;
    const frontend=mode==='operations-frontend';
    const suite=lane?lane.split(':')[1]:frontend?'operations':mode, plan=planFor(suite);
    if(frontend) {
      const config=path.join(process.cwd(),'.github/operations-chrome159.config.mjs');
      if(fs.realpathSync(config)!==config || require('node:crypto').createHash('sha256').update(fs.readFileSync(config)).digest('hex')!=='7b0dcdbe7c2dea9b7e32ae106d0214d92924fd19c9b13aeb23db699610843001')
        throw Error('operations-reference-config-identity');
    }
    let operationsReceipt, operationsReceiptHash;
    if(suite==='operations') {
      const provider=operationsProvider(process.env.ImageVersion,require('node:os').release());
      proof('operations-provider',provider);
      operationsReceipt=path.join(process.cwd(),'specs/106-production-readiness-program/operations-visual-runner.json');
      operationsReceiptHash=require('node:crypto').createHash('sha256').update(fs.readFileSync(operationsReceipt)).digest('hex');
    }
    const target=lane?exact.targetPlan(require('./pr107-adjacent-targets.json'),lane,
      process.env.ImageVersion,require('node:os').release()):null;
    const args=(listed,out)=>target?exact.command(target,listed,path.join(out,'case-files')):command(suite,listed,out,frontend);
    const project=path.join(process.cwd(),'react-app');
    const destination=path.join(process.cwd(),'.artifacts','adjacent-native-chromium',
      process.env.GITHUB_RUN_ID+'-'+process.env.GITHUB_RUN_ATTEMPT,suite);
    const list=spawnSync(process.execPath,args(true,destination),{
      cwd:project,env:childEnvironment(process.env,null,destination),encoding:'utf8',
      timeout:45000,maxBuffer:4*1024*1024});
    if (list.error || list.status!==0) throw Error('unexpected-adjacent-inventory');
    if(target){
      if(!exact.verifyListing(target,JSON.parse(list.stdout))) throw Error('unexpected-adjacent-inventory');
    } else if(suite==='operations'){
      if(!verifyOperationsListing(JSON.parse(list.stdout))) throw Error('unexpected-adjacent-inventory');
    } else if(suite==='journeys'){
      let valid=false;
      try {valid=verifyJourneyListing(JSON.parse(list.stdout),'chromium');} catch {}
      if(!valid) throw Error('unexpected-adjacent-inventory');
    } else if(!new RegExp('^Total: '+plan.count+' tests? in 1 file\\r?$','m').test(list.stdout||'')) {
      throw Error('unexpected-adjacent-inventory');
    }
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
    fs.mkdirSync(path.dirname(destination),{recursive:true,mode:0o700});
    fs.mkdirSync(destination,{mode:0o700});
    privateLog=fs.openSync(path.join(destination,'native.private.log'),'wx',0o600);
    native=spawn(process.execPath,args(false,destination),{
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
    watchdog=setTimeout(()=>interrupt(124),plan.timeout);
    const result=await new Promise((resolve,reject)=>{
      native.once('error',reject);
      native.once('exit',(exit,signal)=>resolve({exit,signal}));
    });
    proof('native-result',result);
    if(operationsReceipt) {
      const after=require('node:crypto').createHash('sha256').update(fs.readFileSync(operationsReceipt)).digest('hex');
      proof('operations-full-matrix-receipt',{unchanged:after===operationsReceiptHash});
      if(after!==operationsReceiptHash) throw Error('operations-full-matrix-receipt-mutated');
    }
    proof('actual-test-renderer-proof',actualRenderer||'unavailable');
    if(forcedExit !== null) proof('native-forced-stop',{exitCode:forcedExit});
    process.exitCode=resultCode(result,actualRenderer,forcedExit);
  } catch(error) {
    const raw=String(error?.message||'');
    const category=/No usable sandbox/i.test(raw) ? 'chromium-no-usable-sandbox' :
      /Operation not permitted|Failed to move to new namespace/i.test(raw) ? 'chromium-namespace-denied' :
      /sandbox renderer unavailable/i.test(raw) ? 'sandbox-renderer-unavailable' :
      /operations-(runner-image-unqualified|runner-kernel-unqualified|full-matrix-receipt-mutated|reference-config-identity)/i.test(raw) ? raw :
      /unexpected-adjacent-inventory/i.test(raw) ? 'adjacent-inventory-changed' :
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
