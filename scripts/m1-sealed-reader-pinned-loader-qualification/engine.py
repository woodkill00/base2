#!/usr/bin/env python3
"""Review only: isolated native fence qualification; never runs as an import."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import uuid

APP = '0d970ccecc97e8783e28e5e7273431723f0f1285'
TREE = '77f02b5b1a571c56b8c3699a2ef9bdf6723fdc57'
IMAGE = 'docker.io/library/postgres@sha256:a47ffc115cc828d446c940effea9911ff81d845434449b821e260fbeab6bbf11'
NATIVE_DB = 'base2_m1_fence_disposable'
OWNER = 'm1_fence_disposable'
BOOT = 'm1_fence_bootstrap'
DENIED = 'm1_fence_noaccess'
MIGRATIONS = {
    'api/migrations/sql/001_create_auth_tables.sql':'42be417feb113fe37fe1b17874fe881fd326f061',
    'api/migrations/sql/004_add_user_lockout_fields.sql':'f6c41c7de09cbae5af183a8a63b8c12e722cccf7',
    'api/migrations/sql/005_create_identity_admin_tables.sql':'7ee111a3ba304610e82debbf46fd952398f10caa',
}
HASHES = ('9f1c4d7f655e254cd8885512691be9b999cde7b55c178fc462c08bbc6a8d2dca',
          '2bf28bb27244d32c54dc9d30e37e5c72effe1ed8d8ecb7043e5457fff1d3ee8f')
A = '00000000-0000-0000-0000-000000000101'
B = '00000000-0000-0000-0000-000000000102'
SCHEMA = 'base2_preview_fence_private'
STARTUP = """umask 077
printf '%s\n' M1_PG_NATIVE_BOOT_STARTED
[ "$(id -u):$(id -g)" = "70:70" ] && [ "$(postgres --version)" = "postgres (PostgreSQL) 17.12" ] || { printf '%s\n' M1_PG_NATIVE_BINARY_MISMATCH; exit 81; }
mkdir /tmp/socket && [ "$(stat -c '%a:%u:%g' /tmp/socket)" = "700:70:70" ] || { printf '%s\n' M1_PG_NATIVE_SOCKET_DIR_FAILED; exit 82; }
initdb -D /tmp/cluster --auth-local=trust --auth-host=reject -U m1_fence_bootstrap --no-instructions || { printf '%s\n' M1_PG_NATIVE_INITDB_FAILED; exit 83; }
printf '%s\n' M1_PG_NATIVE_INITDB_FINISHED
exec postgres -D /tmp/cluster -c listen_addresses= -c unix_socket_directories=/tmp/socket -c unix_socket_permissions=0700 -c statement_timeout=12000 -c lock_timeout=9000 -c idle_in_transaction_session_timeout=15000
"""
TRIGGERS = {'api_auth_users':'account','api_identity_memberships':'membership',
    'api_identity_authenticators':'authenticator','api_identity_recovery_codes':'recovery',
    'api_auth_oauth_accounts':'oauth'}
CONCURRENT_BOOT = f"""
DO $check$
BEGIN
  IF (SELECT enabled FROM {SCHEMA}.control)
    OR (SELECT count(*) FROM pg_catalog.pg_trigger
        WHERE tgname IN ({','.join(repr('base2_preview_fence_'+x) for x in TRIGGERS.values())})
          AND tgenabled='D') <> 5
    OR EXISTS (SELECT 1 FROM {SCHEMA}.fence)
    OR pg_catalog.has_schema_privilege('m1_fence_noaccess','{SCHEMA}','USAGE')
    OR pg_catalog.has_table_privilege('m1_fence_noaccess','{SCHEMA}.control','SELECT') THEN
      RAISE EXCEPTION 'default_disabled_or_private_acl';
  END IF;
END $check$;
INSERT INTO public.api_auth_users(id,email,password_hash) VALUES
  ('{A}','multi-a@example.invalid','fixture-a'),
  ('{B}','multi-b@example.invalid','fixture-b');
