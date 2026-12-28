"""native compile source/export recipe. Copyright (c) 2026 michibiki.io; MIT."""
from http.client import HTTPException
import json
from pathlib import Path
import shutil
import subprocess
import sys
from .source_selectors import files, tracked_source_files
from .native_stages import copy_selected, snapshot_files
from .sources import sha256
EXTRAS = {'native': ()}
ROOTS = {'native': ()}
SNAPSHOTS = {}
GIT_SOURCES = {'native': ()}

def export_material(stage, sources, packages, destination, architecture):
    material = destination / "material"
    from .ocaml_sources import retain
    ocaml = material / 'ocaml'
    ocaml.mkdir()
    records, components = retain(Path('/opt/opam'), ocaml / 'sources.tar.gz', Path('/build-private/ocaml-export'), files)
    copy_selected(files(Path('/build-private/ocaml-export')), ocaml / 'notices')
    (ocaml / 'receipt.json').write_text(json.dumps({'records': records, 'components': components}, default=str) + '\n')


def prepare(jobs, sources, architecture):
    from native.security_native import prepare_frr
    for job in jobs:
        if job.get('source_origin') == 'debian-security':
            from .debian_sources import acquire, descriptor, unpack
            source_lock = json.loads(Path('/src/source-lock.json').read_text())
            lock = source_lock['dropbear']
            source = (job['name'], lock['version'])
            subprocess.run(['apt-get', '-o', 'APT::Update::Error-Mode=any', 'update'], check=True)
            originals = acquire([source], sources.parent/'native-debian-inputs')[source]
            if sha256(descriptor(originals, *source)) != lock['descriptor_sha256']:
                raise ValueError('Native Dropbear source does not match the Debian Security lock')
            destination = sources/job['source']
            destination.parent.mkdir(parents=True)
            unpack(originals, *source, destination)
            patch = sources/job['stream_patch']
            if patch.is_symlink() or not patch.is_file() or sha256(patch) != lock['stream_pam_patch_sha256']:
                raise ValueError('Native Dropbear PAM patch does not match the authenticated Stream input')
            subprocess.run(['patch', '--dry-run', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                           cwd=destination, check=True)
            series = destination/'debian/patches/series'
            shutil.copyfile(patch, series.parent/patch.name)
            with series.open('a') as order:
                order.write(patch.name+'\n')
        if job.get('recipe') == 'frr':
            prepare_frr(Path('/src'), sources/job['source'])

    default=sources/'vyos-1x/vyos-1x/data/config.boot.default'
    if default.is_file():
        console='ttyAMA0' if architecture=='arm64' else 'ttyS0'
        default.write_text('// Modified by michibiki-io for Shirube OS on 2026-11-08.\ninterfaces {\n ethernet eth0 { address dhcp }\n loopback lo {}\n}\nsystem {\n host-name shirube-os\n console { device '+console+' { speed 115200 } }\n}\n')
    from producer.ocaml_sources import prepare_menhir_source, seed_download_cache
    opam_cache = Path('/opt/opam/download-cache')
    cached=seed_download_cache(Path('/public-inputs/opam-download-cache'),opam_cache)
    if cached:print('OCAML INPUT CACHE: '+str(cached)+' verified public sources',flush=True)
    if any(job.get('recipe') == 'vyos-1x' for job in jobs):
        menhir = json.loads(Path('/src/source-lock.json').read_text())['menhir_source']
        try:
            prepare_menhir_source(opam_cache, menhir)
        except (HTTPException, OSError, ValueError) as error:
            print(f"OCAML MENHIR SOURCE: preparation failed for {menhir['version']}: "
                  f"{type(error).__name__}: {error}",
                  file=sys.stderr, flush=True)
            raise
        print(f"OCAML MENHIR SOURCE: verified {menhir['version']}", flush=True)


def receipt(job, output, exported):
    if job.get('source_origin') == 'debian-security':
        lock = json.loads(Path('/src/source-lock.json').read_text())
        identity = lock['dropbear']
        report = {
            'snapshot': lock['debian_security_snapshot'],
            'source': job['name'],
            'version': identity['version'],
            'descriptor_sha256': identity['descriptor_sha256'],
            'stream_archive_sha256': lock['stream']['sha256'],
            'stream_pam_patch_sha256': identity['stream_pam_patch_sha256'],
        }
        pam_patch = output/'source/debian/patches'/Path(job['stream_patch']).name
        if sha256(pam_patch) != identity['stream_pam_patch_sha256']:
            raise ValueError('Native Dropbear PAM build patch differs')
        shutil.copyfile(pam_patch, exported/'dropbear-pam.patch')
        (exported/'debian-security-source.json').write_text(json.dumps(report, indent=2)+'\n')
    receipts = {
        'frr': {'frr': 'security-patches.json'},
        'vyos-1x': {'update-check': 'security-patches.json', 'geoip': 'geoip-patches.json'},
    }
    for component, name in receipts.get(job.get('recipe'), {}).items():
        receipt = output/'source/shirube-corresponding-inputs'/f'security-{component}'/'receipt.json'
        if not receipt.is_file():
            raise ValueError(f'Missing package security patch receipt for {component}')
        shutil.copy2(receipt, exported/name)
