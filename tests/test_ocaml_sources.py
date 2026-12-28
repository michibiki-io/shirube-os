"""Source retention checks; fixtures do not establish component license clearance."""
from contextlib import redirect_stderr
import hashlib
from http.client import IncompleteRead
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from containers import native
from containers.native import security_native
from producer.collect import files
from producer.compile_native import prepare
from producer.ocaml_sources import prepare_menhir_source, retain, seed_download_cache


class OcamlSourceTests(unittest.TestCase):
    @staticmethod
    def menhir_lock(content):
        return {'version': '20260209', 'sha512': hashlib.sha512(content).hexdigest(),
                'md5': hashlib.md5(content).hexdigest()}

    def test_menhir_cold_fetch_and_warm_cache(self):
        payload = b'original source archive'
        lock = self.menhir_lock(payload)
        relative = f"sha512/{lock['sha512'][:2]}/{lock['sha512']}"
        with tempfile.TemporaryDirectory() as tmp, patch('producer.ocaml_sources.download') as fetch:
            cache = Path(tmp)
            target = cache / relative

            def download_fixture(url, archive):
                self.assertEqual(url, 'https://opam.ocaml.org/cache/' + relative)
                self.assertFalse(target.exists())
                archive.write_bytes(payload)

            fetch.side_effect = download_fixture
            self.assertEqual(prepare_menhir_source(cache, lock), target)
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(prepare_menhir_source(cache, lock), target)
            with self.assertRaisesRegex(ValueError, 'md5 checksum mismatch'):
                prepare_menhir_source(cache, {**lock, 'md5': '0'*32})
            target.write_bytes(b'corrupt')
            with self.assertRaisesRegex(ValueError, 'sha512 checksum mismatch'):
                prepare_menhir_source(cache, lock)
            fetch.assert_called_once()

    def test_menhir_fetch_and_integrity_failures_do_not_publish(self):
        content = b'original source archive'
        lock = self.menhir_lock(content)
        relative = f"sha512/{lock['sha512'][:2]}/{lock['sha512']}"
        cases = (
            (lock, b'<html>Busy</html>', None, ValueError, 'sha512 checksum mismatch'),
            ({**lock, 'md5': '0'*32}, content, None, ValueError, 'md5 checksum mismatch'),
            (lock, b'partial', OSError('connection dropped'), OSError, 'connection dropped'),
            (lock, b'partial', IncompleteRead(b'partial'), IncompleteRead, 'IncompleteRead'),
        )
        for manifest, payload, error, error_type, message in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as tmp:
                cache = Path(tmp)

                def failed_fetch(_, archive):
                    archive.write_bytes(payload)
                    if error:
                        raise error

                with patch('producer.ocaml_sources.download', side_effect=failed_fetch):
                    with self.assertRaisesRegex(error_type, message):
                        prepare_menhir_source(cache, manifest)
                self.assertEqual(list((cache/relative).parent.iterdir()), [])

    def test_native_prepare_labels_incomplete_menhir_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            lock = base/'src/source-lock.json'
            lock.parent.mkdir()
            lock.write_text(json.dumps({'menhir_source': self.menhir_lock(b'source')}))
            stderr = io.StringIO()

            def download_interrupted(url, archive):
                archive.write_bytes(b'partial source')
                raise IncompleteRead(b'partial source')

            with (
                patch.dict(sys.modules, {'native': native, 'native.security_native': security_native}),
                patch('producer.compile_native.Path', side_effect=lambda path: base/path.lstrip('/')),
                patch('producer.ocaml_sources.download', side_effect=download_interrupted),
                redirect_stderr(stderr),
            ):
                with self.assertRaises(IncompleteRead):
                    prepare([{'recipe': 'vyos-1x'}], base/'sources', 'amd64')
            self.assertIn('OCAML MENHIR SOURCE: preparation failed for 20260209: IncompleteRead',
                          stderr.getvalue())
            cache = base/'opt/opam/download-cache'
            self.assertFalse(any(path.is_file() for path in cache.rglob('*')))

    @unittest.skipUnless(shutil.which('opam'), 'opam client required')
    def test_opam_consumes_sha512_entry_with_md5_first_and_network_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repository = base/'repository'
            package = repository/'packages/menhir/menhir.20260209'
            package.mkdir(parents=True)
            (repository/'repo').write_text('opam-version: "2.0"\n')
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode='w:gz') as archive:
                content = b'synthetic Menhir input'
                member = tarfile.TarInfo('menhir-20260209/fixture.txt')
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
            payload = output.getvalue()
            lock = self.menhir_lock(payload)
            (package/'opam').write_text(
                'opam-version: "2.0"\nsynopsis: "Fixture"\n'
                'url { src: "https://upstream.invalid/menhir.tar.gz"\n'
                f'checksum: ["md5={lock["md5"]}" "sha512={lock["sha512"]}"] }}\n'
            )
            opam_root = base/'opam'
            env = {**os.environ, 'OPAMFETCH': '/bin/false', 'OPAMNOSELFUPGRADE': '1',
                   'OPAMROOTISOK': '1'}

            def opam(command, *args):
                return subprocess.run(['opam', command, f'--root={opam_root}', *args],
                                      env=env, cwd=base, capture_output=True, text=True, timeout=20)

            for arguments in (('init', '--bare', '--no-setup', '--disable-sandboxing', '-y',
                               'fixture', str(repository)), ('switch', 'create', 'fixture', '--empty', '-y')):
                result = opam(*arguments)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = opam('source', '--dir=missing', 'menhir.20260209')
            self.assertNotEqual(result.returncode, 0)
            with patch('producer.ocaml_sources.download', side_effect=lambda url, path: path.write_bytes(payload)):
                prepare_menhir_source(opam_root/'download-cache', lock)
            result = opam('source', '--dir=from-cache', 'menhir.20260209')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((base/'from-cache/fixture.txt').read_bytes(), content)

    def test_public_source_cache_checks_content_and_excludes_git_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary);root,_,archive=self.fixture(base);destination=base/'private-cache'
            self.assertEqual(seed_download_cache(root/'download-cache',destination),1)
            target=destination/archive.relative_to(root/'download-cache')
            self.assertEqual(target.read_bytes(),archive.read_bytes())
            self.assertFalse((destination/'git').exists())
            original=archive.read_bytes();archive.write_bytes(b'changed source archive')
            with self.assertRaisesRegex(ValueError,'cache checksum mismatch'):
                seed_download_cache(root/'download-cache',destination)
            self.assertEqual(target.read_bytes(),original)
            archive.write_bytes(original);target.write_bytes(b'changed private cache')
            with self.assertRaisesRegex(ValueError,'Existing OCaml'):
                seed_download_cache(root/'download-cache',destination)

    def test_source_cache_rejects_links_and_wrong_content_addresses(self):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary);cache=base/'cache';directory=cache/'sha512/ab';directory.mkdir(parents=True)
            source=base/'source';source.write_bytes(b'source fixture')
            target=directory/('ab'*64);target.symlink_to(source)
            with self.assertRaisesRegex(ValueError,'links'):
                seed_download_cache(cache,base/'output')
            target.unlink();target.write_bytes(b'changed bytes')
            with self.assertRaisesRegex(ValueError,'checksum mismatch'):
                seed_download_cache(cache,base/'output')
            self.assertEqual(seed_download_cache(base/'missing',base/'output'),0)

    def fixture(self,base):
        root=base/'opam';switch=root/'4.14.2/.opam-switch'
        for name in ['base-unix.base','vyos1x-config.0.3']:
            metadata=switch/'packages'/name;metadata.mkdir(parents=True)
            (metadata/'opam').write_text('opam-version: "2.0"\n')
        source=switch/'sources/vyos1x-config';source.mkdir(parents=True)
        (source/'LICENSE').write_text('fixture upstream license')
        (source/'config.ml').write_text('fixture source')
        content=b'original source fixture';digest=hashlib.sha256(content).hexdigest()
        archive=root/'download-cache/sha256'/digest[:2]/digest;archive.parent.mkdir(parents=True)
        archive.write_bytes(content)
        history=root/'download-cache/git/objects';history.mkdir(parents=True)
        (history/'fixture').write_bytes(b'not a source archive')
        return root,source,archive

    @patch('producer.ocaml_sources.subprocess.check_output',return_value='base-unix base\nvyos1x-config 0.3\n')
    def test_configuration_library_sources_notices_and_original_inputs_are_bound(self,_):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary);root,source,archive=self.fixture(base)
            menhir = b'Menhir source fixture'
            lock = self.menhir_lock(menhir)
            with patch('producer.ocaml_sources.download', side_effect=lambda url, path: path.write_bytes(menhir)):
                prepared = prepare_menhir_source(root/'download-cache', lock)
            records,components=retain(root,base/'source.tar.gz',base/'work',files)
            self.assertEqual([c['name'] for c in components],['opam:vyos1x-config'])
            self.assertTrue(components[0]['sources']);self.assertTrue(components[0]['license_files'])
            self.assertTrue(any(r['member'].endswith(archive.name) for r in records['sources']))
            self.assertIn('opam/download-cache/'+prepared.relative_to(root/'download-cache').as_posix(),
                          [record['member'] for record in records['sources']])
            self.assertFalse(any('/git/' in r['member'] for group in records.values() for r in group))
            self.assertEqual(len(records['build_inputs']),3)

    @patch('producer.ocaml_sources.subprocess.check_output',return_value='base-unix base\nvyos1x-config 0.3\n')
    def test_changed_original_archive_or_missing_notice_stops_source_export(self,_):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary);root,source,archive=self.fixture(base)
            original=archive.read_bytes();archive.write_bytes(b'changed original input')
            with self.assertRaisesRegex(ValueError,'Corrupt original'):
                retain(root,base/'changed.tar.gz',base/'changed',files)
            archive.write_bytes(original);(source/'LICENSE').unlink()
            with self.assertRaisesRegex(ValueError,'legal notice missing'):
                retain(root,base/'missing.tar.gz',base/'missing',files)
