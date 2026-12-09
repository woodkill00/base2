import { execFile } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const envKeys = ['PGPASSWORD', 'PGUSER', 'PGDATABASE', 'PGHOST', 'PGPORT', 'PGOPTIONS', 'PGCONNECT_TIMEOUT'];
const original = `SELECT current_database() || ':' ||
    (SELECT count(*) FROM api_identity_organizations WHERE tenant_id IN (:'site', :'other_site')) || ':' ||
    (SELECT count(*) FROM sitecontent_formdeliveryoutbox
      WHERE adapter <> 'disabled' OR attempts <> 0 OR delivered_at IS NOT NULL);`;
const split = `SELECT json_build_object(
  'database',current_database(),'role',current_user,
  'site_count',(SELECT count(*) FROM api_identity_organizations WHERE tenant_id=:'site'),
  'other_site_count',(SELECT count(*) FROM api_identity_organizations WHERE tenant_id=:'other_site'),
  'unexpected_delivery_count',(SELECT count(*) FROM sitecontent_formdeliveryoutbox
    WHERE adapter <> 'disabled' OR attempts <> 0 OR delivered_at IS NOT NULL)
);`;
const fp = ['-X','-A','-t','-v','ON_ERROR_STOP=1','-v','site=lead-e2e-m3-a','-v','other_site=lead-e2e-m3-b','-f','-'];
const offlineDb = 'base2_e2e_leads_compose';

function request(file,args,statement,env) {
  return new Promise((resolve) => {
    const child = execFile(file,args,{
      shell:false,encoding:'utf8',timeout:8_000,maxBuffer:4096,env,
    },(error,stdout) => resolve(error ? { transport:'exec_failed' } : { output:stdout.trim() }));
    child.stdin?.once('error', () => resolve({transport:'stdin_failed'}));
    child.stdin?.end(statement);
  });
}

export function classifyMarker(response, {role, baseline}) {
  if (response.transport) return response.transport;
  if (!response.output) return 'empty_stdout';
  if (baseline) return response.output === offlineDb + ':2:0' ? 'passed' : 'composite_mismatch';
  let marker;
  try { marker=JSON.parse(response.output); } catch { return 'invalid_stdout_shape'; }
  if (!marker || Object.keys(marker).length !== 5) return 'invalid_stdout_shape';
  if (marker.database!==offlineDb) return 'database_identity_mismatch';
  if (marker.role!==role) return 'verifier_role_mismatch';
  if (marker.site_count!==1) return 'primary_tenant_unverified';
  if (marker.other_site_count!==1) return 'secondary_tenant_unverified';
  if (marker.unexpected_delivery_count!==0) return 'outbox_not_quiet';
  return 'passed';
}

// Paths/args come only from generated owned local driver data, never UI/URL inputs.
const main = async () => {
  const [descriptor,...rest]=process.argv.slice(2);
  if (!descriptor || rest.length) return 2;
  const cfg=JSON.parse(readFileSync(descriptor,'utf8'));
  const env={
    PATH:process.env.PATH, PGHOST:'127.0.0.1', PGPORT:'5432', PGDATABASE:offlineDb,
    PGUSER:'m3_preview_ro', PGPASSWORD:cfg.readerPassword, PGCONNECT_TIMEOUT:'4',
    PGOPTIONS:'-c default_transaction_read_only=on -c statement_timeout=3000',
  };
  const direct=[...cfg.composeArgs,'exec','-T',...envKeys.flatMap(k=>['-e',k]),'postgres','psql',...fp];
  const paths=[['direct',cfg.docker,direct],['wrapper',cfg.wrapper,fp]];
  const bare=[...cfg.dockerPrefix,'container','exec','-i',...envKeys.flatMap(k=>['-e',k]),
    cfg.inspectedPgContainer,'psql'];
  const checks={};
  for (const [lane,file,args] of paths) {
    for (const [type,sql] of [['original',original],['split',split]]) {
      checks[lane+'_'+type]=classifyMarker(await request(file,args,sql,env),
        {role:'m3_preview_ro',baseline:type==='original'});
    }
  }
  checks.container_original_stdin = classifyMarker(await request(cfg.docker,[...bare,...fp],original,env),
      {role:'m3_preview_ro',baseline:true});
  const basics=['-X','-A','-t','-v','ON_ERROR_STOP=1'];
  for (const [kind, tail, input] of [
    ['stdin',['-f','-'],'SELECT 1;'], ['flag',['-c','SELECT 1'],'']
  ]) {
    const proof = await request(cfg.docker,[...bare,...basics,...tail],input,env);
    checks['container_select1_'+kind] = proof.transport || (!proof.output ? 'empty_stdout' :
      proof.output==='1' ? 'passed' : 'select1_output_mismatch');
  }
  // Credentials, raw result/CLI text, actual DB or tenant identifiers never enter receipt.
  console.log(JSON.stringify(checks));
  return Object.values(checks).every(result=>result==='passed') ? 0 : 1;
};

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().then((code) => { process.exitCode=code; },() => {process.exitCode=2;});
}
