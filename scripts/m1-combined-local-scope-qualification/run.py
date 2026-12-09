"""REVIEW ONLY: native scoped-read projection, no product/app RLS."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import signal
import subprocess
import time
import types
from uuid import UUID

BLOBS = {
    'engine.py': '331eab28acf84ece479dc9ce78a93075f7cf62f6370b1a5f3d13d599945e8dc7',
    'canonical_fence.sql': '9f1c4d7f655e254cd8885512691be9b999cde7b55c178fc462c08bbc6a8d2dca',
    'scope_delta.sql': '158736a2427d9726dd884d6750d1b96caf28dbddbd6b5d47b44ef205526feda0',
    'query_source.py': '62c0a31ec862f3a56f7357e6b3e619194b69508e62d72e4a23c3d878fd871cd0',
    'wizard_0036_projection.sql': 'cc261141dae40e7d5c114894fe3c6af819e947d41db39e7cd10181603c966af9',
}
ROOT = '0d970ccecc97e8783e28e5e7273431723f0f1285'
LEDGER_MIG = 'django/sitecontent/migrations/0036_feature126_site_wizard.py'
LEDGER_BLOB = '2ae183911837816a75cf30ef75ed5d2a23f0dbe5'
S = 'base2_preview_fence_private'

def require(ok):
    if not ok:
        raise ValueError()

def load_exact(path):
    require(set(x.name for x in path.iterdir() if x.is_file()) == {*BLOBS,'run.py'})
    out={}
    for name, sha in BLOBS.items():
        p=path/name
        require(p.is_file() and not p.is_symlink())
        b=p.read_bytes()
        require(hashlib.sha256(b).hexdigest()==sha)
        out[name]=b
    return out

def exact_engine(b):
    n=types.ModuleType('pinned_engine_fixture')
    exec(compile(b,'pinned_engine_fixture.py','exec'),n.__dict__)
    return n

def prepare(b):
    matches=[ast.literal_eval(node.value) for node in ast.parse(b).body
             if isinstance(node,ast.Assign) and len(node.targets)==1
             and isinstance(node.targets[0],ast.Name) and node.targets[0].id=='SQL']
    require(len(matches)==1 and isinstance(matches[0],str) and matches[0].count('%s')==18)
    i=iter(range(1,19))
    return 'PREPARE scope_read AS '+re.sub(r'%s',lambda _: '$'+str(next(i)),matches[0]).strip()+';'

def uid(i):
    return str(UUID(int=i))

def quote(value):
    if type(value) is int and 0<value<1<<63:
        return str(value)
    require(type(value) is str and bool(re.fullmatch(r'[a-z0-9-]{1,64}',value)))
    return "'"+value+"'"

def pick(x):
    return tuple(uid(x+n) for n in range(10))

class Scenario:
    def __init__(self,n,prepared):
        self.n=n
        self.prepared=prepared
        self.account,self.org,self.attempt=pick(101)[:3]
        self.baccount,self.borg,self.battempt=pick(201)[:3]
        self.commit,self.tree,self.digest='a'*40,'b'*40,'c'*64
        self.profiles=('synthetic-a','synthetic-b')

    def guard(self):
        require(self.n.query(f"""SELECT (
            current_database()='base2_m1_fence_disposable'
            AND current_user='m1_fence_disposable'
            AND pg_catalog.inet_server_addr() IS NULL
            AND (SELECT NOT enabled AND NOT local_authority_enabled FROM {S}.control)
            AND NOT EXISTS (SELECT 1 FROM public.api_auth_users)
            AND NOT EXISTS (SELECT 1 FROM public.sitecontent_sitewizardattempt)
        )::int;""")==b'1')

    def setup_accounts(self):
        for k,(account,org,attempt) in enumerate(((self.account,self.org,self.attempt),
                                               (self.baccount,self.borg,self.battempt))):
            a,o,j,profile=(quote(v) for v in (account,org,attempt,self.profiles[k]))
            self.n.query(f"""BEGIN;
            INSERT INTO public.api_auth_users(id,email,password_hash,is_email_verified)
               VALUES ({a},'synthetic-{k}@example.invalid','fixture-not-authentication',true);
            INSERT INTO public.api_identity_organizations(id,tenant_id,name)
               VALUES ({o},{profile},'Synthetic');
            INSERT INTO public.api_identity_memberships(organization_id,user_id,role,status)
               VALUES ({o},{a},'owner','active');
            INSERT INTO public.sitecontent_sitewizardattempt VALUES
               ({j},'{uid(301+k)}',{a},{profile},'{self.digest}','{self.commit}','{{}}'::jsonb,
                'generated',3,statement_timestamp(),statement_timestamp(),
                statement_timestamp()+interval '20 minutes',{profile});
            COMMIT;""")

    def pins(self, k, tokens):
        a,o,attempt=((self.account,self.org,self.attempt),(self.baccount,self.borg,self.battempt))[k]
        inc, af, mf=self.n.query(f"""SELECT c.local_incarnation,af.generation,mf.generation
          FROM {S}.control c
          JOIN {S}.fence af ON af.kind=1 AND af.scope_key={S}.scope_key(c.key_bytes,1::smallint,{quote(a)},NULL)
          JOIN {S}.fence mf ON mf.kind=2 AND mf.scope_key={S}.scope_key(c.key_bytes,2::smallint,{quote(o)},{quote(a)})
          WHERE c.singleton;""").decode('ascii').split('|')
        return (a,o,inc,int(af),int(mf),*tokens[:8],attempt,self.commit,self.tree,self.profiles[k],self.digest)

    def read(self,p):
        result=self.n.query('BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY; '
          "SET LOCAL statement_timeout='600ms'; SET LOCAL lock_timeout='300ms'; "
          +self.prepared+' EXECUTE scope_read('+','.join(map(quote,p))+'); ROLLBACK;')
        require(result in (b'denied',b'scope_component_current'))
        return result

    def insert_scope(self,p,upto):
        a,o,i,ag,mg,f,fg,b,pl,pi,w,wi,li,j,_,tree,_,dg=map(quote,p)
        expire="statement_timestamp()+interval '15 minutes'"
        if upto==1:
            self.n.query(f"""INSERT INTO {S}.local_mfa_family
             SELECT {f}::uuid,{fg}::uuid,{b}::uuid,{i}::uuid,
               {S}.scope_key(c.key_bytes,1::smallint,{a},NULL),
               {S}.scope_key(c.key_bytes,2::smallint,{o},{a}),
               {ag},{mg},{expire},NULL FROM {S}.control c WHERE c.singleton;""")
        elif upto==2:
            self.n.query(f'INSERT INTO {S}.local_pilot VALUES ({pl},{pi},{f},{fg},{i},{expire},NULL);')
        elif upto==3:
            self.n.query(f"""INSERT INTO {S}.local_worker
                              VALUES ({w},{wi},{pl},{pi},{i},{j},{tree},decode({dg},'hex'),{li},{expire},NULL);""")
        else:
            raise ValueError()

    def check(self, p, positive=True):
        require(self.read(p)==(b'scope_component_current' if positive else b'denied'))

    def rejection(self, sql):
        p=self.n.query(sql,ok=False)
        require(p.returncode!=0 and re.search(rb'\bP0001\b',p.stderr)
                and b'local_preview_lifecycle_not_append_only' in p.stderr)

    def rotate_worker(self,p,anchor):
        return p[:10]+tuple(uid(anchor+j) for j in range(3))+p[13:]

    def tests(self,step):
        self.guard()
        self.n.query(self.engine.ACTIVATE)
        self.setup_accounts()
        a,b=self.pins(0,pick(401)),self.pins(1,pick(501))
        self.check(a,False)
        self.n.query(f'UPDATE {S}.control SET local_authority_enabled=true;')
        step('scope_absence_and_projection')
        for n in (1,2,3):
            self.check(a,False)
            self.insert_scope(a,n)
            self.insert_scope(b,n)
        for p in (a,b):self.check(p)
        self.n.query(f'UPDATE {S}.control SET local_authority_enabled=false;')
        self.check(a,False);self.check(b,False)
        self.n.query(f'UPDATE {S}.control SET local_authority_enabled=true;')
        for j in (5,6,7,8,9,10,11,12,13):
            self.check(a[:j]+(uid(601),)+a[j+1:],False)
        for j in (14,15,17):
            self.check(a[:j]+('d'*len(a[j]),)+a[j+1:],False)
        self.n.query("UPDATE public.sitecontent_sitewizardattempt SET revision=4 WHERE id="+quote(self.attempt))
        self.check(a,False);self.check(b)
        self.n.query("UPDATE public.sitecontent_sitewizardattempt SET revision=3 WHERE id="+quote(self.attempt))
        step('native_one_way_retirement')
        worker_a=quote(a[10]); family_a=quote(a[5]); pilot_a=quote(a[8])
        self.rejection(f"""UPDATE {S}.local_worker SET expires_at=statement_timestamp() WHERE id={worker_a}""")
        self.rejection(f"""UPDATE {S}.local_mfa_family SET browser_context='{uid(603)}',retired_at=statement_timestamp() WHERE id={family_a}""")
        self.rejection(f"""UPDATE {S}.local_pilot SET expires_at=statement_timestamp() WHERE id={pilot_a}""")
        self.check(a);self.check(b)
        step('consistency_rollback_commit')
        conn=self.n.session('m1_fence_first')
        sql=f'UPDATE {S}.local_worker SET retired_at=statement_timestamp() WHERE id={worker_a};'
        self.n.send(conn,'BEGIN; '+sql)
        self.n.state('m1_fence_first',"state='idle in transaction'")
        self.check(a);self.check(b)
        require(self.n.finish(conn,'ROLLBACK;')[0]==0)
        self.check(a);self.check(b)
        conn=self.n.session('m1_fence_first')
        self.n.send(conn,'BEGIN; '+sql)
        self.n.state('m1_fence_first',"state='idle in transaction'")
        self.check(a);self.check(b)
        require(self.n.finish(conn,'COMMIT;')[0]==0)
        self.check(a,False);self.check(b)
        self.rejection(sql)
        self.rejection(f'UPDATE {S}.local_worker SET retired_at=NULL WHERE id={worker_a}')
        step('worker_restart_old_listener')
        a2=self.rotate_worker(a,701)
        self.insert_scope(a2,3)
        self.check(a2);self.check(b);self.check(a,False)
        self.check(a2[:12]+(a[12],)+a2[13:],False)
        step('family_retire_and_cross_pilot')
        self.n.query(f'UPDATE {S}.local_mfa_family SET retired_at=statement_timestamp() WHERE id={family_a}')
        self.check(a2,False); self.check(b)
        a3=self.pins(0,pick(801))
        for j in (1,2,3):self.insert_scope(a3,j)
        self.check(a3); self.check(a2,False); self.check(b)
        self.check(a3[:8]+a2[8:10]+a3[10:],False)
        self.n.query(f"UPDATE public.api_identity_memberships SET role='admin' WHERE user_id={quote(self.account)};")
        self.check(a3,False);self.check(b)
        self.n.query(f"UPDATE public.api_identity_memberships SET role='owner' WHERE user_id={quote(self.account)};")
        self.check(self.pins(0,pick(801)),False);self.check(b)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('repo',type=Path)
    p.add_argument('--approved-disposable',action='store_true')
    cfg=p.parse_args()
    stage='source_exact'
    marked=time.monotonic()
    result={'suite':'combined_local_scope_pg17_projection','coverage':'schema_shaped_0036_no_rls_never_browser_authority',
            'status':'failed','failed_stage':None,'cleanup':False,'passed':[],'elapsed_ms':{},'startup_reason':'not_started'}
    n=None
    def step(name):
        nonlocal stage, marked
        now=time.monotonic()
        result['elapsed_ms'][stage]=int((now-marked)*1000)
        result['passed'].append(stage)
        stage, marked=name, now
    def interrupted(_sig,_frame):
        raise TimeoutError()
    signal.signal(signal.SIGTERM,interrupted)
    signal.signal(signal.SIGALRM,interrupted)
    signal.alarm(190)
    try:
        require(cfg.approved_disposable)
        blobs=load_exact(Path(__file__).resolve().parent)
        e=exact_engine(blobs['engine.py'])
        require(e.git(cfg.repo,'rev-parse',ROOT+'^{tree}').strip().decode()==e.TREE)
        expected=f'100644 blob {LEDGER_BLOB}\t{LEDGER_MIG}'.encode()
        require(e.git(cfg.repo,'ls-tree',ROOT,'--',LEDGER_MIG).rstrip(b'\n')==expected)
        for path,obj in e.MIGRATIONS.items():
            require(e.git(cfg.repo,'ls-tree',ROOT,'--',path).rstrip(b'\n')==f'100644 blob {obj}\t{path}'.encode())
        prepared=prepare(blobs['query_source.py'])
        step('image_digest')
        n=e.Native()
        n.start(step)
        result['startup_reason']='verified_socket'
        step('canonical_and_fence_ddl')
        for sha in e.MIGRATIONS.values():
            raw=e.git(cfg.repo,'cat-file','blob',sha)
            require(hashlib.sha1(f'blob {len(raw)}\0'.encode()+raw).hexdigest()==sha)
            n.query(raw)
        n.query(blobs['canonical_fence.sql'])
        step('ledger_projection_and_scope_delta')
        n.query(blobs['wizard_0036_projection.sql'])
        n.query(blobs['scope_delta.sql'])
        step('private_acl_and_default_off')
        denied=n.query(f'SELECT count(*) FROM {S}.local_mfa_family;',ok=False,role=e.DENIED)
        require(denied.returncode!=0 and re.search(rb'\b42501\b',denied.stderr))
        scenario=Scenario(n,prepared)
        scenario.engine=e
        scenario.tests(step)
        step('cleanup')
        result['status']='passed'
    except (OSError,ValueError,TypeError,IndexError,KeyError,subprocess.SubprocessError):
        result['failed_stage']=stage
        result['elapsed_ms'][stage]=int((time.monotonic()-marked)*1000)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        if n and result['startup_reason']=='not_started':
            result['startup_reason']=n.startup_reason()
        start=time.monotonic()
        try:
            if n:
                n.close()
                result['cleanup']=n.attempted
        except (OSError,ValueError,subprocess.SubprocessError):
            result['status']='failed'
            result['failed_stage']=result['failed_stage'] or 'cleanup'
        result['elapsed_ms']['cleanup']=int((time.monotonic()-start)*1000)
        print(json.dumps(result,sort_keys=True,separators=(',',':')))
    return int(result['status']!='passed' or not result['cleanup'])

if __name__=='__main__':
    raise SystemExit(main())
