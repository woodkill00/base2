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

    def test_supported_public_policies_individually_bind_the_route(self):
        policies = {
            'headers': {'frameDeny':True,'contentTypeNosniff':True,'referrerPolicy':'no-referrer',
                        'customResponseHeaders':{'X-Robots-Tag':'noindex, nofollow, noarchive'}},
            'rateLimit': {'average':100,'burst':50},
        }
        for kind, value in policies.items():
            with self.subTest(kind=kind):
                routers, services, mw, q = native_fixture()
                baseline = N.select_route(routers, services, mw, q)
                routers['api@file']['middlewares'] = ['fixture-policy']
                mw['fixture-policy'] = {kind:value}
                route = N.select_route(routers, services, mw, q)
                self.assertEqual((route['alias'],route['port'],route['upstream_path']),('api',8080,'/api/health'))
                self.assertNotEqual(route['route_digest'],baseline['route_digest'])

    def test_remaining_middleware_shapes_refused(self):
        shapes = {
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

    def test_paired_public_roles_and_selected_protected_routes(self):
        routers, services, mw, q = native_fixture()
        mw.update({
            'security': {'headers': {'frameDeny':True, 'contentTypeNosniff':True,
                                     'customResponseHeaders':{'X-Robots-Tag':'noindex, nofollow, noarchive'}}},
            'limit': {'rateLimit':{'average':100,'burst':50}},
            'owner': {'ipAllowList':{'sourceRange':['192.0.2.0/24']}},
            'login': {'basicAuth':{'users':['synthetic-placeholder'],'removeHeader':True}},
        })
        for role in ('frontend','api'):
            routers[role+'@file']['middlewares'] = ['security','limit']
        routers['docs@file'] = dict(routers['api@file'],
            rule='Host(`docs.example.invalid`) && (PathPrefix(`/docs`) || PathPrefix(`/redoc`))',
            middlewares=['owner','login','security','limit'])
        for role, path in [('frontend','/health'),('api','/api/health')]:
            with self.subTest(role=role):
                request = dict(q,path=path)
                route = N.select_route(routers,services,mw,request)
                self.assertEqual((route['alias'],route['port'],route['upstream_path']),(role,8080,path))
                reordered = deepcopy(routers)
                reordered[role+'@file']['middlewares'].reverse()
                self.assertNotEqual(route['route_digest'], N.select_route(reordered,services,mw,request)['route_digest'])
                changed = deepcopy(mw)
                changed['limit']['rateLimit']['burst'] += 1
                self.assertNotEqual(route['route_digest'], N.select_route(routers,services,changed,request)['route_digest'])
        for path in ('/docs','/redoc'):
            with self.subTest(protected=path), self.assertRaisesRegex(Refused,'NATIVE_MIDDLEWARE_UNSUPPORTED'):
                N.select_route(routers,services,mw,dict(q,hostname='docs.example.invalid',path=path))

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
