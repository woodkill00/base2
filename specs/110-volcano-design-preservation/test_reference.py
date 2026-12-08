"""Guard original reference images against unreviewed snapshot regeneration."""
import hashlib
import json
import re
import struct
import subprocess
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


class ReferenceContract(unittest.TestCase):
    def test_python_security_repairs_cover_all_deployment_consumers(self):
        expected = {
            'api/requirements.txt': ['pyjwt[crypto]==2.15.1', 'pypdf==6.21.4', 'urllib3==2.8.0'],
            'django/requirements.txt': ['django==6.1.1'],
            'digital_ocean/requirements.lock': ['pyjwt[crypto]==2.15.1', 'urllib3==2.8.0', 'oauthlib==4.0.0'],
        }
        for path, pins in expected.items():
            source = (ROOT / path).read_text()
            for pin in pins:
                self.assertIn(pin, source, path)

        # The application still uses the secure pypdf pin above. The isolated
        # inspector deliberately replaced that parser with its native QPDF helper.
        for path in (
            'api/requirements-media-inspector.txt',
            'api/requirements-media-inspector-alpine.txt',
        ):
            source = (ROOT / path).read_text()
            self.assertIsNone(re.search(r'^\s*pypdf\b', source, re.IGNORECASE | re.MULTILINE), path)
        implementation = (ROOT / 'api/services/media_inspector_pdf.py').read_text()
        self.assertIn("HELPER = '/usr/bin/base2-qpdf-preview'", implementation)
        for path in ('api/Dockerfile.media-inspector', 'api/Dockerfile.media-inspector-alpine'):
            self.assertIn('/usr/bin/base2-qpdf-preview', (ROOT / path).read_text(), path)

    def test_hardened_css_compiler_and_compatibility_are_selected(self):
        package = json.loads((ROOT / 'react-app/package.json').read_text())
        lock = json.loads((ROOT / 'react-app/package-lock.json').read_text())
        self.assertEqual(package['devDependencies']['tailwindcss'], '4.3.3')
        self.assertEqual(package['devDependencies']['@tailwindcss/postcss'], '4.3.3')
        self.assertEqual(package['dependencies']['axios'], '1.20.0')
        self.assertFalse(any(name.endswith('/braces') for name in lock['packages']))
        self.assertIn("'@tailwindcss/postcss'", (ROOT / 'react-app/postcss.config.js').read_text())
        css = (ROOT / 'react-app/src/index.css').read_text()
        self.assertIn("@config '../tailwind.config.js'", css)
        self.assertIn("@import 'tailwindcss/utilities.css'", css)
        self.assertNotIn('@tailwind base', css)

    def test_original_reference_and_scoped_edge_tab_amendment(self):
        original = '278b063dd22d58ea234f55b70aadce39bc5e6225'
        reviewed = '61a32d44b952546ec9bbd980417a8d1bccbcc720'
        manifest = 'specs/110-volcano-design-preservation/reference.json'
        review = 'specs/124-shared-workspace-policy/visual-reference-review-47196565462.json'
        snapshots = 'e2e/layout/volcano-preservation.spec.ts-snapshots'
        edge_tab_states = {
            'volcano-390-home-chromium-linux.png',
            'volcano-390-left-chromium-linux.png',
            'volcano-390-right-chromium-linux.png',
            'volcano-1440-left-chromium-linux.png',
            'volcano-1440-right-chromium-linux.png',
        }

        def from_history(commit, path):
            result = subprocess.run(
                ['git', 'show', f'{commit}:{path}'], cwd=ROOT,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
            )
            self.assertEqual(result.returncode, 0, f'Full reference history required: {commit}:{path}')
            return result.stdout

        original_reference = from_history(original, manifest)
        self.assertEqual((ROOT / manifest).read_bytes(), original_reference,
                         'The original owner approval and image hashes must be preserved')
        reference = json.loads(original_reference)
        expected = {f'volcano-{width}-{state}-chromium-linux.png'
                    for width in (390, 1440)
                    for state in ('home', 'left', 'right', 'palette')}
        self.assertEqual(set(reference['screenshots']), expected)

        # The later request changes default tab position and adds movement controls.
        # It does not replace the historical approval or authorize other snapshot changes.
        ledger = json.loads(from_history(reviewed, review))
        changes = {}
        for entry in ledger['previous_snapshots']:
            if entry['target'].startswith(snapshots + '/'):
                name = entry['target'].split('/')[-1]
                self.assertNotIn(name, changes, 'Duplicate visual transition')
                changes[name] = entry
        self.assertEqual(set(changes), edge_tab_states)

        for name, original_hash in reference['screenshots'].items():
            with self.subTest(name=name):
                path = f'react-app/{snapshots}/{name}'
                first = from_history(original, path)
                self.assertEqual(hashlib.sha256(first).hexdigest(), original_hash)
                current_hash = original_hash
                if name in changes:
                    entry = changes[name]
                    self.assertEqual(entry['target'], f'{snapshots}/{name}')
                    self.assertEqual(entry['prior_sha'], original_hash)
                    amended = from_history(reviewed, path)
                    current_hash = hashlib.sha256(amended).hexdigest()
                    self.assertEqual(entry['candidate_sha'], current_hash)
                    self.assertNotEqual(current_hash, original_hash)
                    self.assertEqual(struct.unpack('>II', first[16:24]),
                                     struct.unpack('>II', amended[16:24]))
                self.assertEqual(hashlib.sha256((ROOT / path).read_bytes()).hexdigest(),
                                 current_hash, f'Unreviewed visual reference change: {name}')

    def test_approved_design_is_selected_by_deployment_and_release_matrices(self):
        reference = json.loads((HERE / 'reference.json').read_text())
        self.assertEqual(reference['ownerApproval'], 'approved')
        docker = (ROOT / 'react-app/Dockerfile').read_text()
        self.assertIn('ARG BASE2_VOLCANO_LAYOUT=true', docker)
        self.assertIn('ENV VITE_VOLCANO110_PREVIEW=${BASE2_VOLCANO_LAYOUT}', docker)
        for path in ('development.docker.yml', 'local.docker.yml'):
            self.assertIn('BASE2_VOLCANO_LAYOUT=${BASE2_VOLCANO_LAYOUT:-true}', (ROOT / path).read_text())
        for name in ('media-release', 'operations-release', 'workspace-release', 'restricted'):
            self.assertIn("VITE_VOLCANO110_PREVIEW: 'true'", (ROOT / f'react-app/playwright.{name}.config.mjs').read_text())
        gate = json.loads((ROOT / 'scripts/config/complete-gate-v1.json').read_text())
        check = next(c for c in gate['checks'] if c['id'] == 'feature-110-volcano')
        self.assertTrue(check['required'])


if __name__ == '__main__':
    unittest.main()
