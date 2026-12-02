#!/usr/bin/env python3
import os
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, '/Users/pookjw/Downloads/mariko_ios/ios-on-switch-lmao')
from tools.common import files
from tools.install import cryptex, delta, disks, host, owners, progress, room

SRC_DIR = Path('/Users/pookjw/Downloads/mariko_ios/staging_26_3/System/Cryptexes/OS')
MANIFEST = Path('/Users/pookjw/Downloads/mariko_ios/translated_26_3_syscryptex/system_cryptex.manifest.json')
OUT_DMG = Path('/Users/pookjw/Downloads/mariko_ios/translated_26_3_syscryptex.dmg')
APFS_TOOL = '/Users/pookjw/Library/Caches/bazel/_bazel_pookjw/cd65d0a9cfc40970e0efcff9eb4ab5f6/execroot/_main/bazel-out/darwin_x86_64-fastbuild/bin/tools/apfs/apfs'
VOL_UUID = uuid.UUID('ADB8FD34-DA7E-4538-9AAF-4F05EBB09057')


def main():
    log_path = Path(tempfile.gettempdir()) / 'build_26_3_syscryptex.log'
    log = host.Log(log_path)
    progress.SCREEN = progress.Screen(out=sys.stderr, tty=False)
    entries = delta.load(MANIFEST)
    what = 'system_cryptex'
    cryptex._xattrs = lambda _path: []

    with disks.interrupts(), files.replacing(OUT_DMG) as image:
        journal = owners.Journal()
        journal.copy(SRC_DIR)
        plan = cryptex.Plan(SRC_DIR, entries)
        plan.paths = [(p, info) for p, info in plan.paths if not p.name.endswith('.development')]
        kept_bytes = sum(info.st_blocks * 512 for _p, info in plan.paths if info.st_ino not in plan.replacements)
        added_bytes = sum(-(-os.path.getsize(e['source']) // room.BLOCK) * room.BLOCK for e in plan.replacements.values())
        plan.bytes = kept_bytes + added_bytes + 128 * 1024 * 1024
        free = disks.free_bytes(image.parent)
        if free < plan.bytes:
            raise host.HostError(f'Not enough free space: {free} < {plan.bytes}')
        room.blank(image, plan.bytes, 'OS', log)

        def write(root: Path) -> dict[int, owners.Owner]:
            cryptex._copy_kept(plan, SRC_DIR, root, log, what)
            cryptex._place(plan, SRC_DIR, root, what)
            disks.settle(root)
            return journal.resolve(root)

        by_inode = room.with_room(image, lambda _root: plan.bytes, write, log, what)
        by_inode = {ino: owners.Owner(0, 0, o.mode, 0) for ino, o in by_inode.items()}
        fd = os.open(image, os.O_RDWR)
        try:
            log(f'{what}: {owners.apply(fd, 0, None, by_inode)} inodes given their owners')
            cryptex._give_volume_uuid(fd, VOL_UUID, log, what)
        finally:
            os.close(fd)
        tree = cryptex._tree_bytes(image)
        room.make_room(image, lambda _root: cryptex.SEAL_TREE_COPIES * tree, log, what)
        with disks.attached(image, log, raw=True) as target, progress.step(f'{what}: sealing', 100, progress.PERCENT):
            host.watch(cryptex.SEALER, '-p', '/dev/' + target.volumes[0], parse=progress.sealer, log=log)
        cryptex._check_sealed(image, by_inode, VOL_UUID, log, what)
        print(f'SUCCESS: {OUT_DMG} ({progress.size(os.path.getsize(image))})')


if __name__ == '__main__':
    main()
