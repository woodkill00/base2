"""Authenticate exact archived diagnostics before using any metadata."""
import json,re,subprocess,sys
def require(ok,reason):
 if not ok: raise ValueError(reason)
repo='woodkill00/base2'
def api(path):
 return json.loads(subprocess.check_output(['gh','api',f'repos/{repo}/{path}'],timeout=20))
def owner(run):
 rows=api(f'actions/runs/{run}/approvals')
 selected=[r for r in rows if any(e.get('id')==30904031875 and e.get('name')=='base2-media-reference-review' for e in r['environments'])]
 require(len(selected)==1 and selected[0]['state']=='approved' and selected[0]['user']['id']==43331523 and selected[0]['user']['type']=='User','exact-owner-provenance')
rows=[
 ('aws',50380707499,155432923488,155432345348,17263188229,'9ae33fb03d1ac4197a5c9393640584afd280ea57','pr107-targeted-adjacent-once.yml','0e4192e6a6b6ebb27337773860e96cb633b46dc3d8ffce724dcedde2fa1688e5', '7.0.0-1018-aws'),
 ('azure',50382953497,155440925468,155440357873,17265697376,'74262e1651ae89d9cf65310bf1ca13ced363ba24','pr107-targeted-azure-adjacent-once.yml','b673873e37232d858fa0d3b76bb99c6b6b437b99eb560bdbe5b74e363599ebe3', '7.0.0-1020-azure')]
def verify():
 for provider,run,job,admission,artifact,head,path,digest,kernel in rows:
    x=api(f'actions/runs/{run}')
    require((x['head_sha'],x['path'],x['run_attempt'],x['status'],x['conclusion'],x['repository']['full_name'],
             x['event'],x['head_branch'])==
            (head,'.github/workflows/'+path,1,'completed','failure',repo,'push','base2-media-reference-approval'),
            provider+'-run-identity')
    owner(run)
    for j,name,conclusion in [(job,'adjacent','failure'),(admission,'admission','success')]:
        x=api(f'actions/jobs/{j}')
        require((x['id'],x['name'],x['run_id'],x['head_sha'],x['run_attempt'],x['status'],x['conclusion'])==
                (j,name,run,head,1,'completed',conclusion),provider+'-job-identity')
        if name=='adjacent':
            by={s['name']:s['conclusion'] for s in x['steps']}
            needed=['Confirm exact owner decision and eligible worker before setup',
                    'Retain only bounded safe evidence before cleanup',
                    'Verify test-only protected tools and scratch cleanup',
                    'Log independent same-attempt cleanup verdict']
            require(all(by.get(n)=='success' for n in needed),provider+'-missing-cleanup-or-artifact')
    a=api(f'actions/artifacts/{artifact}')
    require(a['id']==artifact and a['expired'] is False and a['digest']=='sha256:'+digest
            and a['workflow_run']['id']==run and a['workflow_run']['head_sha']==head,provider+'-archive-provenance')
    raw=subprocess.check_output(['gh','run','view','--repo',repo,'--job',str(job),'--log'],timeout=35)
    require(0<len(raw)<=2*1024*1024,provider+'-native-log-size')
    entries=[]
    for l in raw.decode().splitlines():
        bits=l.split('\t',2)
        if len(bits)!=3 or bits[0]!='adjacent' or chr(27) in bits[2]:continue
        entries.append(re.sub(r'^20\d\d-\d\d-\d\dT[0-9:.]+Z ','',bits[2]))
    for needle in (f'runnerImage=20261129.29.1 kernel={kernel}',f'targeted-cleanup run={run} attempt=1 provider={provider} outcome=success'):
        require(entries.count(needle)==1,provider+'-missing-exact-runtime-or-cleanup')
 print('Exact AWS and Azure capture identities and cleanup verified. AWS renderer marker not retained; no native pass claimed.')
if __name__=='__main__':
 if len(sys.argv)!=2 or not re.fullmatch(r'[1-9][0-9]{0,19}',sys.argv[1]): raise SystemExit(2)
 owner(sys.argv[1])
 verify()
