"""Keep live-build's internal SHA-256 manifest valid after ISO serialization."""
import hashlib
from pathlib import Path
import subprocess
import tempfile


# Debian Bookworm live-build 20230502, scripts/build/binary_iso (not vendored).
BINARY_ISO_SHA256 = '59656170991d6dc6e306025572e9d28a3f07ff096ad481515aa10bf6376903b6'
SERIALIZE = '''cat > binary.sh << EOF
#!/bin/sh
xorriso -as mkisofs ${XORRISO_OPTIONS} -o ${IMAGE} binary
EOF
'''
FINALIZE = r'''cat > binary.sh << EOF
#!/bin/sh
set -e
serialize_iso () {
	xorriso -as mkisofs ${XORRISO_OPTIONS} -o ${IMAGE} binary
}
serialize_iso
EOF

if [ "${LB_BOOTLOADER_BIOS}" = "grub-pc" ]; then
	cat >> binary.sh << EOF
	image="${IMAGE}"
EOF
	cat >> binary.sh << 'SHIRUBE_CHECKSUM_EOF'
# The boot info table is written by xorriso, so hash the serialized boot image.
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' 0
manifest=binary/sha256sum.txt
entry='^[0-9a-f]{64}(  \./boot/grub/grub_eltorito)$'
if [ "$(grep -Ec "$entry" "$manifest")" != 1 ]; then
	echo 'Expected one BIOS GRUB entry in sha256sum.txt' >&2
	exit 1
fi
xorriso -report_about WARNING -osirrox on -indev "$image" \
	-extract /boot/grub/grub_eltorito "$scratch/grub_eltorito"
checksum=$(sha256sum "$scratch/grub_eltorito")
sed -E "s|$entry|${checksum%% *}\\1|" "$manifest" > "$scratch/sha256sum.txt"

# Preserve the size, inode and timestamp of the manifest for the second layout.
touch -r "$manifest" "$scratch/sha256sum.txt"
cat "$scratch/sha256sum.txt" > "$manifest"
touch -r "$scratch/sha256sum.txt" "$manifest"
rm "$image"
serialize_iso
SHIRUBE_CHECKSUM_EOF
fi
'''


def configure_bios_manifest():
    """Customize the pinned helper in the disposable amd64 ISO builder."""
    files = subprocess.check_output(['dpkg-query', '--listfiles', 'live-build'], text=True)
    candidates = [Path(line) for line in files.splitlines()
                  if line.endswith('/live/build/binary_iso')]
    if len(candidates) != 1 or not candidates[0].is_absolute():
        raise ValueError('Missing or ambiguous live-build binary_iso implementation')
    path = candidates[0]
    original = path.read_bytes()
    source = original.decode('utf-8')
    if hashlib.sha256(original).hexdigest() != BINARY_ISO_SHA256 or source.count(SERIALIZE) != 1:
        raise ValueError('Unexpected or already modified live-build binary_iso implementation')
    path.write_text(source.replace(SERIALIZE, FINALIZE), encoding='utf-8')


def verify(iso, architecture):
    """Check all manifest entries against the archived ISO files, like the installer."""
    iso = Path(iso).resolve()
    with tempfile.TemporaryDirectory(prefix='iso-checksums-', dir=iso.parent) as directory:
        extracted = Path(directory) / 'media'
        subprocess.run(['xorriso', '-report_about', 'WARNING', '-osirrox', 'on',
                        '-indev', str(iso), '-extract', '/', str(extracted)], check=True)
        manifest = extracted / 'sha256sum.txt'
        if not manifest.is_file():
            raise ValueError(f'Missing sha256sum.txt in {iso.name}')
        if architecture == 'amd64':
            entries = manifest.read_bytes().splitlines()
            if sum(entry[64:] == b'  ./boot/grub/grub_eltorito' for entry in entries) != 1:
                raise ValueError(f'Expected one BIOS GRUB checksum in {iso.name}')
        try:
            subprocess.run(['sha256sum', '--check', '--quiet', '--strict', manifest.name],
                           cwd=extracted, check=True)
        except subprocess.CalledProcessError as error:
            raise ValueError(f'Internal SHA-256 verification failed in {iso.name}') from error
