"""Tracked middleware chains on synthetic normalized upstream routes."""
from copy import deepcopy
from pathlib import Path
import re
import unittest

import yaml
from preview_health_profile import FileProfile
from test_preview_health_native import native_fixture, N
from scripts.python.pi_preview_registration import digest


class TrackedProfile(unittest.TestCase):
    def test_tracked_chains(self):
        for filename in ('dynamic', 'dynamic-full-preview'):
            template = Path('traefik', filename + '.yml').read_text()
            config = yaml.safe_load(re.sub(r'[$][{][^}]+[}]', 'fixture', template))['http']
            policy = deepcopy(config['middlewares'])

            def resolve(name, value):
                if policy[name] != value:
                    raise PermissionError
                return digest(['fixture-version',name])

            profile = FileProfile(config.get('serversTransports',{}), resolve)
            for name, router in config['routers'].items():
                chain = router.get('middlewares', [])
                if not chain:
                    continue
                routers, services, _, request = native_fixture()
                routers['api@file']['middlewares'] = list(chain)
                service = config['services'].get(router.get('service'), {})
                transport = service.get('loadBalancer',{}).get('serversTransport')
                if transport:
                    services['api']['loadBalancer']['serversTransport'] = transport

                def route():
                    return N.select_route(routers, services, config['middlewares'], request, profile=profile)

                with self.subTest(file=filename,router=name):
                    if any(set(policy[k]) & {'redirectRegex','redirectScheme'} for k in chain):
                        with self.assertRaisesRegex(ValueError,'NATIVE_MIDDLEWARE_UNSUPPORTED'):
                            route()
                    else:
                        original = route()
                        if len(chain) > 1:
                            routers['api@file']['middlewares'].reverse()
                            self.assertNotEqual(original,route())
