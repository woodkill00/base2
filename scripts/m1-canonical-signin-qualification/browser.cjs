'use strict';
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const readline = require('node:readline');
const { chromium } = require('@playwright/test');
const reader = readline.createInterface({input:process.stdin,crlfDelay:Infinity});
const rows = reader[Symbol.asyncIterator]();
const header = 'x-base2-local-context';
const limit = {timeout:5500};
let status = 'browser_setup';
let browser;

async function main() {
 const {origin,key,accounts} = JSON.parse((await rows.next()).value);
 const u = new URL(origin);
 assert(u.protocol === 'https:' && u.hostname === '127.0.0.1' && u.port &&
        !u.username && !u.password && u.pathname === '/' && !u.search && !u.hash);
 assert.equal(u.origin, origin);
 assert.match(key,/^[a-f0-9]{64}$/);
 const bytes = Buffer.from(key,'hex');
 const registered = new WeakSet();
 const firstBoundPages = new WeakSet();
 let firstBoundPostPrepared=false;
 browser = await chromium.launch({args:['--disable-background-networking']});
 assert.equal(browser.version(),'145.0.7632.6');
 const ctx = await browser.newContext({ignoreHTTPSErrors:false,bypassCSP:false,serviceWorkers:'block'});
 await ctx.route('**/*',async route=>{
   try {
     const req=route.request(), url=new URL(req.url()), frame=req.frame(), page=frame.page();
     if(url.origin!==origin || url.hash || url.search || url.username || url.password ||
        !registered.has(page) || page.context()!==ctx || frame!==page.mainFrame() ||
        req.redirectedFrom() || !req.isNavigationRequest() || req.resourceType()!=='document')
       return route.abort('blockedbyclient');
     const method=req.method(), from=frame.url(), path=url.pathname;
     if(!((method==='GET' && path==='/' && (from==='about:blank' || from===origin+'/')) ||
          (method==='POST' && path==='/signin' && from===origin+'/')))
       return route.abort('blockedbyclient');
     const body=req.postDataBuffer() || Buffer.alloc(0);
     if(body.length>256 || (method==='GET' && body.length)) return route.abort('blockedbyclient');
     const headers=await req.allHeaders();
     if(headers.authorization || headers.cookie || headers.forwarded ||
        Object.keys(headers).some(k=>k.startsWith('x-forwarded-'))) return route.abort('blockedbyclient');
     delete headers[header];
     const stamp=String(Date.now()), nonce=crypto.randomBytes(16).toString('hex');
     const hash=crypto.createHash('sha256').update(body).digest('hex');
     const signature=crypto.createHmac('sha256',bytes).update(
         ['portal',method,path,stamp,nonce,hash].join('\n')).digest('hex');
     headers[header]=[stamp,nonce,signature].join(':');
     if(method==='POST' && firstBoundPages.has(page) && !firstBoundPostPrepared){
       firstBoundPostPrepared=true;
       process.stdout.write('first_bound_post_prepared\n');
     }
     return route.continue({headers});
   } catch { return route.abort('blockedbyclient'); }
 });
 status='unbound_denied';
 const unbound = await browser.newContext({ignoreHTTPSErrors:false,bypassCSP:false,serviceWorkers:'block'});
 // Unbound test may reach only this one nominated origin and the empty GET.
 await unbound.route('**/*',async r=>{
   const q=r.request();
   return q.url()===origin+'/' && !q.redirectedFrom() && q.method()==='GET' ?
       r.continue() : r.abort('blockedbyclient');
 });
 try { assert.equal((await (await unbound.newPage()).goto(origin+'/',limit)).status(),404); }
 finally { await unbound.close(); }
 async function login(scene, factor, expected) {
   const page=await ctx.newPage();
   registered.add(page);
   const firstBound=scene==='owner_a' && factor===null && expected===404;
   if(firstBound)firstBoundPages.add(page);
   try {
     const open=await page.goto(origin+'/',limit);
     assert.equal(open.status(),200);
     if(firstBound)process.stdout.write('first_bound_portal_loaded\n');
     const account=page.locator('select#fixture-account[name="scene"]');
     assert.equal(await account.count(),1);
     assert.equal(await page.getByLabel('Account',{exact:true}).count(),1);
     await account.selectOption(scene,limit);
     await page.getByLabel('Password',{exact:true}).fill(accounts[scene].password,limit);
     if(factor){
       const value=factor==='valid' ? accounts[scene].valid[String(Math.floor(Date.now()/30000))] :
          accounts[scene].wrong;
       assert.match(value,/^[0-9]{6}$/);
       await page.getByLabel('Verification code',{exact:true}).fill(value,limit);
     }
     if(firstBound)process.stdout.write('first_bound_form_located\n');
     const result=page.waitForResponse(r=>r.url()===origin+'/signin' && r.request().method()==='POST',limit);
     await page.getByRole('button',{name:'Sign in',exact:true}).click(limit);
     const response=await result, h=response.headers();
     if(firstBound)process.stdout.write('first_bound_post_returned\n');
     assert.equal(response.status(),expected);
     assert.equal(h.location,undefined);
     assert.equal(h['set-cookie'],undefined);
     assert.equal(h['cache-control'],'no-store');
     if(expected!==204) assert.equal((await response.body()).length,0);
     if(firstBound)process.stdout.write('first_bound_deny_confirmed\n');
   } finally { await page.close(); }
 }
 const cases=[
   ['missing_factor_denied','owner_a',null,404],
   ['wrong_factor_denied','owner_a','wrong',404],
   ['admin_denied','admin_a','valid',404],
   ['owner_a_admitted','owner_a','valid',204],
   ['owner_b_admitted','owner_b','valid',204],
 ];
 process.stdout.write(status+'\n');
 for (const [stage,scene,factor,expected] of cases) {
   status=stage;
   await login(scene,factor,expected);
   process.stdout.write(stage+'\n');
 }
 status='standalone_signin_passed';
}
(async ()=>{
 let ok=false;
 try { await main(); ok=true; }
 catch { process.stdout.write('failed_'+status+'\n');process.exitCode=1; }
 finally { if(browser)await browser.close();reader.close(); }
 if(ok)process.stdout.write(status+'\n');
})();
