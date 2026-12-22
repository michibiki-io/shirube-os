import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from producer import boot_media, iso_checksums


EFI_OPTIONS = ('-e', 'boot/grub/efi.img', '-no-emul-boot',
               '-isohybrid-gpt-basdat', '-isohybrid-apm-hfsplus')
BIOS_OPTIONS = ('-no-emul-boot', '-boot-load-size', '4', '-boot-info-table',
                '-b', 'boot/grub/grub_eltorito', '-eltorito-alt-boot')
BASE_OPTIONS = ('-quiet', '-R', '-r', '-J', '-joliet-long', '-l', '-cache-inodes',
                '-iso-level', '3', '--modification-date=2026031800000000')


@unittest.skipUnless(shutil.which('xorriso'), 'xorriso required for ISO serialization')
class ISOChecksumsTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.binary = self.work / 'binary'
        boot_directory = self.binary / 'boot/grub'
        boot_directory.mkdir(parents=True)
        (boot_directory / 'efi.img').write_bytes(bytes(16 * 1024))
        self.boot = boot_directory / 'grub_eltorito'
        self.payload = self.binary / 'live/filesystem.squashfs'
        self.payload.parent.mkdir()
        self.payload.write_bytes(b'fixture squashfs')
        self.manifest = self.binary / 'sha256sum.txt'
        self.image = self.work / 'image.iso'

    def write_manifest(self):
        files = sorted(path for path in self.binary.rglob('*') if path.is_file())
        paths = ['./' + str(path.relative_to(self.binary)) for path in files]
        self.manifest.write_bytes(subprocess.check_output(['sha256sum', *paths], cwd=self.binary))

    def build(self, *, bios=False, finalize=False):
        options = BASE_OPTIONS + (BIOS_OPTIONS if bios else ()) + EFI_OPTIONS
        if not finalize:
            subprocess.run(['xorriso', '-as', 'mkisofs', *options, '-o', self.image.name, 'binary'],
                           cwd=self.work, check=True)
            return

        helper = self.work / 'usr/lib/live/build/binary_iso'
        helper.parent.mkdir(parents=True)
        source = '#!/bin/sh\nset -e\n' + iso_checksums.SERIALIZE + 'sh binary.sh\n'
        helper.write_text(source)
        with patch.object(iso_checksums, 'BINARY_ISO_SHA256', hashlib.sha256(source.encode()).hexdigest()), \
                patch.object(iso_checksums.subprocess, 'check_output', return_value=str(helper)):
            iso_checksums.configure_bios_manifest()
        subprocess.run(['sh', str(helper)], cwd=self.work, check=True, env={
            **os.environ,
            'IMAGE': self.image.name,
            'XORRISO_OPTIONS': ' '.join(options),
            'LB_BOOTLOADER_BIOS': 'grub-pc' if bios else '',
        })

    def test_bios_checksum_covers_serialized_grub_with_uefi_present(self):
        self.boot.write_bytes(bytes(8192))
        self.write_manifest()
        original = self.manifest.read_bytes().splitlines()
        timestamp = self.manifest.stat().st_mtime_ns

        self.build(bios=True)
        with self.assertRaisesRegex(ValueError, 'Internal SHA-256 verification failed'):
            iso_checksums.verify(self.image, 'amd64')
        self.image.unlink()

        self.build(bios=True, finalize=True)
        iso_checksums.verify(self.image, 'amd64')
        self.assertEqual(boot_media.inspect(self.image, 'amd64'), ['BIOS', 'UEFI'])
        updated = self.manifest.read_bytes().splitlines()
        self.assertEqual([entry[64:] for entry in updated], [entry[64:] for entry in original])
        changed = [entry[64:] for entry, previous in zip(updated, original) if entry != previous]
        self.assertEqual(changed, [b'  ./boot/grub/grub_eltorito'])
        self.assertEqual(self.manifest.stat().st_mtime_ns, timestamp)
        self.assertEqual(self.boot.read_bytes(), bytes(8192))

    def test_efi_only_manifest_needs_no_rewrite(self):
        self.write_manifest()
        self.build()
        iso_checksums.verify(self.image, 'arm64')
        self.assertEqual(boot_media.inspect(self.image, 'arm64'), ['UEFI'])

    def test_rejects_missing_manifest_missing_file_and_mismatch(self):
        original = self.payload.read_bytes()
        self.write_manifest()
        for condition in ('missing manifest', 'missing file', 'mismatch'):
            with self.subTest(condition=condition):
                message = 'Internal SHA-256 verification failed'
                if condition == 'missing manifest':
                    saved = self.manifest.read_bytes()
                    self.manifest.unlink()
                    message = 'Missing sha256sum.txt'
                elif condition == 'missing file':
                    self.payload.unlink()
                else:
                    self.payload.write_bytes(b'altered fixture squashfs')
                self.build()
                with self.assertRaisesRegex(ValueError, message):
                    iso_checksums.verify(self.image, 'arm64')
                self.image.unlink()
                self.payload.write_bytes(original)
                if condition == 'missing manifest':
                    self.manifest.write_bytes(saved)

    def test_rejects_bios_image_without_grub_checksum(self):
        self.write_manifest()
        self.boot.write_bytes(bytes(8192))
        self.build(bios=True)
        with self.assertRaisesRegex(ValueError, 'Expected one BIOS GRUB checksum'):
            iso_checksums.verify(self.image, 'amd64')
