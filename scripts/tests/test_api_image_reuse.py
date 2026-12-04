import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import sys
import unittest

from scripts.python import api_image_reuse as r
from scripts.python.release_process_evidence import identity, run_stage


class ApiReuseTests(unittest.TestCase):
    def test_compose_roles_require_exact_build_equivalence(self):
        root=Path('/repo/api')
        config={'services':{name:{'build':{'context':str(root),'dockerfile':'Dockerfile',
                'args':{'DOCKER_LIBRARY_REGISTRY':r.REGISTRY,'PYTHON_VERSION':r.BASE_TAG}}}
                for name in r.SERVICES}}
        self.assertEqual(r.resolved_inputs(config,root)['args']['PYTHON_VERSION'],r.BASE_TAG+'@'+r.BASE)
        config['services']['test-support']['build']['args']['PYTHON_VERSION']='another-tag'
        with self.assertRaisesRegex(ValueError,'compose-api-build-input-changed'):
            r.resolved_inputs(config,root)

    def test_probe_matches_real_requirements_and_classifies_safe_failures(self):
        deps = (Path(__file__).resolve().parents[2] / 'api/requirements.txt').read_text()
        self.assertEqual(r.RUNTIME_IMPORTS, ('fastapi', 'celery', 'psycopg2'))
        for name in ('fastapi', 'celery', 'psycopg2-binary'):
            self.assertIn(f'\n{name}==', deps)
        self.assertNotIn('sqlalchemy', r.CLAIMS['digest'])
        binding = identity('a' * 40, 'b' * 40, 10, 1)
        for marker, reason in [
            ('api-reuse-import-psycopg2', 'api-psycopg2-unavailable'),
            ('api-reuse-unexpected-root', 'api-unexpected-root'),
            ('api-reuse-entrypoint-unavailable', 'api-entrypoint-unavailable'),
        ]:
            row = run_stage(binding, 'check', 'api-digest',
                            [sys.executable, '-c', f'raise SystemExit({marker!r})'], 5,
                            dependency='load')
            self.assertEqual((row['reason'], row['exitCode']), (reason, 1))

    def archive(self, path, tag=r.IMAGE, platform='amd64', invalid_name=None):
        c=json.dumps({'os':'linux','architecture':platform}).encode()
        digest=hashlib.sha256(c).hexdigest()
        rows={digest+'.json':c,'layer.tar':b'synthetic',
              'manifest.json':json.dumps([{'Config':digest+'.json','RepoTags':[tag],'Layers':['layer.tar']}]).encode()}
        if invalid_name: rows[invalid_name]=b'x'
        with tarfile.open(path,'w') as t:
            for name,data in rows.items():
                member=tarfile.TarInfo(name); member.size=len(data)
                t.addfile(member,io.BytesIO(data))
        return 'sha256:'+digest

    def test_bounded_saved_manifest_binds_the_config(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'image.tar'
            image=self.archive(p)
            self.assertEqual(image,r.image_config(p))
            for kwargs,reason in [({'tag':'other:tag'},'archive-manifest'),
                                  ({'platform':'arm64'},'image-platform-mismatch'),
                                  ({'invalid_name':'../outside'},'unsafe-archive-member')]:
                self.archive(p,**kwargs)
                with self.assertRaisesRegex(ValueError,reason):
                    r.image_config(p)
