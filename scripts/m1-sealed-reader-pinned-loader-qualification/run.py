"""Source-only disposable PG17 role projection, no app/browser/issuance."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import time
import types
from uuid import UUID
from typing import NamedTuple

APP='0d970ccecc97e8783e28e5e7273431723f0f1285'
SOURCE={
 'django/sitecontent/migrations/0032_api_runtime_least_privilege.py':'551fe5e9496d160560689d3b8df029c487df3fea',
 'django/sitecontent/migrations/0036_feature126_site_wizard.py':'2ae183911837816a75cf30ef75ed5d2a23f0dbe5',
}
PINS={
 'engine.py':'331eab28acf84ece479dc9ce78a93075f7cf62f6370b1a5f3d13d599945e8dc7',
 'projection.sql':'65829a798f3615425767ce8fce91503a9fb9a7891c519cf6d841b2f27e800dc5',
 'mutator_scope.sql':'c524c61c74169d218f9a1bbfafe95d12dcc125451aa6a6b6c32a8a0311d8c85c',
}

class FixtureBytes(NamedTuple):
    engine: bytes
    projection: bytes
    mutator_scope: bytes

SCHEMA='m1_read_projection'
READER='m1_read_projection_reader'
DEF='m1_read_projection_owner'
API='m1_read_projection_api'
WORKSPACE='m1_read_projection_workspace'

def require(x):
    if not x:
        raise ValueError()

def exact(directory):
    # Closed required set is independent of manifest iteration: no missing
    # callback inputs can be silently omitted. Bind immutable typed bytes now.
    expected=('engine.py','projection.sql','mutator_scope.sql')
    if set(PINS)!=set(expected) or len(PINS)!=len(expected):
        raise FixedFailure('loader_manifest_mismatch')
    out=[]
    for name in expected:
        target=directory/name
        try:
            if not target.is_file() or target.is_symlink():
                raise FixedFailure('loader_bad_path')
            data=target.read_bytes()
        except OSError:
            raise FixedFailure('loader_io_unavailable') from None
        if hashlib.sha256(data).hexdigest()!=PINS[name]:
            raise FixedFailure('loader_digest_mismatch')
        out.append(data)
    return FixtureBytes(*out)

def source(e,repo):
    require(e.git(repo,'rev-parse',APP+'^{tree}').strip().decode()==e.TREE)
    for path,h in SOURCE.items():
        require(e.git(repo,'ls-tree',APP,'--',path).rstrip(b'\n')==f'100644 blob {h}\t{path}'.encode())
        b=e.git(repo,'cat-file','blob',h)
        require(hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest()==h)
        if '0032_' in path:
            require(b"USING (current_user={api_literal} AND ({scope}))" in b
                and b'api_identity_memberships' in b and b'api_identity_organizations' in b)
        else:
            require(b"site_wizard_read ON {TABLE} FOR SELECT TO {role} USING ({SCOPE})" in b
                and b'app.site_wizard_actor' in b and b'app.tenant_id' in b)

def observe(handle):
    h=str(UUID(handle))
    return f"SELECT {SCHEMA}.observe('{h}'::uuid)::text;"

def uid(i):
    return str(UUID(int=i))

def write_op(verb, value):
    require(verb=='status' and value in ('active','suspended'))
    return (f"UPDATE public.api_identity_memberships SET status='{value}' "
      f"WHERE organization_id='{uid(0xa1)}'::uuid AND user_id='{uid(0xa2)}'::uuid;")


SAFE_SQLSTATE={
    b'42501':'permission_denied',
    b'25006':'read_only',
    b'40001':'transaction_conflict',
    b'40P01':'transaction_conflict',
    b'55P03':'lock_unavailable',
    b'57014':'statement_timeout',
}
class FixedFailure(Exception):
    def __init__(self, reason):
        self.reason=reason

def classify_sqlstate(data, fallback='no_marker'):
    if type(data) is not bytes or len(data)>2048:
        return fallback
    # Locale is pinned in the isolated psql process. Never return the text or
    # a non-allowlisted raw SQLSTATE.
    codes=re.findall(rb'(?m)^(?:psql:[^\r\n]{1,96}:[0-9]{1,6}: )?(?:ERROR|FATAL|PANIC):[ \t]+([0-9A-Z]{5}):',data)
    if len(codes)!=1:
        return fallback
    return SAFE_SQLSTATE.get(codes[0],'other_database_error')

class Live:
    def __init__(self,n,role,label):
        self.n=n
        self.p=subprocess.Popen(n.argv(label=label,role=role)[:4]+['-e','LC_ALL=C']+n.argv(label=label,role=role)[4:], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        n.clients.append(self.p)
    def send(self,s):
        try:
            self.n.send(self.p,s)
        except (OSError,ValueError):
            raise FixedFailure(self.fault()) from None
    def fault(self):
        try:
            if select.select([self.p.stderr],[],[],.20)[0]:
                return classify_sqlstate(os.read(self.p.stderr.fileno(),2048))
        except (OSError,ValueError):
            pass
        return 'no_marker'
    def line(self,timeout=3):
        end=time.monotonic()+timeout
        out=bytearray()
        while len(out)<128:
            left=end-time.monotonic()
            if left<=0 or not select.select([self.p.stdout],[],[],left)[0]:
                raise FixedFailure(self.fault())
            c=os.read(self.p.stdout.fileno(),1)
            if not c:
                raise FixedFailure(self.fault())
            if c==b'\n':
                return bytes(out)
            out+=c
        raise FixedFailure('bad_marker')
    def select(self,s):
        self.send(s)
        return self.line()
    def finish(self,choice='ROLLBACK;'):
        require(choice in ('','ROLLBACK;','COMMIT;'))
        rc,error=self.n.finish(self.p,choice)
        self.p.stdout.close()
        if rc:
            raise FixedFailure(classify_sqlstate(error[:2048]))

class Scenario:
    def __init__(self,n,e,correction):
        self.n,self.e,self.correction=n,e,correction
        self.h=0xf0
        self.epoch=0xe1
        self.open_readers=0
        self.xid_budget=24
    def read_conn(self,label='m1_read_probe'):
        require(self.open_readers<2 and self.xid_budget>0)
        self.xid_budget-=1
        self.open_readers+=1
        r=Live(self.n,READER,label)
        identity=r.select("BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY; "
          "SET LOCAL statement_timeout='1800ms'; SET LOCAL lock_timeout='1600ms'; "
          "SET LOCAL idle_in_transaction_session_timeout='2800ms'; "
          "SELECT pg_backend_pid(),pg_current_xact_id(),current_setting('transaction_read_only'),"
          "current_setting('transaction_isolation');")
        m=re.fullmatch(rb'([1-9]\d{0,8})\|([1-9]\d{0,19})\|on\|read committed', identity)
        require(m is not None)
        return r,int(m[1]),int(m[2])
    def close_reader(self,r):
        r.finish();self.open_readers-=1
    def seal(self,pid,xid,scope=0xa,*,expired=False,previous_epoch=False):
        require(0<pid<2**31 and 0<xid<2**64 and scope in (0xa,0xb,0xc))
        self.h+=1
        token=uid(self.h);base=scope*16
        tag={0xa:'scope-a',0xb:'scope-b',0xc:'unrelated'}[scope]
        profile={0xa:'synthetic-a',0xb:'synthetic-b',0xc:'unrelated-c'}[scope]
        sha={0xa:'a',0xb:'b',0xc:'c'}[scope]*40
        born="statement_timestamp()-interval '4 seconds'" if expired else "statement_timestamp()"
        end="statement_timestamp()-interval '2 seconds'" if expired else "statement_timestamp()+interval '2 seconds'"
        epoch=self.epoch-1 if previous_epoch else self.epoch
        self.n.query(f"""INSERT INTO {SCHEMA}.slot
          SELECT '{uid(epoch)}'::uuid,'{READER}'::regrole::oid,
            (SELECT oid FROM pg_database WHERE datname=current_database()),
            {pid},{xid}::text::xid8,sha256(uuid_send('{token}'::uuid)),
            '{uid(base+1)}'::uuid,'{tag}','{uid(base+2)}'::uuid,
            '{uid(base+3)}'::uuid,'{uid(base+4)}'::uuid,'{sha}','{profile}',{born},{end};
        """)
        return token
    def compare(self,r,handle,want):
        require(r.select(observe(handle))==want)
    def run_once(self,want,scope=0xa,*,expired=False,previous_epoch=False):
        r,pid,xid=self.read_conn()
        h=self.seal(pid,xid,scope,expired=expired,previous_epoch=previous_epoch)
        self.compare(r,h,want)
        self.close_reader(r)
        return h,xid
    def acl(self,role,sql):
        out=self.n.query(sql,role=role,ok=False)
        require(out.returncode!=0 and re.search(rb'\b42501\b',out.stderr))
    def wait_snapshot(self):
        for _ in range(20):
            if self.n.query("""SELECT count(*) FROM pg_stat_activity
              WHERE application_name='m1_read_barrier' AND wait_event_type='Lock'
                AND wait_event='advisory';""",role=self.e.BOOT)==b'1':
                return
            time.sleep(.025)
        raise ValueError()
    def writer(self):
        return Live(self.n,self.e.OWNER,'m1_read_mutator')

    def begin_writer(self,w):
        marker=w.select("BEGIN; SELECT 'writer_ready' WHERE current_user='m1_fence_disposable';")
        if marker!=b'writer_ready':
            raise FixedFailure('bad_marker')

    def mutate_one(self,w):
        # PostgreSQL psql ROW_COUNT is last statement's command tag, not a new
        # SELECT or RETURNING and adds no access to any row/column.
        value=w.select(write_op('status','suspended')+"\n\\echo :ROW_COUNT")
        if value!=b'1':
            raise FixedFailure('row_count_mismatch' if value in (b'0',) else 'bad_marker')

    def conclude_writer(self,w,command):
        require(command in ('ROLLBACK;','COMMIT;'))
        # ON_ERROR_STOP exits on errors; no assembled success from silence.
        if w.select(command+" SELECT 'transaction_finished';")!=b'transaction_finished':
            raise FixedFailure('bad_marker')
        w.finish('')

    def show_legacy_writer_denied(self):
        writer=self.writer()
        self.begin_writer(writer)
        try:
            self.mutate_one(writer)
        except FixedFailure as exc:
            if exc.reason!='permission_denied':
                raise
            # ON_ERROR_STOP must actually abort the exactly scoped old writer
            # before the synthetic-only schema patch is considered.
            if not writer.p.stdin.closed:
                writer.p.stdin.close()
            require(writer.p.wait(timeout=4)==3)
            writer.p.stdout.close()
            return
        raise FixedFailure('unexpected_legacy_write')

    def verify_projected_mutator_a_only(self):
        require(self.n.query(f"""SELECT (
          row_security_active('public.api_identity_organizations'::regclass)
          AND count(id)=1
          AND count(id) FILTER (WHERE id='{uid(0xa1)}'::uuid AND tenant_id='scope-a')=1
          AND count(id) FILTER (WHERE id IN ('{uid(0xb1)}'::uuid,'{uid(0xc1)}'::uuid))=0)::int
          FROM public.api_identity_organizations;""")==b'1')
        w=self.writer()
        self.begin_writer(w)
        b=write_op('status','suspended').replace(uid(0xa1),uid(0xb1)).replace(uid(0xa2),uid(0xb2))
        if w.select(b+"\n\\echo :ROW_COUNT")!=b'0':
            raise FixedFailure('unexpected_other_scope_write')
        self.conclude_writer(w,'ROLLBACK;')

    def unchanged_observer_acl(self):
        for t in ('public.api_identity_organizations','public.api_identity_memberships',
                  'public.sitecontent_sitewizardattempt',f'{SCHEMA}.slot'):
            self.acl(READER,'SELECT count(*) FROM '+t)
        self.acl(READER,f'SELECT count(*) FROM {SCHEMA}.current_slot()')

    def exercise(self,step):
        # Synthetic writer role inventory, no rows or roles returned. Demonstrates
        # the known exact ACL shape before first UPDATE (read org lacks ACL).
        require(self.n.query("""SELECT (
          has_column_privilege(current_user,'public.api_identity_memberships','organization_id','SELECT')
          AND has_column_privilege(current_user,'public.api_identity_memberships','user_id','SELECT')
          AND has_column_privilege(current_user,'public.api_identity_memberships','status','UPDATE')
          AND NOT has_any_column_privilege(current_user,'public.api_identity_organizations','SELECT')
          AND row_security_active('public.api_identity_memberships'::regclass)
        )::int;""")==b'1')
        self.n.query(f'UPDATE {SCHEMA}.control SET enabled=true;')
        step('baseline_a')
        self.run_once(b'matched')
        step('baseline_b')
        self.run_once(b'matched',0xb)
        step('legacy_scope_42501_reproduced')
        self.show_legacy_writer_denied()
        step('synthetic_projection_acl_delta')
        self.n.query(self.correction,role=self.e.BOOT)
        step('mutator_a_only_no_cross_scope')
        self.verify_projected_mutator_a_only()
        step('sealed_observer_acl_unchanged')
        self.unchanged_observer_acl()
        step('rollback_writer_ready')
        w=self.writer()
        self.begin_writer(w)
        step('rollback_writer_one_affected')
        self.mutate_one(w)
        step('uncommitted_before_rollback_a')
        self.run_once(b'matched')
        step('uncommitted_before_rollback_b')
        self.run_once(b'matched',0xb)
        step('rollback_confirmed')
        self.conclude_writer(w,'ROLLBACK;')
        step('after_rollback_a')
        self.run_once(b'matched')
        step('after_rollback_b')
        self.run_once(b'matched',0xb)
        step('commit_writer_ready')
        w=self.writer()
        self.begin_writer(w)
        step('commit_writer_one_affected')
        self.mutate_one(w)
        step('uncommitted_before_commit_a')
        self.run_once(b'matched')
        step('uncommitted_before_commit_b')
        self.run_once(b'matched',0xb)
        step('commit_confirmed')
        self.conclude_writer(w,'COMMIT;')
        step('after_commit_a')
        self.run_once(b'denied')
        step('after_commit_b')
        self.run_once(b'matched',0xb)
        step('snapshot_restore_one_affected')
        restore=self.writer()
        self.begin_writer(restore)
        if restore.select(write_op('status','active')+"\n\\echo :ROW_COUNT")!=b'1':
            raise FixedFailure('row_count_mismatch')
        self.conclude_writer(restore,'COMMIT;')
        step('snapshot_barrier_ready')
        blocker=self.writer()
        self.begin_writer(blocker)
        if blocker.select("SELECT pg_catalog.pg_advisory_xact_lock(53980);")!=b'':
            raise FixedFailure('bad_marker')
        a,ap,ax=self.read_conn('m1_read_barrier')
        h=self.seal(ap,ax)
        a.send(f"""WITH first AS MATERIALIZED (
          SELECT '{h}'::uuid AS permit,{SCHEMA}.observe('{h}'::uuid)::text AS prior
        ), barrier AS MATERIALIZED (
          SELECT first.*,pg_catalog.pg_advisory_xact_lock(53980) AS pause FROM first WHERE prior='matched'
        ) SELECT prior,{SCHEMA}.observe(barrier.permit)::text FROM barrier;""")
        self.wait_snapshot()
        step('snapshot_writer_one_affected')
        self.mutate_one(blocker)
        step('snapshot_commit_confirmed')
        self.conclude_writer(blocker,'COMMIT;')
        step('snapshot_same_statement_marker')
        if a.line()!=b'matched|matched':
            raise FixedFailure('bad_marker')
        self.close_reader(a)
        step('fresh_after_snapshot_a')
        self.run_once(b'denied')
        step('fresh_after_snapshot_b')
        self.run_once(b'matched',0xb)
        step('cleanup')

def main():
    p=argparse.ArgumentParser()
    p.add_argument('repo',type=Path)
    modes=p.add_mutually_exclusive_group()
    modes.add_argument('--approved-disposable',action='store_true')
    modes.add_argument('--preflight-only',action='store_true')
    args=p.parse_args()
    n=None
    if args.preflight_only:
        try:
            fixture=exact(Path(__file__).resolve().parent)
            # Pin and compile the engine, not execute/import it.
            compile(fixture.engine,'pinned_engine.py','exec')
            print('{"stage":"fixture_inputs","preflight":"passed"}')
            return 0
        except (FixedFailure,OSError,ValueError,SyntaxError) as exc:
            reason=(exc.reason if isinstance(exc,FixedFailure) else
                    'loader_invalid_engine' if isinstance(exc,SyntaxError) else 'loader_io_unavailable')
            print(json.dumps({'stage':'fixture_inputs','preflight':'failed','fault':reason},sort_keys=True))
            return 1
    stage='source_exact'
    marked=time.monotonic()
    result={'status':'failed','suite':'sealed_reader_mutator_scoped_fixture',
      'coverage':'fixture_only_a_org_mutator_dependency_native_snapshot','failed_stage':None,
      'fault':None,'cleanup':False,'passed':[],'elapsed_ms':{},'startup_reason':'not_started'}
    def step(next_stage):
        nonlocal stage,marked
        now=time.monotonic()
        result['elapsed_ms'][stage]=int((now-marked)*1000)
        result['passed'].append(stage)
        stage,marked=next_stage,now
    def timeout(_sig,_frame):
        raise TimeoutError()
    signal.signal(signal.SIGTERM,timeout)
    signal.signal(signal.SIGALRM,timeout)
    signal.alarm(100)
    try:
        require(args.approved_disposable)
        step('fixture_inputs')
        fixture=exact(Path(__file__).resolve().parent)
        e=types.ModuleType('pinned_reader_test_engine')
        exec(compile(fixture.engine,'engine.py','exec'),e.__dict__)
        source(e,args.repo)
        step('image_digest')
        n=e.Native()
        n.start(step)
        result['startup_reason']='verified_socket'
        step('synthetic_force_rls_projection')
        n.query(fixture.projection,role=e.BOOT)
        step('mutator_catalog_shape')
        Scenario(n,e,fixture.mutator_scope).exercise(step)
        result['status']='passed'
    except (FixedFailure,OSError,ValueError,TypeError,IndexError,KeyError,subprocess.SubprocessError) as exc:
        result['fault']=exc.reason if isinstance(exc,FixedFailure) else 'unverified'
        result['failed_stage']=stage
        result['elapsed_ms'][stage]=int((time.monotonic()-marked)*1000)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        if n and result['startup_reason']=='not_started':
            result['startup_reason']=n.startup_reason()
        start=time.monotonic()
        if n:
            try:
                n.close()
                for client in n.clients:
                    if client.stdout is not None and not client.stdout.closed:
                        client.stdout.close()
                result['cleanup']=n.attempted
            except (OSError,ValueError,subprocess.SubprocessError):
                result['status']='failed'
                result['failed_stage']=result['failed_stage'] or 'cleanup'
                result['fault']=result['fault'] or 'unverified'
        result['elapsed_ms']['cleanup']=int((time.monotonic()-start)*1000)
        print(json.dumps(result,sort_keys=True,separators=(',',':')))
    return int(result['status']!='passed' or not result['cleanup'])

if __name__=='__main__':
    raise SystemExit(main())
