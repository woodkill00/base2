const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const fs=require('node:fs');
const http=require('node:http');
const proof=(key,value)=>console.log(JSON.stringify({key,value}));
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
  let phase='sandbox-launch',bs,browser,monitor,native,watchdog,actualRenderer;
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
    const {chromium}=require(process.cwd()+'/react-app/node_modules/playwright-core');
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
    phase='native-media';
    if (forcedExit !== null) throw new Error('terminated before native suite');
    native=spawn('npm',['--prefix','react-app','run','test:media-release'],{
      detached:true, env:{...process.env,PW_TEST_CONNECT_WS_ENDPOINT:bs.wsEndpoint()},
      stdio:['ignore','inherit','inherit'],
    });
    let busy=false;
    monitor=setInterval(async()=>{
      if(busy||actualRenderer)return;
      busy=true;
      try {actualRenderer=await evidence(cdp,proc,before);}catch{}finally{busy=false;}
    },150);
    watchdog=setTimeout(()=>interrupt(124),245000);
    const result=await new Promise((resolve,reject)=>{
      native.once('error',reject);
      native.once('exit',(exit,signal)=>resolve({exit,signal}));
    });
    proof('native-result',result);
    proof('actual-test-renderer-proof',actualRenderer||'unavailable');
    if(forcedExit !== null) proof('native-forced-stop',{exitCode:forcedExit});
    process.exitCode=resultCode(result,actualRenderer,forcedExit);
  } catch(error) {
    const raw=String(error?.message||'');
    const category=/No usable sandbox/i.test(raw) ? 'chromium-no-usable-sandbox' :
      /Operation not permitted|Failed to move to new namespace/i.test(raw) ? 'chromium-namespace-denied' :
      /sandbox renderer unavailable/i.test(raw) ? 'sandbox-renderer-unavailable' : 'unclassified';
    proof('guarded-run-blocked',{phase,category});
    process.exitCode=forcedExit ?? 2;
  } finally {
    clearTimeout(watchdog);
    clearInterval(monitor);
    terminate('SIGKILL');
    if(browser) await bounded(()=>browser.close()).catch(()=>{process.exitCode ||= 2;});
    if(bs) await bounded(()=>bs.close()).catch(async()=>{
      process.exitCode ||= 2;
      await bounded(()=>bs.kill()).catch(()=>{});
    });
    if(fixture.listening) await bounded(()=>new Promise(done=>fixture.close(done)))
      .catch(()=>{fixture.closeAllConnections();process.exitCode ||= 2;});
  }
})();