CREATE FUNCTION public.fixture_epoch(who uuid) RETURNS bigint LANGUAGE sql
 SECURITY INVOKER SET search_path=pg_catalog AS $f$
 SELECT f.generation FROM {SCHEMA}.fence f JOIN {SCHEMA}.control c
 ON c.singleton AND f.kind=1 AND f.scope_key={SCHEMA}.scope_key(c.key_bytes,1::smallint,who)
 $f$;
REVOKE ALL ON FUNCTION public.fixture_epoch(uuid) FROM PUBLIC;
"""
ACTIVATE = f"""BEGIN;
LOCK TABLE {','.join('public.'+x for x in TRIGGERS)} IN ACCESS EXCLUSIVE MODE;
UPDATE {SCHEMA}.control SET enabled=true,
 local_incarnation=pg_catalog.gen_random_uuid(),
 key_bytes=pg_catalog.uuid_send(pg_catalog.gen_random_uuid())||
 pg_catalog.uuid_send(pg_catalog.gen_random_uuid()) WHERE singleton;
""" + '\n'.join(f'ALTER TABLE public.{t} ENABLE TRIGGER base2_preview_fence_{n};'
               for t,n in TRIGGERS.items()) + '\nCOMMIT;'

def require(ok):
    if not ok:
        raise ValueError()

def call(argv, *, data=None, timeout=35, ok=True, cwd=None):
    out = subprocess.run(argv, input=data, capture_output=True, timeout=timeout, cwd=cwd)
    if ok:
        require(out.returncode == 0)
    return out

def git(repo, *args):
    return call(['git','--no-replace-objects',*args],cwd=repo).stdout

def source(cfg):
    require(git(cfg.repo,'rev-parse',APP+'^{tree}').strip().decode() == TREE)
    canonical = []
    for path, expected in MIGRATIONS.items():
        entry = git(cfg.repo,'ls-tree',APP,'--',path).rstrip(b'\n')
        require(entry == f'100644 blob {expected}\t{path}'.encode())
        raw = git(cfg.repo,'cat-file','blob',expected)
        require(hashlib.sha1(f'blob {len(raw)}\0'.encode()+raw).hexdigest()==expected)
        canonical.append(raw)
    local = [path.read_bytes() for path in (cfg.candidate,cfg.fixture)]
    require(tuple(hashlib.sha256(x).hexdigest() for x in local) == HASHES)
    return canonical, local

class Native:
    def __init__(self):
        self.name = 'base2-m1-fence-' + uuid.uuid4().hex
        self.attempted = False
        self.clients = []
        self.command = ['docker','--host=unix:///var/run/docker.sock']

    def docker(self, *args, **kw):
        return call([*self.command,*args],**kw)

    def start(self, step):
        observed = json.loads(self.docker('image','inspect',IMAGE).stdout)
        require(len(observed)==1)
        image = observed[0]
        accepted = {IMAGE, IMAGE.removeprefix('docker.io/'), IMAGE.removeprefix('docker.io/library/')}
        require(bool(accepted.intersection(image['RepoDigests'])))
        require(bool(re.fullmatch(r'sha256:[a-f0-9]{64}',image['Id'])))
        step('image_platform')
        require(image['Architecture']=='amd64' and image['Os']=='linux')
        step('image_version_config')
        image_env = image['Config']['Env']
        require([x for x in image_env if x.startswith('PG_MAJOR=')]==['PG_MAJOR=17'])
        require([x for x in image_env if x.startswith('PG_VERSION=')]==['PG_VERSION=17.12'])
        step('image_entrypoint_config')
        require(image['Config']['Entrypoint']==['docker-entrypoint.sh'])
        require(image['Config']['Cmd']==['postgres'])
        require(set(image['Config']['Volumes'])=={'/var/lib/postgresql/data'})
        step('container_create')
        require(self.docker('inspect',self.name,ok=False).returncode != 0)
        self.attempted = True
        expected = self.docker('create','--pull=never','--name',self.name,'--network=none',
                    '--read-only','--label','base2.preview.fixture='+self.name,'--cap-drop=ALL',
                    '--security-opt=no-new-privileges','--pids-limit=64','--memory=384m',
                    '--cpus=1','--ipc=private','--user=postgres',
                    '--tmpfs','/tmp:rw,nosuid,nodev,noexec,size=192m,mode=1777',
                    '--entrypoint=/bin/sh',IMAGE,'-ceu',STARTUP).stdout.strip().decode('ascii')
        require(bool(re.fullmatch(r'[a-f0-9]{64}',expected)))
        step('container_isolation')
        cfg = json.loads(self.docker('inspect',self.name).stdout)[0]
        h = cfg['HostConfig']
        require(cfg['Id']==expected and cfg['Image']==image['Id'])
        require(cfg['Config']['User']=='postgres' and cfg['Config']['Entrypoint']==['/bin/sh']
                and cfg['Config']['Cmd']==['-ceu',STARTUP])
        require(h['NetworkMode']=='none' and not h['PortBindings'] and not h['PublishAllPorts']
                and h['ReadonlyRootfs'] and not h['Binds'] and not h['Privileged']
                and h['CapDrop']==['ALL'] and not h['CapAdd']
                and 'no-new-privileges' in {x.removesuffix(':true') for x in h['SecurityOpt']}
                and h['PidsLimit']==64 and h['Memory']==384*1024*1024
                and h['NanoCpus']==1000000000 and h['IpcMode']=='private'
                and h['Tmpfs']=={'/tmp':'rw,nosuid,nodev,noexec,size=192m,mode=1777'}
                and not h['Devices'] and not h['DeviceRequests'])
        require(cfg['Config']['Labels']['base2.preview.fixture']==self.name
                and all((m['Type'],m['Destination']) in
                        (('volume','/var/lib/postgresql/data'),('tmpfs','/tmp'))
                        for m in cfg.get('Mounts',[])))
        step('container_start')
        self.docker('start',self.name)
        step('socket_readiness')
        for _ in range(40):
            if self.docker('exec',self.name,'pg_isready','-q','-h','/tmp/socket',
                           '-U',BOOT,'-d','postgres',ok=False,timeout=2).returncode==0:
                break
            status = self.docker('inspect','--format','{{.State.Status}}',self.name,ok=False,timeout=3)
            if status.returncode==0 and status.stdout.strip() in (b'exited',b'dead'):
                raise ValueError()
            time.sleep(.25)
        else:
            raise ValueError()
        step('socket_identity')
        require(self.docker('exec',self.name,'stat','-c','%a:%u:%g',
                            '/tmp/socket','/tmp/socket/.s.PGSQL.5432').stdout.splitlines()
                == [b'700:70:70',b'700:70:70'])
        require(self.query("SELECT (pg_catalog.inet_server_addr() IS NULL AND "
                           "pg_catalog.current_setting('listen_addresses')='' AND "
                           "pg_catalog.current_setting('unix_socket_directories')='/tmp/socket')::int",
                           db='postgres',role=BOOT) == b'1')
        step('server_version_auth')
        require(self.query("SELECT (pg_catalog.current_setting('server_version_num')::int=170012 "
                           "AND session_user=current_user AND current_user='m1_fence_bootstrap')::int",
                           db='postgres', role=BOOT) == b'1')
        require(self.query("SELECT (count(*) FILTER (WHERE type='local' AND auth_method='trust') > 0 "
                           "AND count(*) FILTER (WHERE type LIKE 'host%' AND auth_method='reject') > 0 "
                           "AND count(*) FILTER (WHERE type LIKE 'host%' AND auth_method<>'reject') = 0 "
                           "AND count(*) FILTER (WHERE error IS NOT NULL) = 0)::int "
                           "FROM pg_catalog.pg_hba_file_rules",db='postgres',role=BOOT)==b'1')
        step('role_bootstrap')
        for role in (OWNER,DENIED):
            self.query(f'CREATE ROLE {role} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOINHERIT',
                       db='postgres',role=BOOT)
        self.query('CREATE DATABASE '+NATIVE_DB+' OWNER '+OWNER,db='postgres',role=BOOT)
        require(self.query("SELECT (NOT r.rolsuper AND NOT r.rolcreaterole AND NOT r.rolbypassrls)::int "
                           "FROM pg_catalog.pg_roles r WHERE rolname=current_user")==b'1')

    def startup_reason(self):
        if not self.attempted:
            return 'not_started'
        try:
            out = self.docker('logs','--tail','60',self.name,ok=False,timeout=5)
            lines = set(out.stdout.splitlines()) | set(out.stderr.splitlines())
            for marker, reason in ((b'M1_PG_NATIVE_SOCKET_DIR_FAILED','socket_directory_failed'),
                                   (b'M1_PG_NATIVE_BINARY_MISMATCH','binary_version_mismatch'),
                                   (b'M1_PG_NATIVE_INITDB_FAILED','initdb_failed'),
                                   (b'M1_PG_NATIVE_INITDB_FINISHED','initdb_finished'),
                                   (b'M1_PG_NATIVE_BOOT_STARTED','bootstrap_entered')):
                if marker in lines:
                    return reason
        except (OSError,ValueError,subprocess.SubprocessError):
            pass
        return 'not_observed'

    def argv(self, db=NATIVE_DB, label='m1_fence_control', role=OWNER):
        return [*self.command,'exec','-i','-e','PGAPPNAME='+label,self.name,'psql','-X','-qAt',
                '--set=ON_ERROR_STOP=1','--set=VERBOSITY=verbose',
                '-U',role,'-h','/tmp/socket','-d',db]

    def query(self, sql, db=NATIVE_DB, ok=True, role=OWNER):
        raw = sql if isinstance(sql,bytes) else sql.encode()
        out = call(self.argv(db,role=role),data=raw+b'\n',ok=ok)
        return out.stdout.strip() if ok else out

    def session(self, label):
        p = subprocess.Popen(self.argv(label=label),stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        self.clients.append(p)
        return p

    @staticmethod
    def send(p, sql):
        p.stdin.write(sql.encode()+b'\n')
        p.stdin.flush()

    @staticmethod
    def finish(p, sql=''):
        if sql:
            Native.send(p,sql)
        p.stdin.close()
        p.wait(timeout=8)
        return p.returncode,p.stderr.read()

    def state(self,label,condition):
        require(label in ('m1_fence_rr','m1_fence_first','m1_fence_wait'))
        for _ in range(45):
            value=self.query("SELECT count(*) FROM pg_catalog.pg_stat_activity "
                     f"WHERE application_name='{label}' AND ({condition});")
            if value == b'1':
                return
            time.sleep(.1)
        raise ValueError()

    def epoch(self, target):
        return int(self.query(f"SELECT COALESCE(public.fixture_epoch('{target}'),-1);"))

    def close(self):
        for p in self.clients:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=4)
            if not p.stdin.closed:
                p.stdin.close()
            p.stderr.close()
        if self.attempted:
            current = self.docker('inspect',self.name,ok=False)
            if current.returncode==0:
                observed = json.loads(current.stdout)[0]
                require(observed['Config']['Labels']['base2.preview.fixture']==self.name)
                self.docker('rm','-fv',observed['Id'],timeout=20)
            require(self.docker('inspect',self.name,ok=False).returncode != 0)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('repo',type=Path)
    p.add_argument('candidate',type=Path)
    p.add_argument('fixture',type=Path)
    p.add_argument('--approved-disposable',action='store_true')
    cfg=p.parse_args()
    stage='source_exact'
    marked = time.monotonic()
    result={'elapsed_ms':{},'startup_reason':'not_started','suite':'canonical_fence_pg17','coverage':'exact_001_004_005_owner_direct_no_full_rls',
            'status':'failed','failed_stage':None,'cleanup':False,'passed':[]}
    n=Native()
    def step(name):
        nonlocal stage, marked
        now = time.monotonic()
        result['elapsed_ms'][stage]=int((now-marked)*1000)
        result['passed'].append(stage)
        stage, marked=name, now
    def interrupted(_signal, _frame):
        raise TimeoutError()
    signal.signal(signal.SIGTERM,interrupted)
    signal.signal(signal.SIGALRM,interrupted)
    signal.alarm(190)
    try:
        require(cfg.approved_disposable)
        canonical, (candidate, fixture)=source(cfg)
        step('image_digest')
        n.start(step)
        result['startup_reason']='verified_socket'
        step('canonical_001')
        for raw, next_stage in zip(canonical, ('canonical_004','canonical_005','fence_install'),strict=True):
            n.query(raw)
            step(next_stage)
        n.query(candidate)
        step('single_session')
        require(n.query(fixture).splitlines()[-1:]==
                [b'canonical_fence_fixture_single_session_controls_passed'])
        n.query(CONCURRENT_BOOT)
        denied=n.query(f'SELECT count(*) FROM {SCHEMA}.control;',ok=False,role=DENIED)
        require(denied.returncode != 0 and re.search(rb'\b42501\b',denied.stderr))
        step('old_snapshot_activation')
        rr=n.session('m1_fence_rr')
        n.send(rr,f'BEGIN ISOLATION LEVEL REPEATABLE READ; SELECT enabled FROM {SCHEMA}.control;')
        n.state('m1_fence_rr',"state='idle in transaction'")
        n.query(ACTIVATE)
        code, err=n.finish(rr,f"UPDATE public.api_auth_users SET password_hash='rr' WHERE id='{A}'; COMMIT;")
        require(code != 0 and re.search(rb'\b40001\b',err) and n.epoch(A) == -1)
        step('transaction_visibility')
        n.query("UPDATE public.api_auth_users SET password_hash='baseline' WHERE id IN "
                f"('{A}','{B}');")
        baseline, other=n.epoch(A),n.epoch(B)
        require(baseline>0 and other>0)
        first=n.session('m1_fence_first')
        n.send(first,f"BEGIN; UPDATE public.api_auth_users SET password_hash='uncommitted' WHERE id='{A}';")
        n.state('m1_fence_first',"state='idle in transaction'")
        require(n.epoch(A)==baseline and n.epoch(B)==other)
        require(n.finish(first,'ROLLBACK;')[0]==0 and n.epoch(A)==baseline)
        step('same_account_contention')
        first=n.session('m1_fence_first')
        wait=n.session('m1_fence_wait')
        n.send(first,f"BEGIN; UPDATE public.api_auth_users SET password_hash='first' WHERE id='{A}';")
        n.state('m1_fence_first',"state='idle in transaction'")
        n.send(wait,f"BEGIN; UPDATE public.api_auth_users SET password_hash='second' WHERE id='{A}';")
        n.state('m1_fence_wait',"wait_event_type='Lock'")
        require(n.epoch(A)==baseline)
        require(n.finish(first,'COMMIT;')[0]==0)
        n.state('m1_fence_wait',"state='idle in transaction'")
        middle=n.epoch(A)
        require(middle>baseline and n.epoch(B)==other)
        require(n.finish(wait,'COMMIT;')[0]==0)
        require(n.epoch(A)>middle and n.epoch(B)==other)
        step('cleanup')
        result['status']='passed'
    except (OSError,ValueError,IndexError,KeyError,subprocess.SubprocessError):
        result['failed_stage']=stage
        result['elapsed_ms'][stage]=int((time.monotonic()-marked)*1000)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        if result['startup_reason']=='not_started':
            result['startup_reason']=n.startup_reason()
        cleanup_start=time.monotonic()
        try:
            n.close()
            result['cleanup']=n.attempted
        except (OSError,ValueError,subprocess.SubprocessError):
            result['status']='failed'
            result['failed_stage']=result['failed_stage'] or 'cleanup'
        result['elapsed_ms']['cleanup']=int((time.monotonic()-cleanup_start)*1000)
        print(json.dumps(result,sort_keys=True,separators=(',',':')))
    return int(result['status']!='passed' or not result['cleanup'])

if __name__=='__main__':
    raise SystemExit(main())
