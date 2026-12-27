"""Kernel ABI gates and exact effective kernel patch replay."""
from contextlib import ExitStack, nullcontext
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ABI = {'kernel_release': '6.6.166-vyos', 'package_version': '6.6.166-1'}
NATIVE = ROOT / 'containers/native'
SERIES = ROOT / 'patches/kernel/linux-6.6.166'


def load_native(filename):
    loader = importlib.machinery.SourceFileLoader(filename, str(NATIVE / filename))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(filename, loader))
    loader.exec_module(module)
    return module


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class KernelABI(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.work = Path(workspace.name)
        self.image = load_native('image.py')

    def test_shell_checks_real_makefile_version_and_consistent_labels(self):
        script = (NATIVE / 'package_kernel.sh').read_text().split('# @COMMON@')[0]
        (self.work / 'Makefile').write_text('kernelversion:\n\t@echo 6.6.166\n')
        env = {**os.environ, 'SHIRUBE_KERNEL_VERSION':'6.6.166',
               'SHIRUBE_KERNEL_RELEASE':'6.6.166-vyos', 'SHIRUBE_KERNEL_PACKAGE_VERSION':'6.6.166-1'}
        def run(overrides):
            return subprocess.run(['bash', '-euc', script+'\ncheck_kernel_version'], cwd=self.work,
                                  env={**env, **overrides}, capture_output=True).returncode
        self.assertEqual(run({}), 0)
        self.assertNotEqual(run({'SHIRUBE_KERNEL_PACKAGE_VERSION':'6.6.128-1'}), 0)
        self.assertNotEqual(run({'SHIRUBE_KERNEL_RELEASE':'6.6.128-vyos'}), 0)
        (self.work / 'Makefile').write_text('kernelversion:\n\t@echo 6.6.128\n')
        self.assertNotEqual(run({}), 0)

    def test_image_defaults_and_grub_pair(self):
        defaults = self.work / 'defaults.toml'
        defaults.write_text('kernel_version = "6.6.128"\nkernel_flavor = "vyos"\n')
        self.image.configure_kernel_abi(defaults,'6.6.166')
        self.assertEqual(defaults.read_text(), 'kernel_version = "6.6.166"\nkernel_flavor = "vyos"\n')
        with self.assertRaises(ValueError):
            self.image.configure_kernel_abi(defaults,'6.6.166')
        grub = self.work / 'boot/grub/grub.cfg'
        grub.parent.mkdir(parents=True)
        grub.write_text('linux /live/vmlinuz-6.6.166-vyos console=ttyS0\ninitrd /live/initrd.img-6.6.166-vyos\n')
        self.image.verify_live_grub(self.work,ABI['kernel_release'])
        grub.write_text(grub.read_text().replace('initrd.img-6.6.166','initrd.img-6.6.128'))
        with self.assertRaisesRegex(ValueError,'wrong kernel ABI'):
            self.image.verify_live_grub(self.work,ABI['kernel_release'])

    def test_assemble_uses_kernel_abi_not_apt_release_in_live_hooks_and_paths(self):
        version='v2026.03.15'
        for arch in ('amd64','arm64'):
            with self.subTest(arch=arch), ExitStack() as stack:
                root=self.work/arch
                sources=root/'sources'
                builder=sources/'vyos-build/vyos-build'
                for name,contents in {
                    'data/defaults.toml':'kernel_version = "6.6.128"\nkernel_flavor = "vyos"\n',
                    'data/build-flavors/generic.toml':'packages = []\n',
                    f'data/architectures/{arch}.toml':'packages = []\n',
                    'data/live-build-config/bootloaders/grub-pc/grub.cfg':'LINUX_LIVE\n',
                    'data/live-build-config/hooks/live/40-init-geoip-database.chroot':'',
                    'data/live-build-config/hooks/live/92-strip-symbols.chroot':'',
                    'data/live-build-config/rootfs/excludes':'usr/share/doc/*/!(copyright*|README*)\n',
                    'scripts/image-build/build-vyos-image':'#!/bin/sh\n',
                }.items():
                    target=builder/name
                    target.parent.mkdir(parents=True,exist_ok=True)
                    target.write_text(contents)
                (sources/'vyos-1x/vyos-1x').mkdir(parents=True)
                packages=root/'packages';packages.mkdir()
                (packages/f'vyos-1x_1_{arch}.deb').touch()
                prepared=root/'prepared';(prepared/'signing').mkdir(parents=True)
                (prepared/'signing/cert.der').write_bytes(b'fixture cert')
                output=root/'output';output.mkdir()
                public=root/'public.asc';public.write_text('fixture key')
                release=ABI['kernel_release']
                extracted=[]
                signed=[]

                def command(*args,**kwargs):
                    if args[0]=='gpg':
                        signed.append((args[-2],args[-1]))
                    if args[0]=='xorriso':
                        member,path=args[-2:]
                        extracted.append(member)
                        qualifier=f':{arch}' if arch=='arm64' else ''
                        Path(path).write_text(f'linux-image-{release}{qualifier} {ABI["package_version"]}\n'
                                              f'open-vm-tools{qualifier} 2:12.2.0-1+deb12u4\n'
                                              if member.endswith('filesystem.packages') else 'fixture')
                    elif args[0]=='mcopy':
                        Path(args[-1]).write_bytes(b'fixture')

                def build(_path,source,actual_arch,actual_version,*args):
                    self.assertEqual((actual_arch,actual_version),(arch,version))
                    hooks=source/'data/live-build-config/hooks/live'
                    chroot_hook=hooks/'099-shirube.chroot'
                    grub_hook=hooks/'100-shirube.binary'
                    self.assertIn(f'depmod -a {release}',chroot_hook.read_text().splitlines())
                    subprocess.run(['sh','-n',str(chroot_hook)],check=True)
                    grub_text=grub_hook.read_text()
                    self.assertIn(f'verify_live_grub(Path.cwd(),{release!r})',grub_text.splitlines())
                    compile(grub_text,str(grub_hook),'exec')
                    (source/'build').mkdir()
                    (source/'build'/f'vyos-{version[1:]}-generic-{arch}.iso').touch()

                original_copy=shutil.copy2
                def copy(source,destination,*args,**kwargs):
                    if source=='/src/guest/factory_prepare.py':
                        source=ROOT/'guest/factory_prepare.py'
                    return original_copy(source,destination,*args,**kwargs)

                def map_path(value):
                    value=Path(value)
                    if str(value)=='/src/source-lock.json':
                        return ROOT/'source-lock.json'
                    return root/str(value).lstrip('/') if value.is_absolute() and not value.is_relative_to(root) else value

                def verify_candidate(candidate, architecture):
                    self.assertTrue(candidate.is_file())
                    self.assertEqual(architecture, arch)
                    self.assertEqual(list(output.iterdir()), [])

                for name in ('producer.debootstrap.configure_retry','producer.livebuild_sources.configure_sources',
                             'producer.geoip.replace_hook','producer.strip_policy.preserve_runtime_bindings',
                             'producer.boot_media.inspect'):
                    stack.enter_context(patch(name))
                verify_geoip = stack.enter_context(patch('producer.geoip.verify_runtime'))
                stack.enter_context(patch('producer.signing.build_keys',return_value=nullcontext({
                    'repository_home':root,'repository_public_key':public,'repository_fingerprint':'fixture'})))
                stack.enter_context(patch.dict(sys.modules,{'repo_metadata':SimpleNamespace(
                    mapuser_compatibility=lambda _path:None)}))
                stack.enter_context(patch.object(sys,'path',list(sys.path)))
                stack.enter_context(patch.object(shutil,'copy2',side_effect=copy))
                for name,options in {
                    'Path':{'side_effect':map_path},'generate':{'return_value':root/'templates'},
                    'configure_bios_manifest':{},'verify_iso_checksums':{'side_effect':verify_candidate},
                    'live_kernel_image':{},'audit':{'return_value':{'signed_modules_verified':1}},
                    'run':{'side_effect':command},'run_image_builder':{'side_effect':build},
                    'check_pe':{},'check_kernel':{},
                }.items():
                    stack.enter_context(patch.object(self.image,name,**options))
                stack.enter_context(patch.object(self.image.http.server,'ThreadingHTTPServer'))
                stack.enter_context(patch.object(self.image.threading,'Thread'))
                result=self.image.assemble(sources,packages,arch,version,output,prepared=prepared)
                if arch=='amd64':
                    self.image.configure_bios_manifest.assert_called_once()
                else:
                    self.image.configure_bios_manifest.assert_not_called()
                self.image.verify_iso_checksums.assert_called_once_with(
                    root/'iso-work/vyos-build/build'/f'vyos-{version[1:]}-generic-{arch}.iso',arch)
                apt_release=root/'iso-work/repo/dists/circinus/Release'
                self.assertEqual(signed,[(str(apt_release)+'.gpg',str(apt_release)),
                                         (str(apt_release.parent/'InRelease'),str(apt_release))])
                self.assertEqual(extracted,['/boot/grub/efi.img',f'/live/vmlinuz-{release}',
                                           f'/live/initrd.img-{release}','/live/filesystem.packages',
                                           '/live/filesystem.squashfs'])
                verify = root/'iso-work/verify'
                verify_geoip.assert_called_once_with(
                    verify/'filesystem.squashfs', verify/'geoip-root',
                    root/'src/vyos-patches/security/geoip/runtime.json')
                self.assertIn(f'linux-image-{release}',result['packages'])

    @unittest.skipUnless(shutil.which('dpkg-deb'),'dpkg-deb required')
    def test_iso_kernel_package_metadata_not_just_filename(self):
        debs = self.work / 'debs'
        debs.mkdir()
        root = self.work / 'root'
        (root / 'DEBIAN').mkdir(parents=True)
        control = root / 'DEBIAN/control'
        artifact = debs / 'linux-image-6.6.166-vyos_6.6.166-1_amd64.deb'
        def deb(version):
            control.write_text('Package: linux-image-6.6.166-vyos\nVersion: '+version+
                               '\nArchitecture: amd64\nMaintainer: Fixture <fixture@example.invalid>\nDescription: Test\n')
            subprocess.run(['dpkg-deb','--root-owner-group','-b',str(root),str(artifact)],
                           check=True, capture_output=True)
        deb('6.6.166-1')
        self.assertEqual(self.image.live_kernel_image(debs,'amd64',ABI),artifact)
        deb('6.6.128-1')
        with self.assertRaisesRegex(ValueError,'Wrong kernel package ABI'):
            self.image.live_kernel_image(debs,'amd64',ABI)

    def test_module_vermagic_rejects_old_release_and_missing_modversions(self):
        sign=load_native('sign-modules.py.in')
        module=self.work / 'foo.ko'
        with patch.object(sign.subprocess,'check_output',return_value='6.6.166-vyos SMP modversions '):
            sign.verify_vermagic(module,ABI['kernel_release'])
        for bad in ('6.6.128-vyos SMP modversions', '6.6.166-vyos SMP', ''):
            with patch.object(sign.subprocess,'check_output',return_value=bad):
                with self.assertRaisesRegex(ValueError,'Module vermagic'):
                    sign.verify_vermagic(module,ABI['kernel_release'])

    @unittest.skipUnless(os.environ.get('SHIRUBE_TEST_KERNEL_TAR'),
                         'optional exact kernel.org source for selected-file replay')
    def test_effective_patch_series_on_exact_upstream_tar(self):
        source = self.work / 'source'
        source.mkdir()
        archive = Path(os.environ['SHIRUBE_TEST_KERNEL_TAR'])
        lock=json.loads((ROOT / 'source-lock.json').read_text())['kernel']
        self.assertEqual(sha(archive), lock['sha256'])
        files={line.split()[1] for line in (SERIES / 'effective-files.sha256').read_text().splitlines()}
        remaining=set(files)
        with tarfile.open(archive,mode='r|*') as tar:
            for member in tar:
                name=member.name.removeprefix(lock['source_root']+'/')
                if name not in remaining:
                    continue
                self.assertTrue(member.isfile())
                target=source / name
                target.parent.mkdir(exist_ok=True,parents=True)
                target.write_bytes(tar.extractfile(member).read())
                remaining.remove(name)
        self.assertFalse(remaining)
        stream = self.work / 'stream'
        stream.mkdir()
        with tarfile.open(ROOT / 'tests/fixtures/security/kernel-original.tar.gz') as tar:
            for member in tar.getmembers():
                if member.isfile() and member.name.startswith('stream-patches/'):
                    (stream / Path(member.name).name).write_bytes(tar.extractfile(member).read())
        script = (NATIVE / 'package_kernel.sh').read_text().split('# @COMMON@')[0]
        script = script.replace('/kernel-patches/linux-6.6.166',str(SERIES))
        def run(directory):
            return subprocess.run(['bash','-euo','pipefail','-c',script+'\napply_kernel_patches "$@"',
                                   'bash',str(stream),str(self.work/'state'),str(self.work/'local')],
                                  cwd=directory,capture_output=True,text=True)
        copy=self.work/'good'
        shutil.copytree(source,copy)
        result=run(copy)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('upstream-equivalent v4-0001-',(self.work/'state').read_text())
        perf=Path('tools/perf/util/jitdump.c')
        original=(source/perf).read_bytes()
        old_header=b'#include <string.h>\n'
        self.assertEqual(original.count(old_header),1)
        self.assertEqual((copy/perf).read_bytes(),
                         original.replace(old_header,b'#include <linux/string.h>\n'))
        self.assertIn('applied-shirube 0002-perf-jitdump-use-tools-string-header.patch',
                      (self.work/'state').read_text())
        # Unrelated contents are still checked when the one-line patch applies.
        changed_perf=self.work/'changed-perf'
        shutil.copytree(source,changed_perf)
        (changed_perf/perf).write_bytes(original+b'\n')
        failed=run(changed_perf)
        self.assertNotEqual(failed.returncode,0)
        self.assertIn('tools/perf/util/jitdump.c: FAILED',failed.stdout)
        # Reject a modified effective source file even if every patch still applies.
        unexpected=self.work/'unexpected'
        shutil.copytree(source,unexpected)
        target=source/'net/ipv4/ip_fragment.c'
        target.write_bytes(target.read_bytes()+b'\n')
        failed=run(source)
        self.assertNotEqual(failed.returncode,0)
        self.assertIn('net/ipv4/ip_fragment.c: FAILED', failed.stdout)
        (stream / 'unknown.patch').touch()
        self.assertNotEqual(run(unexpected).returncode,0)
