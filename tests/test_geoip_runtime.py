"""Exercise the patched Stream update entry point with synthetic provider data."""
import contextlib
from email.message import Message
import gzip
import importlib.util
import io
import ipaddress
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import HTTPSHandler
from urllib.response import addinfourl
import zipfile

from containers.native.security_native import apply
from producer.geoip import verify_runtime


ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT/'patches/vyos/security/geoip'
MODULE = 'python/vyos/geoip.py'
UPDATER = 'src/helpers/geoip-update.py'
CRON = 'src/etc/cron.d/vyos-geoip'
INPUTS = {
    'etc/cron.d/vyos-geoip': CRON,
    'usr/libexec/vyos/geoip-update.py': UPDATER,
    'usr/lib/python3/dist-packages/vyos/geoip.py': MODULE,
}


def fake_module(name, **members):
    module = types.ModuleType(name)
    vars(module).update(members)
    return module


def maxmind_zip(edition='GeoLite2', ipv6='2001:db8::/32,2\n'):
    data = io.BytesIO()
    prefix = f'{edition}-Country_fixture/{edition}-Country-'
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr(prefix+'Locations-en.csv', 'geoname_id,country_iso_code\n1,JP\n2,US\n')
        archive.writestr(prefix+'Blocks-IPv4.csv', 'network,geoname_id\n192.0.2.0/24,1\n')
        archive.writestr(prefix+'Blocks-IPv6.csv', 'network,geoname_id\n'+ipv6)
    return data.getvalue()


def http_response(request, status, *, location=None, body=b''):
    headers = Message()
    if location:
        headers['Location'] = location
    result = addinfourl(io.BytesIO(body), headers, request.full_url, status)
    result.msg = str(status)
    return result


class GeoIPRuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root/'stream'
        self.source.mkdir()
        with tarfile.open(ROOT/'tests/fixtures/geoip/stream-original.tar.gz') as archive:
            for name in INPUTS.values():
                path = self.source/name
                path.parent.mkdir(parents=True, exist_ok=True)
                member = archive.getmember(name)
                path.write_bytes(archive.extractfile(member).read())
                path.chmod(member.mode)
        self.receipt = apply(ROOT, 'geoip', self.source)
        self.provider = {'provider': 'db-ip'}
        self.firewall = {'fixture': 'firewall'}
        self.policy = {'fixture': 'policy'}
        self.render = []
        self.commands = []
        self.dbip = gzip.compress(b'198.51.100.0,198.51.100.255,JP\n2001:db8::,2001:db8::f,US\n')
        self.redirect = 'https://downloads.example.test/country.zip?signature=fixture-signed-url'

        config = self
        class Config:
            def exists(self, path):
                return path in (['system', 'name-server'], ['firewall'], ['policy'])

            def get_config_dict(self, path, **kwargs):
                return {
                    ('firewall', 'global-options', 'geoip'): config.provider,
                    ('firewall',): config.firewall,
                    ('policy',): config.policy,
                }[tuple(path)]

        modules = [
            fake_module('vyos'),
            fake_module('vyos.configquery', ConfigTreeQuery=Config),
            fake_module('vyos.remote', download=self.download_dbip),
            fake_module('vyos.template', is_ipv4=lambda value: ipaddress.ip_address(value).version == 4,
                        render=lambda *args, **kwargs: self.render.append((args, kwargs))),
            fake_module('vyos.utils.dict', dict_search_recursive=self.find_countries),
            fake_module('vyos.utils.process', run=lambda command: self.commands.append(command) or 0),
        ]
        self.enterContext(patch.dict(sys.modules, {module.__name__: module for module in modules}))
        spec = importlib.util.spec_from_file_location('vyos.geoip', self.source/MODULE)
        self.geoip = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.geoip
        spec.loader.exec_module(self.geoip)
        self.geoip.geoip_database_path = str(self.root/'cache.db')
        self.geoip.geoip_lock_file = str(self.root/'update.lock')
        self.geoip.dbip_database_raw = str(self.root/'dbip.csv.gz')
        self.geoip.nftables_geoip_conf = str(self.root/'nftables.conf')

    def find_countries(self, config, key):
        self.assertEqual(key, 'country_code')
        if config == self.firewall:
            return [(['jp'], ['ipv4','input','filter','rule','10']),
                    (['us'], ['ipv6','input','filter','rule','20'])]
        self.assertEqual(config, self.policy)
        return [(['jp'], ['route','example','rule','30'])]

    def download_dbip(self, path, url):
        self.assertTrue(url.startswith('https://download.db-ip.com/free/dbip-country-lite-'))
        Path(path).write_bytes(self.dbip)

    def invoke(self):
        env, job = (self.source/CRON).read_text().splitlines()
        key, path = env.split('=', 1)
        self.assertEqual(key, 'PATH')
        guest = self.root/'guest'
        nft = guest/'usr/sbin/nft'
        nft.parent.mkdir(parents=True, exist_ok=True)
        nft.touch()
        nft.chmod(0o755)
        guest_path = os.pathsep.join(str(guest/entry.lstrip('/')) for entry in os.get_exec_path({'PATH': path}))
        self.assertEqual(shutil.which('nft', path=guest_path), str(nft))
        fields = shlex.split(job)
        self.assertEqual(fields[:8], ['30','4','*','*','1','root','sg','vyattacfg'])
        command = shlex.split(fields[8])
        self.assertEqual(command, ['/usr/libexec/vyos/geoip-update.py'])
        out = io.StringIO()
        with patch.object(sys, 'argv', [command[0]]), contextlib.redirect_stdout(out):
            try:
                runpy.run_path(str(self.source/UPDATER), run_name='__main__')
            except SystemExit as error:
                return error.code, out.getvalue()
        return 0, out.getvalue()

    def select_maxmind(self, edition='GeoLite2'):
        self.provider = {'provider': 'maxmind', 'maxmind_account_id': '2468',
                         'maxmind_license_key': 'fixture-secret'}
        if edition == 'GeoLite2':
            self.provider['maxmind_lite'] = {}

    def serve(self, payload, seen, *, location=None, failure=False):
        def https_open(handler, request):
            seen.append(request)
            if request.host == 'download.maxmind.com':
                return http_response(request, 302, location=location or self.redirect)
            if failure:
                raise URLError(request.full_url)
            return http_response(request, 200, body=payload)
        return patch.object(HTTPSHandler, 'https_open', https_open)

    def assert_sets(self, ipv4, ipv6):
        args, kwargs = self.render[-1]
        self.assertEqual(args[1], 'firewall/nftables-geoip-update.j2')
        self.assertEqual(args[2], {
            'firewall_sets': {'v4': {'GEOIP_CC_input_filter_10': [ipv4]},
                              'v6': {'GEOIP_CC6_input_filter_20': [ipv6]}},
            'policy_sets': {'v4': {'GEOIP_CC_route_example_30': [ipv4]}, 'v6': {}},
        })
        self.assertEqual(kwargs, {'group': 'vyattacfg', 'permission': 0o664})
        self.assertEqual(self.commands[-1], f'nft --file {self.geoip.nftables_geoip_conf}')

    def test_cron_refreshes_dbip_and_firewall_sets(self):
        self.assertEqual(self.invoke()[0], 0)
        ipv4, ipv6 = '198.51.100.0-198.51.100.255', '2001:db8::-2001:db8::f'
        self.assertEqual(self.geoip.db_return_ranges(['jp'], 4), [ipv4])
        self.assertEqual(self.geoip.db_return_ranges(['us'], 6), [ipv6])
        self.assert_sets(ipv4, ipv6)

    def test_maxmind_editions_follow_redirect_without_forwarding_auth(self):
        for edition in ('GeoLite2', 'GeoIP2'):
            with self.subTest(edition=edition):
                self.select_maxmind(edition)
                seen = []
                with self.serve(maxmind_zip(edition), seen):
                    self.assertEqual(self.invoke()[0], 0)
                initial, redirected = seen
                self.assertIn(f'/{edition}-Country-CSV/', initial.full_url)
                self.assertTrue(initial.get_header('Authorization').startswith('Basic '))
                self.assertEqual(redirected.full_url, self.redirect)
                self.assertIsNone(redirected.get_header('Authorization'))
                ipv4, ipv6 = '192.0.2.0/24', '2001:db8::/32'
                self.assertEqual(self.geoip.db_return_ranges(['jp'], 4), [ipv4])
                self.assertEqual(self.geoip.db_return_ranges(['us'], 6), [ipv6])
                self.assert_sets(ipv4, ipv6)

    def test_download_and_import_failures_keep_existing_ranges_and_rules(self):
        self.assertEqual(self.invoke()[0], 0)
        previous = Path(self.geoip.geoip_database_path).read_bytes()
        self.select_maxmind()
        cases = (
            (b'', None, True),
            (b'', 'http://downloads.example.test/country.zip', False),
            (b'invalid ZIP', None, False),
            (maxmind_zip(ipv6=''), None, False),
            (maxmind_zip(ipv6='2001:db8::/32,999\n'), None, False),
            (maxmind_zip(ipv6='192.0.2.0/24,2\n'), None, False),
        )
        for payload, location, failure in cases:
            with self.subTest(location=location, failure=failure, payload_size=len(payload)):
                seen = []
                with self.serve(payload, seen, location=location, failure=failure):
                    code, output = self.invoke()
                self.assertEqual(code, 1)
                for sensitive in ('fixture-secret', 'fixture-signed-url', '2468'):
                    self.assertNotIn(sensitive, output)
                self.assertEqual(Path(self.geoip.geoip_database_path).read_bytes(), previous)
                self.assertEqual(len(self.commands), 1)
                if location:
                    self.assertEqual(len(seen), 1)

    def test_runtime_manifest_matches_patch_and_final_image_gate_rejects_drift(self):
        manifest = PATCH_DIR/'runtime.json'
        self.assertEqual(set(json.loads(manifest.read_text())), set(INPUTS))
        self.assertEqual(self.receipt, apply(ROOT, 'geoip', self.source))
        enabled = 'etc/systemd/system/multi-user.target.wants/cron.service'
        unit = 'usr/lib/systemd/system/cron.service'

        def extract(command, **kwargs):
            destination = Path(command[command.index('-d')+1])
            self.assertEqual(set(command[-5:]), {*INPUTS, enabled, unit})
            for name, archive in INPUTS.items():
                target = destination/name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((self.source/archive).read_bytes())
                target.chmod((self.source/archive).stat().st_mode)
            service = destination/unit
            service.parent.mkdir(parents=True)
            service.touch()
            link = destination/enabled
            link.parent.mkdir(parents=True)
            link.symlink_to('/lib/systemd/system/cron.service')

        with patch('producer.geoip.subprocess.run', side_effect=extract):
            verify_runtime(self.root/'image.squashfs', self.root/'good', manifest)
            with (self.source/MODULE).open('a') as stream:
                stream.write('# unexpected payload\n')
            with self.assertRaisesRegex(ValueError, 'Unexpected GeoIP runtime file: .*geoip.py'):
                verify_runtime(self.root/'image.squashfs', self.root/'bad', manifest)
