"""Read-only PR shadow: produce and verify exact same-run API image bytes."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile

from .release_process_evidence import identity, observation, run_stage

REGISTRY = 'mirror.gcr.io/library'
BASE_TAG = '3.12-slim-bookworm'
BASE = 'sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64'
IMAGE = 'base2-api-reuse-shadow:exact'
PLATFORM = 'linux/amd64'
SERVICES = ('api', 'api-migrate', 'test-support', 'celery-worker', 'celery-data-rights-worker')
MAX_ARCHIVE = 1536 * 1024 * 1024
MAX_CONFIG = 1024 * 1024
RUNTIME_IMPORTS = ('fastapi', 'celery', 'psycopg2')
CLAIMS = {
    'digest': f"""import importlib, os
for module in {RUNTIME_IMPORTS!r}:
    try:
        importlib.import_module(module)
    except ImportError:
        raise SystemExit('api-reuse-import-' + module) from None
if os.getuid() == 0:
    raise SystemExit('api-reuse-unexpected-root')
""",
    'entrypoint': """from pathlib import Path
import os
p = Path('/app/api/entrypoint.sh')
if not p.is_file() or not os.access(p, os.X_OK):
    raise SystemExit('api-reuse-entrypoint-unavailable')
""",
}
CONTROLLED = {'compose-api-build-input-changed','worktree-not-clean','unsafe-archive-member',
              'archive-size','archive-manifest','image-config-mismatch','image-platform-mismatch',
              'image-provenance-mismatch','bundle-digest-mismatch','bundle-missing','stage-failed'}

def shell(*args):
    return subprocess.check_output(args, text=True, timeout=30, stderr=subprocess.DEVNULL).strip()

def digest_file(path):
    with path.open('rb') as stream:
        return 'sha256:' + hashlib.file_digest(stream, 'sha256').hexdigest()

def git(*args):
    return shell('git', *args)

def resolved_inputs(config, api_root):
    args = {'DOCKER_LIBRARY_REGISTRY': REGISTRY, 'PYTHON_VERSION': BASE_TAG}
    for name in SERVICES:
        build = config['services'][name]['build']
        if (set(build) != {'context','dockerfile','args'} or Path(build['context']) != api_root
                or build['dockerfile'] != 'Dockerfile' or build['args'] != args):
            raise ValueError('compose-api-build-input-changed')
    return {'dockerfile':'Dockerfile', 'args':{**args,'PYTHON_VERSION':BASE_TAG+'@'+BASE},
            'services':list(SERVICES), 'platform':PLATFORM, 'base':BASE}

def expected():
    bind = identity(git('rev-parse','HEAD'),git('rev-parse','HEAD^{tree}'),
                    int(os.environ['GITHUB_RUN_ID']),int(os.environ['GITHUB_RUN_ATTEMPT']))
    root = Path(git('rev-parse','--show-toplevel'))
    if git('status','--porcelain','--untracked-files=all','--','api','e2e/docker-compose.e2e.yml'):
        raise ValueError('worktree-not-clean')
    config = json.loads(shell('docker','compose','-f','e2e/docker-compose.e2e.yml','config','--format','json'))
    build=resolved_inputs(config,root/'api')
    return {'binding':bind,'build':build,'contextTree':git('rev-parse','HEAD:api'),
            'composeBlob':git('rev-parse','HEAD:e2e/docker-compose.e2e.yml'),'trust':'untrusted-pr-same-run'}

def image_config(path):
    if not path.is_file(): raise ValueError('bundle-missing')
    if not 0 < path.stat().st_size <= MAX_ARCHIVE: raise ValueError('archive-size')
    with tarfile.open(path,'r:') as tar:
        members = {}
        for m in tar:
            k=PurePosixPath(m.name)
            if (m.name in members or len(members)>=4096 or k.is_absolute() or '..' in k.parts
                    or k.as_posix()!=m.name or not (m.isfile() or m.isdir())):
                raise ValueError('unsafe-archive-member')
            members[m.name]=m
        def load(name):
            m=members.get(name)
            if not m or not m.isfile() or not 0<m.size<=MAX_CONFIG: raise ValueError('archive-manifest')
            return tar.extractfile(m).read()
        entries=json.loads(load('manifest.json'))
        if (len(entries)!=1 or entries[0].get('RepoTags')!=[IMAGE]
                or not isinstance(entries[0].get('Layers'),list)
                or not entries[0]['Layers']
                or any(k not in members or not members[k].isfile() for k in entries[0]['Layers'])):
            raise ValueError('archive-manifest')
        raw=load(entries[0]['Config']); data=json.loads(raw)
        if (data.get('os'),data.get('architecture'))!=('linux','amd64'):
            raise ValueError('image-platform-mismatch')
        return 'sha256:'+hashlib.sha256(raw).hexdigest()

def produce(folder, record, stage):
    archive=folder/'api.tar'
    flags=[a for k,v in record['build']['args'].items() for a in ('--build-arg',f'{k}={v}')]
    with tempfile.TemporaryDirectory(prefix='tracked-api-context-', dir=folder.parent) as scratch:
        root=Path(scratch)
        tar_path=root/'context.tar'
        subprocess.run(['git','archive','--format=tar','--output',str(tar_path),
                        record['contextTree']],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                        check=True,timeout=30)
        context=root/'api'
        context.mkdir()
        with tarfile.open(tar_path,'r:') as t: t.extractall(context,filter='data')
        stage('build','base2-api-build',['docker','build','--platform',PLATFORM,'--tag',IMAGE,*flags,str(context)],720)
    stage('save','docker-save',['docker','save','--output',str(archive),IMAGE],180,dependency='build')
    image=image_config(archive)
    if image!=shell('docker','image','inspect','--format','{{.Id}}',IMAGE):
        raise ValueError('image-config-mismatch')
    toolchain={'docker':shell('docker','version','--format','{{.Server.Version}}'),
               'compose':shell('docker','compose','version','--short'),
               'buildx':shell('docker','buildx','version'),
               'runnerImage':os.environ.get('ImageOS',''),
               'runnerVersion':os.environ.get('ImageVersion','')}
    receipt={**record,'imageId':image,'toolchain':toolchain,'archiveDigest':digest_file(archive)}
    (folder/'build.json').write_text(json.dumps(receipt,sort_keys=True)+'\n')
    print(f"verified API image {image}; {archive.stat().st_size} bytes",flush=True)

def consume(folder, record, stage, check):
    receipt=json.loads((folder/'build.json').read_text())
    if set(receipt)!=set(record)|{'imageId','toolchain','archiveDigest'} or any(receipt[k]!=v for k,v in record.items()):
        raise ValueError('image-provenance-mismatch')
    archive=folder/'api.tar'
    image=image_config(archive)
    if digest_file(archive)!=receipt['archiveDigest']: raise ValueError('bundle-digest-mismatch')
    if image!=receipt['imageId']: raise ValueError('image-config-mismatch')
    stage('load','docker-load',['docker','load','--input',str(archive)],180)
    if image!=shell('docker','image','inspect','--format','{{.Id}}',IMAGE):
        raise ValueError('image-config-mismatch')
    stage('check','api-'+check,['docker','run','--rm','--pull','never','--network','none','--read-only',
          '--tmpfs','/tmp','--cap-drop','ALL','--security-opt','no-new-privileges','--entrypoint',
          'python',image,'-c',CLAIMS[check]],30,dependency='load')
    print(f"{check} passed with API image {image}",flush=True)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('mode', choices=('produce',*CLAIMS)); p.add_argument('folder',type=Path)
    p.add_argument('evidence',type=Path); a=p.parse_args()
    stage_ids=('build','save') if a.mode=='produce' else ('load','check')
    rows=[]; reason=None; binding=None
    def put():
        a.evidence.write_text(json.dumps({'stages':rows,'validationFailure':reason},indent=2)+'\n')
    def stage(*args,**kwargs):
        row=run_stage(binding,*args,**kwargs)
        rows.append(row); put()
        if row['state']!='passed':
            print('API image stage:', row['stage'], row['reason'], row['exitCode'], flush=True)
            raise ValueError('stage-failed')
    try:
        binding=identity(git('rev-parse','HEAD'),git('rev-parse','HEAD^{tree}'),int(os.environ['GITHUB_RUN_ID']),int(os.environ['GITHUB_RUN_ATTEMPT']))
        a.folder.mkdir(parents=True,exist_ok=True)
        record=expected()
        if a.mode=='produce': produce(a.folder,record,stage)
        else: consume(a.folder,record,stage,a.mode)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,subprocess.SubprocessError,tarfile.TarError) as exc:
        reason=str(exc) if isinstance(exc,ValueError) and str(exc) in CONTROLLED else 'validation-unclassified'
        if binding:
            for sid in stage_ids[len(rows):]:
                rows.append(observation(binding,sid,'blocked',dependency=rows[-1]['stage'] if rows else 'validation'))
        put(); print('API image reuse: '+reason,flush=True)
        raise SystemExit(1) from None
    put()

if __name__=='__main__': main()
