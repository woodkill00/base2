# The launcher regression uses fixture subprocesses only; it is not HTTP or scanner proof.
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

BODY = Path(__file__).resolve().parents[1] / 'bash' / 'e2e-mediainfo-http-body.sh'
IMAGE = 'sha256:' + '1' * 64
COMMIT = '2' * 40
TREE = '3' * 40
HEAD = '4' * 40
BASE = '5' * 40
ROUTE = Path(__file__).resolve().with_name('media_inspector_ci_route.py')


class Launcher(unittest.TestCase):
    def run_launcher(self, fail, *, manifest=True, fixture=True,
                     boundary_exit=0, boundary_output="passed", event_name="push",
                     mismatched_image=False, full_size_exit=0, evidence_exit=0):
        with TemporaryDirectory(prefix='media-http-launcher-test-') as name:
            root = Path(name)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            definition_dir = root / 'base2-media-http-definitions'
            definition_dir.mkdir(mode=0o700)
            if manifest:
                receipt = definition_dir / 'definition-files.sha256'
                receipt.write_text(''.join('1' * 64 + '  ' + stem + '.cvd\n'
                                           for stem in ('main', 'daily', 'bytecode')))
                receipt.chmod(0o600)
            scripts = root / 'e2e' / 'support'
            scripts.mkdir(parents=True)
            (scripts / 'mediainfo_http.py').write_text(
                'import os, sys\nfrom pathlib import Path\n'
                'mode=sys.argv[1]\n'
                'if mode == "sanitize-compose": print("[]")\n'
                'else:\n'
                '    with Path(os.environ["BASE2_LAUNCHER_TEST_MODES"]).open("a") as out: out.write(mode+"\\n")\n'
                '    key={"exercise":"BASE2_LAUNCHER_TEST_EXIT","exercise-boundary":"BASE2_LAUNCHER_FULL_SIZE_EXIT",'
                '"verify-boundary-evidence":"BASE2_LAUNCHER_EVIDENCE_EXIT"}[mode]\n'
                '    raise SystemExit(int(os.environ[key]))\n'
            )
            if fixture:
                case = root / 'api' / 'tests' / 'test_media_upload_boundary_contract.py'
                case.parent.mkdir(parents=True)
                case.write_text('# synthetic launcher fixture\n')
            route_script = root / 'scripts' / 'python' / ROUTE.name
            route_script.parent.mkdir(parents=True)
            shutil.copyfile(ROUTE, route_script)
            (bin_dir / 'git').write_text('''#!/bin/bash
set -eu
case "${*:3}" in
  "rev-parse --verify HEAD^{commit}"|"rev-parse HEAD") echo "$GITHUB_SHA" ;;
  "rev-parse --verify HEAD^{tree}") echo "$BASE2_LAUNCHER_TREE" ;;
  "rev-parse --verify $BASE2_LAUNCHER_HEAD^{commit}") echo "$BASE2_LAUNCHER_HEAD" ;;
  "rev-parse --verify $BASE2_LAUNCHER_BASE^{commit}") echo "$BASE2_LAUNCHER_BASE" ;;
  "rev-list --parents -n 1 HEAD") printf '%s %s %s\\n' "$GITHUB_SHA" "$BASE2_LAUNCHER_BASE" "$BASE2_LAUNCHER_HEAD" ;;
  "status --porcelain=v1 --untracked-files=all") ;;
  *) exit 42 ;;
esac
''')
            (bin_dir / 'docker').write_text('''#!/bin/bash
set -eu
case "$1" in
  run)
    if [[ "$*" == *"frozen definition digest receipt"* ]]; then
      [[ "$*" == *" --rm -i --pull never --network none --read-only --user 0:0 --cap-drop ALL "* &&
         "$*" == *" --cap-add SETUID --cap-add SETGID --cap-add SETPCAP "* &&
         "$*" == *" --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777 "* &&
         "$*" != *"--mount"* && "$*" == *"/var/lib/clamav:ro"* ]]
      for stem in main daily bytecode; do
        IFS= read -r row
        [[ "$row" == "$(printf '%064d' 0 | tr 0 1)  $stem.cvd" ]]
      done
      ! IFS= read -r extra
      echo '2026-12-21T00:00:00Z'
    else printf '%s %s\n' 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=' 'BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB='; fi ;;
  inspect|image)
    if [[ "$*" == *"inspect"* ]]; then echo "$BASE2_E2E_MEDIA_IMAGE_ID"; fi ;;
  compose)
    case "$*" in
      *"ps -q media-inspector"*) printf '%064d\n' 1 ;;
      *"id -u"*|*"id -g"*) echo 1000 ;;
      *"exec -T -w /app api env PYTHONPATH=/app python -B -c "*)
        test "${@: -2:1}" = "/app/api/tests/test_media_upload_boundary_contract.py"
        test "${@: -1:1}" = "$BASE2_LAUNCHER_TEST_DIGEST"
        printf '%s\\n' "$BASE2_LAUNCHER_TEST_BOUNDARY_OUTPUT"
        exit "$BASE2_LAUNCHER_TEST_BOUNDARY_EXIT" ;;
      *"ps -a"*) echo '[]' ;;
    esac ;;
  tag) ;;
  *) exit 42 ;;
esac
''')
            for tool in bin_dir.iterdir():
                tool.chmod(0o700)
            safe = dict(os.environ, PATH=str(bin_dir) + ':' + os.environ['PATH'],
                        BASE2_LAUNCHER_TEST_BOUNDARY_EXIT=str(boundary_exit),
                        BASE2_LAUNCHER_TEST_BOUNDARY_OUTPUT=boundary_output,
                        BASE2_LAUNCHER_TEST_DIGEST=sha256(b'# synthetic launcher fixture\n').hexdigest(),
                        BASE2_LAUNCHER_TEST_EXIT=str(fail), GITHUB_ACTIONS='true',
                        BASE2_LAUNCHER_TEST_MODES=str(root/'modes'),
                        BASE2_LAUNCHER_FULL_SIZE_EXIT=str(full_size_exit),
                        BASE2_LAUNCHER_EVIDENCE_EXIT=str(evidence_exit),
                        GITHUB_EVENT_NAME=event_name, GITHUB_REF='refs/heads/test/mediainfo',
                        GITHUB_RUN_ID='1', GITHUB_RUN_ATTEMPT='1', GITHUB_SHA=COMMIT,
                        GITHUB_REPOSITORY='woodkill00/base2',
                        GITHUB_EVENT_PATH=str(root/'event.json'), GITHUB_OUTPUT=str(root/'output'),
                        BASE2_LAUNCHER_TREE=TREE, BASE2_LAUNCHER_HEAD=HEAD, BASE2_LAUNCHER_BASE=BASE,
                        E2E_SITE_PROFILE='base2-obsidian', E2E_API_PORT='18080',
                        RUNNER_TEMP=str(root), BASE2_E2E_MEDIA_IMAGE_ID=IMAGE,
                        BASE2_MEDIA_HTTP_DEFINITIONS_VOLUME='base2-media-defs-1-1-db',
                        BASE2_MEDIA_HTTP_DEFINITIONS_VERSION='28218',
                        BASE2_MEDIA_HTTP_DEFINITIONS_EPOCH='1797811200')
            event = {'repository': {'full_name': 'woodkill00/base2'}, 'ref': safe['GITHUB_REF'],
                     'after': COMMIT, 'deleted': False}
            if event_name == 'pull_request':
                safe.update(GITHUB_REF='refs/pull/17/merge', GITHUB_HEAD_REF='test/mediainfo', GITHUB_BASE_REF='main')
                event = {'repository': {'full_name':'woodkill00/base2'}, 'action':'ready_for_review', 'number':17,
                         'pull_request': {'number':17, 'draft':False,
                                          'head':{'sha':HEAD,'ref':'test/mediainfo','repo':{'full_name':'woodkill00/base2'}},
                                          'base':{'sha':BASE,'ref':'main','repo':{'full_name':'woodkill00/base2'}}}}
            (root/'event.json').write_text(json.dumps(event))
            (root/'output').touch()
            for mode, extra in [('select', []), ('bind-image', ['--image', IMAGE])]:
                prepared = subprocess.run(['python3','-I','-B',str(route_script), mode, '--repo', str(root), *extra],
                                          env=safe, text=True, capture_output=True, timeout=10)
                self.assertEqual(prepared.returncode, 0, prepared.stderr)
            if mismatched_image:
                safe['BASE2_E2E_MEDIA_IMAGE_ID'] = 'sha256:' + '9' * 64
            result = subprocess.run(['bash', str(BODY), str(root)], env=safe,
                                    text=True, capture_output=True, timeout=10)
            path = root / 'base2-media-http-evidence' / 'stages.jsonl'
            if mismatched_image:
                self.assertFalse(path.exists())
                return result, []
            self.assertTrue(path.is_file(), result.stderr)
            modes = (root/'modes')
            if manifest and fixture and boundary_exit == 0 and boundary_output == "passed":
                expected = ["exercise"]
                if fail == 0:
                    expected.append("exercise-boundary")
                    if full_size_exit == 0:
                        expected.append("verify-boundary-evidence")
                self.assertEqual(modes.read_text().splitlines(), expected)
            else:
                self.assertFalse(modes.exists())
            return result, [json.loads(x) for x in path.read_text().splitlines()]

    def test_all_stage_assignments_and_cleanup(self):
        result, records = self.run_launcher(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r['stage'] for r in records], [
            'image_identity', 'scanner_wall_clock_preflight',
            'ephemeral_signing_and_isolated_stack', 'exact_running_image_and_producer_uid',
            'exact_app_declaration_contract', 'http_and_durable_worker_results',
            'full_size_http_boundary', 'full_size_http_boundary_evidence', 'complete', 'cleanup',
        ])

        self.assertEqual((records[4]['exitCode'], records[4]['reason']), (0, 'passed'))

    def test_exact_pull_request_route_reaches_same_launcher(self):
        result, records = self.run_launcher(0, event_name='pull_request')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(records[-1]['stage'], 'cleanup')
        self.assertTrue(all(row['sourceCommit'] == COMMIT for row in records))

    def test_image_binding_mismatch_rejected_before_stack(self):
        result, records = self.run_launcher(0, event_name='pull_request', mismatched_image=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('route-receipt-mismatch', result.stderr)
        self.assertEqual(records, [])

    def test_full_size_failure_and_receipt_failure_stay_red_and_cleanup(self):
        for full_size, evidence, stage, code in ((49,0,'full_size_http_boundary',49),
                                                 (0,51,'full_size_http_boundary_evidence',51)):
            with self.subTest(stage=stage):
                result, records = self.run_launcher(0, event_name='pull_request',
                                                    full_size_exit=full_size, evidence_exit=evidence)
                self.assertEqual(result.returncode,code,result.stderr)
                self.assertEqual((records[-2]['stage'],records[-2]['exitCode']),(stage,code))
                self.assertEqual((records[-1]['stage'],records[-1]['exitCode']),('cleanup',0))
                self.assertFalse(any(r['stage']=='complete' for r in records))

    def test_legacy_wall_budget_rejects_before_command(self):
        prefix=BODY.read_text().split('[[ $# = 1',1)[0].split('readonly legacy_started=',1)[1]
        program='set -euo pipefail\nreadonly legacy_started='+prefix
        program+='\nSECONDS=$((legacy_started+960))\nlegacy_run printf SHOULD_NOT_RUN\n'
        result=subprocess.run(['bash','-c',program],capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,124,result.stderr)
        self.assertNotIn('SHOULD_NOT_RUN',result.stdout)

    def test_declaration_boundary_failure_is_allowlisted_and_blocks_http(self):
        for fixture, child_exit, output, exit_code, reason in (
                (False, 0, 'passed', 2, 'host_fixture_missing'),
                (True, 6, 'case_first_disallowed', 6, 'case_first_disallowed'),
                (True, 124, 'synthetic internal diagnostic', 124, 'deadline_exceeded'),
                (True, 0, 'synthetic private output', 1, 'executor_or_unrecognized_result'),
        ):
            with self.subTest(reason=reason):
                result, records = self.run_launcher(
                    47, fixture=fixture, boundary_exit=child_exit, boundary_output=output)
                self.assertEqual(result.returncode, exit_code, result.stderr)
                boundary = [r for r in records if r['stage'] == 'exact_app_declaration_contract']
                self.assertEqual([(r['exitCode'], r['reason']) for r in boundary if 'reason' in r],
                                 [(exit_code, reason)])
                self.assertFalse(any(r['stage'] == 'http_and_durable_worker_results' for r in records))
                self.assertNotIn('synthetic internal diagnostic', result.stdout + result.stderr + str(records))
                self.assertNotIn('synthetic private output', result.stdout + result.stderr + str(records))
                self.assertEqual((records[-1]['stage'], records[-1]['exitCode']), ('cleanup', 0))

    def test_missing_private_manifest_blocks_startup(self):
        result, records = self.run_launcher(0, manifest=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([r['stage'] for r in records],
                         ['image_identity', 'scanner_wall_clock_preflight', 'cleanup'])

    def test_application_error_retains_correct_stage(self):
        result, records = self.run_launcher(47)
        self.assertEqual(result.returncode, 47, result.stderr)
        self.assertEqual((records[-2]['stage'], records[-2]['exitCode']),
                         ('http_and_durable_worker_results', 47))
        self.assertEqual((records[-1]['stage'], records[-1]['exitCode']), ('cleanup', 0))


if __name__ == '__main__':
    unittest.main()
