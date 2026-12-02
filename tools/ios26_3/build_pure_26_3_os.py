#!/usr/bin/env python3
"""Build a 100% pure iOS 26.3 (23D39 InternalUI) APFS System volume image
with all PAC-translated arm64 binaries placed directly in-place and exact root:wheel / iOS var owners.
"""
import os
import shutil
import stat
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, '/Users/pookjw/Downloads/mariko_ios/ios-on-switch-lmao')
from tools.common import files
from tools.install import apfs, compose, delta, disks, host, owners, progress, room

SRC_DIR = Path('/Users/pookjw/Downloads/mariko_ios/staging_26_3')
MANIFEST = Path('/Users/pookjw/Downloads/mariko_ios/translated_26_3/os.manifest.json')
OUT_DMG = Path('/Users/pookjw/Downloads/mariko_ios/pure_26_3_os.dmg')
APFS_TOOL = '/Users/pookjw/Downloads/mariko_ios/ios-on-switch-lmao/bazel-bin/boot/installer/apfs_tool'
VOL_UUID = uuid.UUID('D05A9D99-D227-4757-9F58-C32593D3BFA7')

SKIP_PREFIXES = (
    'private/preboot/',
    'private/var/',
    'System/ExclaveCore',
    'AppleInternal/Tests',
    'AppleInternal/XCTests',
)

VAR_DIRS = {
    'Keychains': (64, 0, 0o755),
    'Managed Preferences': (0, 0, 0o755),
    'MobileAsset': (0, 0, 0o755),
    'MobileDevice': (0, 0, 0o755),
    'MobileSoftwareUpdate': (0, 0, 0o755),
    'OOPJit': (0, 80, 0o777),
    'audit': (0, 0, 0o700),
    'boot': (0, 1, 0o755),
    'buddy': (501, 501, 0o700),
    'containers': (0, 0, 0o755),
    'datamigrator': (501, 501, 0o755),
    'db': (0, 0, 0o755),
    'dextcores': (270, 270, 0o755),
    'empty': (0, 3, 0o755),
    'folders': (0, 0, 0o755),
    'hardware': (0, 0, 0o755),
    'installd': (33, 33, 0o755),
    'keybags': (0, 0, 0o700),
    'log': (0, 0, 0o755),
    'logs': (0, 0, 0o755),
    'mobile': (501, 501, 0o711),
    'msgs': (0, 0, 0o755),
    'networkd': (24, 24, 0o755),
    'preferences': (0, 0, 0o755),
    'protected': (0, 0, 0o755),
    'root': (0, 0, 0o755),
    'run': (0, 1, 0o775),
    'select': (0, 0, 0o755),
    'staged_system_apps': (501, 501, 0o755),
    'tmp': (0, 0, 0o1777),
    'vm': (0, 0, 0o755),
    'wireless': (25, 25, 0o755),
}


def should_skip(rel: str) -> bool:
    if rel.startswith('mach.'):
        return True
    for pfx in SKIP_PREFIXES:
        if pfx.endswith('/'):
            if rel.startswith(pfx):
                return True
        else:
            if rel == pfx or rel.startswith(pfx + '/'):
                return True
    return False


