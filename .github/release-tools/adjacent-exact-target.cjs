'use strict';
const KERNELS=Object.freeze({'7.0.0-1018-aws':'aws','7.0.0-1020-azure':'azure'});
const CHROMIUM=Object.freeze({'target-aws-volcano':'aws:volcano:chromium',
 'target-azure-volcano':'azure:volcano:chromium','target-azure-journeys':'azure:journeys:chromium',
 'target-azure-workspace':'azure:workspace:chromium'});
const fail=()=>{throw new Error('unexpected-adjacent-inventory');};
function targetPlan(data,lane,image,kernel) {
  const provider=KERNELS[kernel];
  if(image!=='20261129.29.1'||!provider||lane.split(':')[0]!==provider||!Object.hasOwn(data,lane)) fail();
  const p=data[lane]; const [,,engine]=lane.split(':');
  if(!p.projects.every(x=>x.startsWith(engine))||!p.scopes.length) fail();
  return p;
}
function command(p,listing,output) {
  const args=['node_modules/@playwright/test/cli.js','test','--config='+p.config,p.spec,
    '--grep',p.grep,'--update-snapshots=none',...p.projects.map(x=>'--project='+x)];
  return [...args,...(listing?['--list','--reporter=json']:['--reporter=line,json','--output',output])];
}
function verifyListing(p,listing) {
  if(!Array.isArray(listing?.errors)||listing.errors.length||!Array.isArray(listing.suites)) return false;
  const base=p.spec.split('/').at(-1);
  const groups=base==='public-journeys.spec.ts'?['public journeys 390px']:[];
  const expected=new Set(p.scopes.map(s=>JSON.stringify([[base,...groups],base,s.test,s.project,'passed'])));
  if(expected.size!==p.tests) return false;
  const walk=(suites,trail=[])=>{
    for(const s of suites){
      const next=[...trail,s.title];
      for(const spec of s.specs||[]) for(const t of spec.tests||[]){
        if(!expected.delete(JSON.stringify([next,spec.file,spec.title,t.projectName,t.expectedStatus]))) fail();
      }
      walk(s.suites||[],next);
    }
  };
  try {walk(listing.suites);return expected.size===0;} catch {return false;}
}
module.exports={targetPlan,verifyListing,command,CHROMIUM};
