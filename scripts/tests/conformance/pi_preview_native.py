"""Explicit offline cross-repo suite. See docs/pi-preview-client.md for pinned setup."""
import hashlib
import unittest
from copy import deepcopy
from unittest.mock import Mock

from test_preview_health_native import (
    C, N, Refused, RenewalTests, capture_fixture, checkpoint_fixture,
    continuity_fixture, native_fixture,
)
from scripts.python.pi_preview_inspection import inspection_deadline, role_registrations
from scripts.python.pi_preview_status import canonical


class Base2Native(unittest.TestCase):
    def test_both_roles_agree_from_original_bytes_through_instance(self):
        registered, policies, packet = capture_fixture()
        images, claims, builds, routes = {}, {}, {}, {}
        for role, record in registered.items():
            blob = packet['images'][record['artifact_digest']]['manifest']
            images[role] = (dict(mediaType='application/vnd.oci.image.manifest.v1+json',
                                 digest='sha256:'+record['artifact_digest'],size=len(blob)), blob)
            builds[role] = dict(builder='fixture-only',inputs_digest='c'*64)
            claims[role] = dict(builds[role],role=role,revision='a'*40,platform='linux/amd64',
                                manifest_digest=record['artifact_digest'])
            routes[role] = {k:record[k] for k in ('route_digest','network_digest','port','launch_digest','mount_digest')}
        _, prepared = role_registrations('a'*40,'linux/amd64',builds,images,
                                        {r:b'synthetic' for r in builds},lambda r,_:claims[r],routes)
        self.assertEqual(prepared,registered)
        reader=Mock()
        reader.capture.side_effect=lambda:deepcopy(packet)
        source=N.NativeSource(reader,prepared,policies)
        before=source.snapshot()
        reg=dict(roles=prepared,lease_end=1600,policy_revision=packet['generation']['policy'],
                 generation_digest=hashlib.sha256(canonical(packet['generation'])).hexdigest())
        self.assertEqual(inspection_deadline(reg,before,source.snapshot(),started_at=1000,now=1001,
                                             membership_expires_at=1200),1200)
        # Reformatting a JSON blob changes its OCI identity even if decoded fields agree.
        next(iter(packet['images'].values()))['config'] += b' '
        with self.assertRaises(Refused):
            source.snapshot()

    def test_tracked_middleware_shapes_remain_unsupported(self):
        shapes = {
            'headers': {'frameDeny':True,'contentTypeNosniff':True,'referrerPolicy':'no-referrer',
                        'customResponseHeaders':{'X-Robots-Tag':'noindex, nofollow, noarchive'}},
            'rateLimit': {'average':100,'burst':50},
            'buffering': {'maxRequestBodyBytes':1048576},
            'inFlightReq': {'amount':20},
            'retry': {'attempts':2},
            'ipAllowList': {'sourceRange':['192.0.2.0/24']},
            'basicAuth': {'users':['synthetic-placeholder'],'removeHeader':True},
            'redirectRegex': {'regex':'^https://example.invalid/$','replacement':'/docs','permanent':False},
        }
        for kind,value in shapes.items():
            routers,services,mw,q=native_fixture()
            routers['api@file']['middlewares']=['fixture-policy']
            mw['fixture-policy']={kind:value}
            with self.subTest(kind=kind),self.assertRaisesRegex(Refused,'NATIVE_MIDDLEWARE_UNSUPPORTED'):
                N.select_route(routers,services,mw,q)

    def test_swagger_disjunction_on_same_entrypoint_is_not_silently_ignored(self):
        routers,services,mw,q=native_fixture()
        routers['docs@file']=dict(routers['api@file'],rule='Host(`docs.example.invalid`) && (PathPrefix(`/docs`) || PathPrefix(`/redoc`))')
        with self.assertRaisesRegex(Refused,'NATIVE_RULE_UNSUPPORTED'):
            N.select_route(routers,services,mw,q)

    def test_named_backend_transport_is_not_dropped(self):
        routers,services,mw,q=native_fixture()
        services['api']['loadBalancer']['serversTransport']='fixture-bounded'
        with self.assertRaisesRegex(Refused,'NATIVE_SERVICE_UNSUPPORTED'):
            N.select_route(routers,services,mw,q)

    def test_matching_snapshots_do_not_bridge_restart_or_replay_gap(self):
        for delta in [dict(epoch='d'*64),dict(from_cursor=9),dict(to_cursor=12),
                      dict(records=[dict(cursor=11,kind='container-change')])]:
            with self.subTest(delta=delta),self.assertRaises(Refused):
                C.verify(checkpoint_fixture(),continuity_fixture() | delta,1005)


class Base2Renewal(RenewalTests):
    """Also run upstream renewal cases against its real temporary authority state."""
    def test_replay_after_gap_cannot_remove_failure_watermark(self):
        saved=self.request()
        self.authority.renew(saved,1005)
        invalid=self.request(continuity_fixture(1006) | dict(from_cursor=11,to_cursor=13))
        with self.assertRaises(Refused):
            self.authority.renew(invalid,1006)
        failed=self.authority.load()
        self.assertGreater(failed['watermark'],0)
        with self.assertRaises(Refused):
            self.authority.renew(saved,1007)
        self.assertEqual(self.authority.load(),failed)


if __name__=='__main__':
    suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c)
                             for c in (Base2Native,Base2Renewal))
    raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