def main():
    log_path = Path(tempfile.gettempdir()) / 'build_pure_26_3_os.log'
    log = host.Log(log_path)
    progress.SCREEN = progress.Screen(out=sys.stderr, tty=False)
    what = 'pure_26_3_os'

    entries = delta.load(MANIFEST)
    translated_by_rel = {}
    for e in entries:
        rel = e['path'].lstrip('/')
        if not should_skip(rel):
            translated_by_rel[rel] = e['source']
    print(f'Loaded {len(translated_by_rel)} translated binaries to place in-place', flush=True)

    # Initial raw container size: 22 GiB (compressed copy will use ~15 GiB, then room.fit shrinks it)
    initial_bytes = 22 * 1024 * 1024 * 1024

    with disks.interrupts(), files.replacing(OUT_DMG) as image:
        room.blank(image, initial_bytes, 'Pure263.D93APOS', log)
        fd0 = os.open(image, os.O_RDWR)
        try:
            c0 = apfs.Container(fd0)
            cur0 = c0.volumes()[0][0]
            if cur0 != VOL_UUID:
                c0.set_volume_uuids({cur0: VOL_UUID})
            print(f'Pre-set Volume UUID to {VOL_UUID}', flush=True)
        finally:
            os.close(fd0)

        def write(root: Path) -> dict[int, owners.Owner]:
            # 1. Walk SRC_DIR, collect kept paths for ditto --hfsCompression BOM, and record modes
            kept_lines = ['.']
            modes: dict[str, int] = {'': 0o755}
            skipped_special = 0
            for dirpath, dirnames, filenames in os.walk(SRC_DIR):
                rel_dir = os.path.relpath(dirpath, SRC_DIR)
                if rel_dir == '.':
                    rel_dir = ''
                # Prune skipped dirs
                kept_dnames = []
                for d in sorted(dirnames):
                    rel = f'{rel_dir}/{d}'.lstrip('/')
                    if should_skip(rel):
                        continue
                    p = Path(dirpath) / d
                    if p.is_symlink():
                        st = os.lstat(p)
                        if '\n' not in rel:
                            kept_lines.append('./' + rel)
                            modes[rel] = stat.S_IMODE(st.st_mode)
                        continue
                    kept_dnames.append(d)
                    st = os.lstat(p)
                    if '\n' not in rel:
                        kept_lines.append('./' + rel)
                        modes[rel] = stat.S_IMODE(st.st_mode)
                dirnames[:] = kept_dnames

                for fn in sorted(filenames):
                    rel = f'{rel_dir}/{fn}'.lstrip('/')
                    if should_skip(rel) or '\n' in rel:
                        continue
                    p = Path(dirpath) / fn
                    try:
                        st = os.lstat(p)
                    except OSError:
                        continue
                    if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                        skipped_special += 1
                        continue
                    modes[rel] = stat.S_IMODE(st.st_mode)
                    if rel not in translated_by_rel:
                        kept_lines.append('./' + rel)

            print(f'BOM entries: {len(kept_lines)}, skipped special: {skipped_special}', flush=True)
            with tempfile.TemporaryDirectory(prefix='switch-os-bom-') as work:
                listing = Path(work) / 'kept.txt'
                bom = Path(work) / 'kept.bom'
                listing.write_text(''.join(line + '\n' for line in kept_lines))
                host.run('mkbom', '-s', '-i', listing, bom, log=log)
                print('Running ditto --hfsCompression...', flush=True)
                host.run('ditto', '-bom', bom, '--hfsCompression', SRC_DIR, root, log=log)

            # 2. Place translated arm64 binaries directly in-place
            print(f'Placing {len(translated_by_rel)} translated binaries in-place...', flush=True)
            placed = 0
            for rel, src_path in translated_by_rel.items():
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists() or dst.is_symlink():
                    dst.unlink()
                shutil.copyfile(src_path, dst)
                m = modes.get(rel, 0o755) | 0o555
                os.chmod(dst, m)
                modes[rel] = m
                placed += 1
                if placed % 2000 == 0:
                    print(f'  placed {placed}/{len(translated_by_rel)}', flush=True)

            # 3. Ensure /dev, /private/preboot, and clean /private/var skeleton exist
            (root / 'dev').mkdir(exist_ok=True)
            modes['dev'] = 0o555
            (root / 'private/preboot').mkdir(parents=True, exist_ok=True)
            modes['private/preboot'] = 0o755
            var_root = root / 'private/var'
            var_root.mkdir(parents=True, exist_ok=True)
            modes['private/var'] = 0o755
            for dname, (_u, _g, m) in VAR_DIRS.items():
                (var_root / dname).mkdir(exist_ok=True)
                modes[f'private/var/{dname}'] = m

            disks.settle(root)

            # 4. Build inode -> Owner map
            print('Resolving inodes for offline ownership...', flush=True)
            by_inode: dict[int, owners.Owner] = {}
            root_st = os.lstat(root)
            by_inode[root_st.st_ino] = owners.Owner(0, 0, 0o755, 0)
            for dirpath, dirnames, filenames in os.walk(root):
                rel_dir = os.path.relpath(dirpath, root)
                if rel_dir == '.':
                    rel_dir = ''
                for name in dirnames + filenames:
                    p = Path(dirpath) / name
                    rel = f'{rel_dir}/{name}'.lstrip('/')
                    try:
                        st = os.lstat(p)
                    except OSError:
                        continue
                    uid, gid = 0, 0
                    mode = modes.get(rel, stat.S_IMODE(st.st_mode))
                    if rel.startswith('private/var/'):
                        sub = rel[len('private/var/'):].split('/')[0]
                        if sub in VAR_DIRS:
                            uid, gid, vmode = VAR_DIRS[sub]
                            if rel == f'private/var/{sub}':
                                mode = vmode
                    by_inode[st.st_ino] = owners.Owner(uid, gid, mode, 0)
            return by_inode

        by_inode = room.with_room(image, lambda _r: initial_bytes, write, log, what)

        print(f'Applying offline owners to {len(by_inode)} inodes...', flush=True)
        fd = os.open(image, os.O_RDWR)
        try:
            applied = owners.apply(fd, 0, None, by_inode)
            print(f'Applied owners to {applied} inodes', flush=True)
        finally:
            os.close(fd)

        def check_img(img_path: Path) -> None:
            with disks.attached(img_path, log, writable=False, raw=True) as target:
                vol = target.volumes[0]
                compose.fsck(vol.rpartition('s')[0], what, log)
                info = host.disk_info(vol) or {}
                if info.get('VolumeUUID', '').upper() != str(VOL_UUID).upper():
                    raise host.HostError(f'UUID mismatch: {info.get("VolumeUUID")}')

        check_img(image)
        print('Shrinking container to fit with apfs_tool...', flush=True)
        fitted = room.fit(image, APFS_TOOL, check_img, log, what)
        print(f'SUCCESS: {OUT_DMG} ({progress.size(fitted)})', flush=True)


if __name__ == '__main__':
    main()
