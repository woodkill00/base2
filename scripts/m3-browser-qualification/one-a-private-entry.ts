import { spawn } from 'node:child_process';
import { promises as fs } from 'node:fs';
import { oneARoleJourney } from './one-a-browser-journey';
import { makePrivateWitness } from './one-a-host-witness';
// Entrypoint is executed by the reviewed private Python runner, never browser.
const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const lanes = ['role_positive','role_assignment','role_change_ack','role_reload_denied','owner_unassigned'];
const read = async () => {
  let buffer = Buffer.alloc(0);
  for await (const part of process.stdin) {
    const chunk = Buffer.from(part);
    if (buffer.length+chunk.length>16384) throw Error('one_a_host_input_bound');
    buffer=Buffer.concat([buffer,chunk]);
  }
  return JSON.parse(buffer.toString('utf8'));
};
async function main() {
  const plan = await read();
  const project = plan.project;
  const dir = plan.dir;
  if (typeof project !== 'string' || !/^m3role[a-f0-9]{10}$/.test(project) ||
      typeof dir !== 'string' || !/^\/tmp\/base2-m3-role-[a-z0-9_]+$/.test(dir) ||
      await fs.realpath(dir) !== dir || ((await fs.stat(dir)).mode & 0o077) ||
      ![plan.owner,plan.colleague].every((id)=>typeof id==='string'&&UUID.test(id)) ||
      typeof plan.docker !== 'string' || !/^\/(?:[A-Za-z0-9_.-]+\/)*docker$/.test(plan.docker) ||
      !/^([a-f0-9]{64})$/.test(plan.container) || !/^sha256:[a-f0-9]{64}$/.test(plan.image))
    throw Error('one_a_host_scope');
  const neutral = Object.fromEntries(Object.entries(process.env).filter(([k,v]) =>
    ['PATH','HOME','LC_ALL','LANG','DOCKER_CONFIG'].includes(k) && typeof v === 'string'));
  const cli = ['--host','unix:///var/run/docker.sock','--config',dir+'/.docker'];
  const compose = [...cli,'compose','-f',dir+'/compose.json','--project-name',project];
  const run = async (args:string[], stdin?:string, env=neutral) => {
    const child = spawn(plan.docker,args,{env:env as Record<string,string>});
    return new Promise<string>((resolve,reject)=>{
      let data='', settled=false;
      const finish = (value?:string) => {
        if (settled) return; settled=true; clearTimeout(timer);
        if (value === undefined) reject(Error('one_a_private_docker_failed')); else resolve(value);
      };
      const timer=setTimeout(()=>{child.kill();finish();},12000);
      child.stderr.resume();
      child.stdin.on('error',()=>finish());
      child.stdout.setEncoding('utf8').on('data',(part)=>{
        data+=part;
        if (data.length>1024) {child.kill(); finish();}
      });
      child.once('error',()=>finish());
      child.once('close',code=>finish(code===0 ? data : undefined));
      child.stdin.end(stdin);
    });
  };
  const pin = async () => {
    const current=(await run([...compose,'ps','-q','api-a-on'])).trim();
    if (current !== plan.container) throw Error('one_a_api_container_drift');
    const fmt='{{.Image}}|{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}|{{.State.Running}}';
    const value=(await run([...cli,'container','inspect','--format',fmt,plan.container])).trim();
    if (value !== plan.image+'|'+project+'|api-a-on|true') throw Error('one_a_api_scope_drift');
  };
  const files={runner:dir+'/private-witness.py',quiet:dir+'/quiet.sql'};
  const privateSource=await fs.readFile(files.runner,'utf8');
  const quietSQL=await fs.readFile(files.quiet,'utf8');
  if (privateSource.length>32768 || quietSQL.length>2048 || !privateSource || !quietSQL) throw Error('one_a_source_bound');
  const witness = makePrivateWitness(
    ()=>spawn(plan.docker,[...cli,'container','exec','-i',plan.container,'python','-u','-c',privateSource],
              {env:neutral as Record<string,string>}), plan.owner,plan.colleague);
  const checkpoints:string[]=[];
  const receipt=await oneARoleJourney({
    origin:new URL(plan.origin),pin:plan.pin,wrongPin:plan.wrongPin,
    ownerEmail:'owner@example.invalid',ownerPassword:plan.ownerPassword,
    colleagueEmail:'colleague@example.invalid',colleaguePassword:plan.colleaguePassword,
  },{
    witness:{
      before:async(id,assignee)=>{await pin(); await witness.before(id,assignee);},
      after:async()=>{await pin(); await witness.after();},
      close:()=>witness.close(),
    },
    checkpoint:(name)=>{if(lanes[checkpoints.length]!==name) throw Error('one_a_stage_order');checkpoints.push(name);},
    quiet:async(id,email)=>{
      if (!UUID.test(id) || !/^lead-[a-z0-9-]{1,96}@example\.invalid$/.test(email) ||
          !/^[0-9a-f]{48}$/.test(plan.observerPassword)) throw Error('one_a_delivery_subject');
      const pg = {PGPASSWORD:plan.observerPassword, PGUSER:'m3_preview_ro', PGDATABASE:'base2_e2e_leads_compose',
        PGHOST:'127.0.0.1',PGPORT:'5432',PGOPTIONS:'-c statement_timeout=4000',PGCONNECT_TIMEOUT:'3'};
      const forwarded=Object.keys(pg).flatMap(key=>['-e',key]);
      const result = await run([...compose,'exec','-T',...forwarded,'postgres','psql','-X','-A','-t','-q','-v','ON_ERROR_STOP=1',
        '-v','submission_id='+id,'-v','contact_email='+email,'-f','-'],quietSQL,{...neutral,...pg});
      if(result!=='base2_e2e_leads_compose|m3_preview_ro|disabled:queued:0:true|0\n')
        throw Error('one_a_delivery_not_quiet');
    }
  });
  process.stdout.write(JSON.stringify({checkpoints,...receipt})+'\n');
}
main().catch(()=>{process.stdout.write('{"state":"host_failed"}\n');process.exitCode=1;});
