"""Synthetic packaging only; does not inspect a daemon or run an image."""
import copy
import hashlib
import json
import unittest

from scripts.python import pi_preview_release as release


def package(value):
    raw = json.dumps(value, indent=2).encode()
    return dict(mediaType=release.IMAGE, digest='sha256:'+hashlib.sha256(raw).hexdigest(), size=len(raw)), raw


def image(digit):
    return dict(schemaVersion=2, mediaType=release.IMAGE, layers=[],
                config=dict(mediaType=release.CONFIG, size=42, digest='sha256:'+digit*64))


class ProducerTests(unittest.TestCase):
    def setUp(self):
        self.manifest = dict(schema_version=1, kind='base2-oci-release-v1', revision='a'*40,
                             components={'frontend':'d'*64, 'api':'e'*64})
        # OpenClaw producer_fixture at handoff revision 145d5dc7.
        self.digest = '982f476d380a61725c5e7b2d438bbbf4f72bf29d561e45f6fd77a54e7442f22a'

    def test_shared_vector_and_503_body(self):
        for ready, status in [(True,200),(False,503)]:
            code, body = release.marker(self.manifest, registered_revision='a'*40,
                                        registered_digest=self.digest, ready=ready)
            self.assertEqual(code,status)
            self.assertEqual(json.loads(body), dict(ready=ready,revision='a'*40,artifact_digest=self.digest))
            self.assertIs(json.loads(body)['ready'],ready)

    def test_original_oci_bytes_and_only_two_roles(self):
        parts={role:package(image(n)) for role,n in [('api','1'),('frontend','2')]}
        manifest=release.build_manifest('a'*40,parts)
        for role, (desc,raw) in parts.items():
            self.assertEqual(manifest['components'][role],hashlib.sha256(raw).hexdigest())
            self.assertNotEqual(desc['digest'],json.loads(raw)['config']['digest'])
        for bad in [dict(api=parts['api']),dict(parts,worker=parts['api'])]:
            with self.assertRaises(ValueError):
                release.build_manifest('a'*40,bad)

    def test_index_config_tag_and_tampered_blob(self):
        desc,raw=package(image('1'))
        for d,b in [(dict(desc, digest='latest'),raw),(dict(desc,digest='sha256:'+'1'*64),raw),
                    (dict(desc,mediaType='application/vnd.oci.image.index.v1+json'),raw),
                    (desc,raw+b' '),package({'architecture':'amd64','os':'linux'}),
                    package(dict(image('1'),manifests=[])),package(dict(image('1'),schemaVersion=2.0)),
                    package(dict(image('1'),artifactType='application/example')),
                    package(dict(image('1'),layers=[{}]))]:
            with self.subTest(descriptor=d),self.assertRaises(ValueError):
                release.component_digest(d,b)

    def test_wrong_registered_binding_or_shape(self):
        for field,value in [('revision','b'*40),('schema_version',True),('extra',1),
                            ('components',{'frontend':'latest','api':'e'*64})]:
            m=copy.deepcopy(self.manifest); m[field]=value
            with self.assertRaises(ValueError):
                release.marker(m,registered_revision='a'*40,registered_digest=self.digest,ready=False)
        for ready,digest in [(0,self.digest),(1,self.digest),(True,'f'*64)]:
            with self.assertRaises(ValueError):
                release.marker(self.manifest,registered_revision='a'*40,registered_digest=digest,ready=ready)
