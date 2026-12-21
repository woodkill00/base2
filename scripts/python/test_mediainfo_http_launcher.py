# The launcher regression uses fixture subprocesses only; it is not HTTP or scanner proof.
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

BODY = Path(__file__).resolve().parents[1] / 'bash' / 'e2e-mediainfo-http-body.sh'
IMAGE = 'sha256:' + '1' * 64
COMMIT = '2' * 40


class Launcher(unittest.TestCase):
    def run_launcher(self, fail, *, manifest=True, fixture=True,
                     boundary_exit=0, boundary_output="passed"):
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
                'import os, sys\nif sys.argv[1] == "sanitize-compose": print("[]")\n'
                'else: raise SystemExit(int(os.environ["BASE2_LAUNCHER_TEST_EXIT"]))\n'
            )
            if fixture:
                case = root / 'api' / 'tests' / 'test_media_upload_boundary_contract.py'
                case.parent.mkdir(parents=True)
                case.write_text('# synthetic launcher fixture\n')
            (bin_dir / 'git').write_text('#!/bin/sh\nprintf "%s\\n" "$GITHUB_SHA"\n')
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
                        GITHUB_EVENT_NAME='push', GITHUB_REF='refs/heads/test/mediainfo',
                        GITHUB_RUN_ID='1', GITHUB_RUN_ATTEMPT='1', GITHUB_SHA=COMMIT,
                        E2E_SITE_PROFILE='base2-obsidian', E2E_API_PORT='18080',
                        RUNNER_TEMP=str(root), BASE2_E2E_MEDIA_IMAGE_ID=IMAGE,
                        BASE2_MEDIA_HTTP_DEFINITIONS_VOLUME='base2-media-defs-1-1-db',
                        BASE2_MEDIA_HTTP_DEFINITIONS_VERSION='28218',
                        BASE2_MEDIA_HTTP_DEFINITIONS_EPOCH='1797811200')
            result = subprocess.run(['bash', str(BODY), str(root)], env=safe,
                                    text=True, capture_output=True, timeout=10)
            path = root / 'base2-media-http-evidence' / 'stages.jsonl'
            self.assertTrue(path.is_file(), result.stderr)
            return result, [json.loads(x) for x in path.read_text().splitlines()]

    def test_all_stage_assignments_and_cleanup(self):
        result, records = self.run_launcher(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r['stage'] for r in records], [
            'image_identity', 'scanner_wall_clock_preflight',
            'ephemeral_signing_and_isolated_stack', 'exact_running_image_and_producer_uid',
            'exact_app_declaration_contract', 'complete', 'cleanup',
        ])

        self.assertEqual((records[-3]['exitCode'], records[-3]['reason']), (0, 'passed'))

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
