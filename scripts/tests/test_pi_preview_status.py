"""Offline status protocol, transport boundaries, and CLI redaction."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.python import pi_preview as cli
from scripts.python import pi_preview_status as status


class StatusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.env = root / 'input'
        self.env.write_text('PI_PREVIEW_ENABLED=true\nPI_PREVIEW_PROJECT=sample\n'
                            'PI_PREVIEW_PROFILE=testing\nPI_PREVIEW_SSH_ALIAS=sample-target\n')
        self.cfg = root / 'config'
        identity, pins = root/'identity', root/'pins'
        for p in (identity, pins):
            p.touch(mode=0o600)
        self.cfg.write_text(f"""Host sample-target
HostName test.invalid
User viewer
IdentityFile {identity}
UserKnownHostsFile {pins}
HostKeyAlias sample-target
HostKeyAlgorithms ssh-ed25519
ConnectTimeout 4
IdentitiesOnly yes
IdentityAgent none
BatchMode yes
StrictHostKeyChecking yes
GlobalKnownHostsFile /dev/null
UpdateHostKeys no
ControlMaster no
ControlPath none
ForwardAgent no
ClearAllForwardings yes
RequestTTY no
""")
        self.cfg.chmod(0o600)
        env = patch.dict(os.environ, BASE2_STATUS_SSH_CONFIG=str(self.cfg),
                         BASE2_STATUS_POLICY_REVISION='a'*64)
        env.start()
        self.addCleanup(env.stop)

    def invoke(self, action='status'):
        output = io.StringIO()
        with redirect_stdout(output):
            rc = cli.main([action, '--env-file', str(self.env)])
        self.assertNotIn('PRIVATE_CANARY', output.getvalue())
        return rc, json.loads(output.getvalue())

    def success(self, payload):
        req = json.loads(payload)
        self.assertEqual(set(req), {'action','schema_version','policy_revision','project_id','profile_id','request_id'})
        return dict(req, status='ok', error_code='COORDINATOR_STATUS_OK', execution_authority=False,
                    protocol_revision='project-preview-status-v1', installed_source_revision=None,
                    request_digest=hashlib.sha256(payload).hexdigest(), preview_state='unknown',
                    provider_calls=0, vault_reads=0)

    def test_only_explicit_status_can_connect(self):
        with patch.object(status, 'exchange') as exchange:
            for action in ('doctor','plan','request-preview','request-teardown'):
                self.assertFalse(self.invoke(action)[1]['connectivity_verified'])
            self.env.write_text('PI_PREVIEW_ENABLED=false')
            self.assertEqual(self.invoke()[0], 2)
            exchange.assert_not_called()

    def test_fresh_status_and_fixed_command(self):
        ids = []
        def fake(args, payload):
            self.assertEqual(args[-3:], ['--','sample-target',status.PROTOCOL])
            self.assertIn('stricthostkeychecking=yes', args)
            self.assertIn('identityagent=none', args)
            resp = self.success(payload)
            ids.append(resp['request_id'])
            return 0, json.dumps(resp).encode()
        with patch.object(status, 'exchange', side_effect=fake):
            for _ in range(2):
                rc, body = self.invoke()
                self.assertEqual((rc, body['connectivity_verified'],body['preview_state']), (0,True,'unknown'))
                self.assertNotIn('policy_revision',body)
        self.assertNotEqual(*ids)

    def test_mutations_and_malformed_output(self):
        def run(modify):
            def fake(args, payload):
                return modify(self.success(payload))
            with patch.object(status, 'exchange', side_effect=fake):
                self.assertEqual(self.invoke()[1]['code'], 'STATUS_INVALID_RESPONSE')
        for key in self.success(b'{"schema_version":2,"action":"coordinator-status","policy_revision":"a","project_id":"sample","profile_id":"testing","request_id":"status-fixture"}'):
            with self.subTest(key=key):
                run(lambda d: (0,json.dumps(dict(d, **{key:'PRIVATE_CANARY'})).encode()))
        for change in ({'extra':1},{'execution_authority':0},{'provider_calls':False},{'vault_reads':0.0}):
            run(lambda d:(0,json.dumps(dict(d,**change)).encode()))
        for bad in (b'{', b'{}{}', b'\xff', b' '*65537):
            run(lambda d:(0,bad))
        run(lambda d:(0,json.dumps(d).replace('{','{"status":"ok",',1).encode()))
        run(lambda d:(2,json.dumps(d).encode()))

    def test_refusal_and_transport_failures(self):
        env = dict(schema_version=1,status='refused',execution_authority=False,provider_calls=0,vault_reads=0)
        for reason in ('PROJECT_DENIED','PROFILE_DENIED','POLICY_MISMATCH','CALLER_DENIED','KEY_REVOKED'):
            with patch.object(status,'exchange',return_value=(2,json.dumps(dict(env,error_code=reason)).encode())):
                self.assertEqual(self.invoke()[1]['code'],'COORDINATOR_REFUSED')
        for rc, reply, code in [(0,dict(env,error_code='DENIED'),'STATUS_INVALID_RESPONSE'),
                               (2,dict(env,error_code='PRIVATE_CANARY!'),'STATUS_INVALID_RESPONSE'),
                               (255,{},'STATUS_TRANSPORT_FAILED')]:
            with patch.object(status,'exchange',return_value=(rc,json.dumps(reply).encode())):
                self.assertEqual(self.invoke()[1]['code'],code)

    def test_enrollment_fails_before_transport(self):
        original=self.cfg.read_text()
        with patch.object(status,'exchange') as exchange:
            for old,new in [('sample-target','other-target'),('Checking yes','Checking no'),
                            ('IdentitiesOnly yes','IdentitiesOnly no'),('IdentityAgent none','IdentityAgent auto'),
                            ('ControlMaster no','ControlMaster auto'),('HostName','ProxyCommand')]:
                self.cfg.write_text(original.replace(old,new))
                self.assertEqual(self.invoke()[1]['code'],'ENROLLMENT_UNAVAILABLE')
            self.cfg.unlink()
            self.assertEqual(self.invoke()[1]['code'],'ENROLLMENT_UNAVAILABLE')
            exchange.assert_not_called()

    def test_actual_bounded_subprocess_timeout_and_overflow(self):
        for script,code in [('import time;time.sleep(3)','STATUS_TIMEOUT'),
                            ('import sys;sys.stdout.buffer.write(b"x"*70000)','STATUS_INVALID_RESPONSE')]:
            with patch.object(status,'TIMEOUT',0.5), self.assertRaisesRegex(status.StatusError,code):
                status.exchange([sys.executable,'-c',script],b'{}')
