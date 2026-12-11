"""Single maintained tree and private scratch. Native fixtures are NOT bootable."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import kit
import recipes
import storage
import userspace


class StorageTests(unittest.TestCase):
    def test_shared_defaults_do_not_multiply_trees_by_run(self):
        first, second = recipes.settings({'RUN': 'one'}), recipes.settings({'RUN': 'two'})
        for name in ('CACHE', 'BUILD_DIR', 'DATA_DIR', 'USERSPACE_DIR'):
            self.assertEqual(first[name], second[name])
        self.assertNotEqual(first['ROOTFS_DIR'], second['ROOTFS_DIR'])
        self.assertNotEqual(first['SCRATCH_DIR'], second['SCRATCH_DIR'])
        self.assertEqual(first['ROOTFS_FORMAT'], 'tree')
        self.assertEqual(Path(first['USERSPACE_DIR']), Path.home() / 'pynq-libresdr/userspace')
        legacy = recipes.settings({'ROOTFS_DIR': '/accepted/partition', 'USERSPACE_DIR': '/accepted/user'})
        self.assertEqual(legacy['ROOTFS_FORMAT'], 'image')
        self.assertEqual(legacy['USERSPACE_DIR'], '/accepted/user')
        self.assertEqual(recipes.settings({'ROOTFS_DIR': '/view', 'ROOTFS_FORMAT': 'tree'})['ROOTFS_FORMAT'], 'tree')
        with self.assertRaisesRegex(ValueError, 'ROOTFS_FORMAT'):
            recipes.settings({'ROOTFS_FORMAT': 'unknown'})

    def test_real_make_resolves_tree_before_assigning_default_rootfs_dir(self):
        if not shutil.which('make'):
            self.skipTest('GNU make required')
        for arguments, expected in (([], 'tree'), (['ROOTFS_DIR=/accepted/rootfs'], 'image'),
                                    (['ROOTFS_DIR=/view', 'ROOTFS_FORMAT=tree'], 'tree')):
            result = subprocess.check_output(['make', '--no-print-directory', '-C', ROOT, 'show-config', *arguments], text=True)
            self.assertEqual(json.loads(result)['ROOTFS_FORMAT'], expected)

    def test_state_detects_content_addition_permissions_and_link_retargeting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            file = root / 'data'
            file.write_bytes(b'old')
            (root / 'link').symlink_to('/target/not/the/host')
            before = storage.tree_state(root)
            storage.check_tree_state(root, before)
            file.write_bytes(b'new')
            os.utime(file, ns=(file.stat().st_atime_ns, before['data']['mtime_ns']))
            with self.assertRaisesRegex(ValueError, 'active rootfs changed'):
                storage.check_tree_state(root, before)
            before = storage.tree_state(root)
            file.chmod(0o600)
            with self.assertRaises(ValueError):
                storage.check_tree_state(root, before)
            before = storage.tree_state(root)
            (root / 'link').unlink()
            (root / 'link').symlink_to('/other')
            with self.assertRaises(ValueError):
                storage.check_tree_state(root, before)
            before = storage.tree_state(root)
            (root / 'added').touch()
            with self.assertRaises(ValueError):
                storage.check_tree_state(root, before)

    def test_cleanup_never_follows_a_symlink_or_recurses(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            outside = root / 'outside'
            outside.write_text('preserve')
            scratch = root / 'scratch'
            scratch.mkdir()
            (scratch / 'raw').symlink_to(outside)
            with self.assertRaisesRegex(ValueError, 'regular file'):
                storage.remove_generated(scratch, ['raw'])
            with self.assertRaisesRegex(ValueError, 'direct generated'):
                storage.remove_generated(scratch, ['../outside'])
            (scratch / 'raw').unlink()
            (scratch / 'raw').write_text('generated')
            (scratch / 'log').write_text('diagnostic')
            storage.remove_generated(scratch, ['raw'])
            self.assertEqual(outside.read_text(), 'preserve')
            self.assertEqual((scratch / 'log').read_text(), 'diagnostic')

    def test_native_guard_and_disjoint_paths(self):
        with patch.object(storage.subprocess, 'check_output', return_value='9p\n'):
            with self.assertRaisesRegex(ValueError, 'native Linux'):
                storage.require_native(Path.home())
        for a, b in (('/a', '/a'), ('/a/root', '/a'), ('/a', '/a/root')):
            with self.assertRaisesRegex(ValueError, 'disjoint'):
                storage.require_disjoint(a, b)
        storage.require_disjoint('/data/rootfs', '/cache/scratch')

    def test_wsl_requires_real_backing_budget_and_never_uses_nan(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(Path, 'read_text', return_value='microsoft-standard-WSL2'), patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'not established by df'):
                storage.packaging_space(64, temp, temp)
            with self.assertRaisesRegex(ValueError, 'below'):
                storage.packaging_space(64, temp, temp, budget_gib='0.1')
            for value in ('nan', 'inf', '0', '-1'):
                with self.assertRaisesRegex(ValueError, 'finite positive'):
                    storage.packaging_space(64, temp, temp, budget_gib=value)
            report = storage.packaging_space(64, temp, temp, budget_gib='2')
            self.assertEqual(report['budget_source'], 'CALLER_ACCOUNTED_BACKING_CAPACITY')
            self.assertFalse(report['sparse_savings_assumed'])

    def test_retained_base_metadata_never_refetches_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            root = work / 'rootfs'
            root.mkdir()
            (root / 'keep').write_text('maintained data')
            source = json.loads((ROOT / 'sources.lock.json').read_text())['rootfs']
            record = dict(source=dict(pin=source['sha256'], bytes=source['bytes'], mtime_ns=1),
                          paths={'keep': dict(uid=1000, gid=1000, mode=stat.S_IFREG | 0o640, rdev=0)})
            kit.save_json(work / 'archive-path-metadata.json', record)
            import tarfile
            with tarfile.open(work / 'empty-overlay.tar', 'w'):
                pass
            with patch.object(userspace.rootfs_input, 'fetch', side_effect=AssertionError('must not fetch')):
                manifest = userspace.target_metadata(work, root, work / 'empty-overlay.tar')
                self.assertEqual(manifest['keep']['uid'], 1000)
                record['source']['bytes'] += 1
                kit.save_json(work / 'archive-path-metadata.json', record)
                with self.assertRaisesRegex(ValueError, 'another pinned base'):
                    userspace.target_metadata(work, root, work / 'empty-overlay.tar')

    def test_guard_preserves_failed_scratch_before_prerequisites(self):
        with tempfile.TemporaryDirectory() as temp:
            config = recipes.settings({'RUN': 'retry', 'DATA_DIR': temp + '/data',
                                       'SCRATCH_DIR': temp + '/scratch', 'OUT': temp + '/out'})
            scratch = Path(config['SCRATCH_DIR'])
            scratch.mkdir()
            (scratch / 'rootfs.ext4').write_text('failed attempt')
            with self.assertRaisesRegex(ValueError, 'scratch preserved'):
                recipes.guard_outputs(config, Path(temp) / 'receipts', {'package'})
            self.assertEqual((scratch / 'rootfs.ext4').read_text(), 'failed attempt')

    def test_view_detects_retargeting_and_live_content_change(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            work, root, view = base / 'userspace', base / 'userspace/rootfs', base / 'view'
            root.mkdir(parents=True)
            view.mkdir()
            (root / 'data').write_text('live')
            (view / 'rootfs').symlink_to(root)
            kit.save_json(view / 'result.json', dict(evidence='VERIFIED_ROOTFS_TREE_PREPARED', work_dir=str(work), tree=str(root)))
            kit.save_json(view / 'tree-state.json', storage.tree_state(root))
            userspace.check_tree_view(view)
            (root / 'data').write_text('changed')
            with self.assertRaisesRegex(ValueError, 'active rootfs changed'):
                userspace.check_tree_view(view)
            (view / 'rootfs').unlink()
            (view / 'rootfs').symlink_to(base)
            with self.assertRaisesRegex(ValueError, 'retargeted'):
                userspace.check_tree_view(view)

    def test_failed_partition_preserved_and_new_attempt_can_continue(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            work, root, view = base / 'userspace', base / 'userspace/rootfs', base / 'view'
            def failure(view, build, output):
                output.mkdir()
                (output / 'rootfs.ext4').write_bytes(b'diagnostic')
                raise ValueError('metadata mismatch')
            with patch.object(userspace, 'check_tree_view', return_value=(work, root, {'size_mib': 64})), \
                 patch.object(userspace, 'materialize_tree', side_effect=failure), \
                 patch.object(kit, 'package_image') as package, patch.object(storage, 'packaging_space', return_value={}):
                with self.assertRaisesRegex(ValueError, 'metadata mismatch'):
                    kit.package_tree(base / 'build', view, base / 'out', base / 'scratch')
                package.assert_not_called()
            self.assertEqual((base / 'scratch/rootfs/rootfs.ext4').read_bytes(), b'diagnostic')
            self.assertTrue((base / 'scratch/failure.json').exists())
            with patch.object(userspace, 'check_tree_view', return_value=(work, root, {'size_mib': 64})), patch.object(storage, 'packaging_space', return_value={}):
                with self.assertRaises(FileExistsError):
                    kit.package_tree(base / 'build', view, base / 'out', base / 'scratch')


BUILD = Path(os.environ.get('BOOTKIT_BUILD_DIR', ROOT / 'work/buildroot'))


@unittest.skipUnless(not os.environ.get('BOOTKIT_UNIT_ONLY') and (BUILD / 'host/bin/genimage').is_file(),
                     'set BOOTKIT_BUILD_DIR for native small storage acceptance')
class NativeStorageTests(unittest.TestCase):
    def test_real_tree_ext4_fat_fit_gzip_failure_and_retry(self):
        # Hardware gates and ARM runtime are synthetic. Every filesystem, FIT,
        # metadata, DDS policy readback, gzip compare and cleanup runs for real.
        from test_root_boot_policy import FSCK, REMOUNT
        with tempfile.TemporaryDirectory(prefix='pynq-storage-fixture-') as temp:
            base = Path(temp)
            work, root, view = base / 'userspace', base / 'userspace/rootfs', base / 'view'
            root.mkdir(parents=True)
            view.mkdir()
            build, handoff = base / 'build', base / 'hardware'
            (build / 'images').mkdir(parents=True)
            (build / 'host').symlink_to(BUILD / 'host', target_is_directory=True)
            handoff.mkdir()
            (root / 'lib').symlink_to('usr/lib')
            overlay = userspace.rootfs_input.write_overlay(view / 'static-overlay.tar')
            subprocess.run(['tar', '--no-same-owner', '-xf', overlay, '-C', root], check=True)
            files = {
                'usr/local/sbin/iiod': b'NOT ARM - HOST FIXTURE ONLY\n',
                'usr/sbin/avahi-daemon': b'NOT ARM - HOST FIXTURE ONLY\n',
                'usr/local/share/libresdr/arm-runtime.json': b'{}\n',
                'usr/lib/modules/fixture/extra/zocl.ko': b'NOT A MODULE\n',
                'usr/lib/systemd/system/systemd-fsck-root.service': FSCK.encode(),
                'usr/lib/systemd/system/systemd-remount-fs.service': REMOUNT.encode(),
                'etc/ssh/sshd_config': b'# fixture\n',
                'marker': b'HOST STORAGE ACCEPTANCE ONLY - NEVER FLASH\n',
            }
            pins = json.loads((ROOT / 'sources.lock.json').read_text())['rootfs_build_inputs']
            statuses = {p['name']: p for p in pins if p.get('group') in ('iio-discovery', 'yuri-network')}
            statuses.update({p['name']: p for p in userspace.discovery_bundle.manifest()['packages']})
            files['var/lib/dpkg/status'] = '\n\n'.join('Package: {name}\nStatus: install ok installed\nArchitecture: {architecture}\nVersion: {version}'.format(**p) for p in statuses.values()).encode()
            for name, payload in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
            os.link(root / 'marker', root / 'hardlink-marker')
            (work / 'arm-runtime.json').write_text('{}\n')
            kernel = dict(kernel_release='fixture', zocl=str(root / 'usr/lib/modules/fixture/extra/zocl.ko'))
            (build / 'images/zImage').write_bytes(b'NOT AN EXECUTABLE KERNEL\n')
            shutil.copyfile(build / 'images/zImage', view / 'zImage')
            (view / 'kernel.config').write_text('NOT A BOARD CONFIG\n')
            (build / 'images/u-boot').write_bytes(b'NOT U-BOOT\n')
            dts = base / 'fixture.dts'
            dts.write_text('/dts-v1/; / { chosen { bootargs = "root=/dev/mmcblk0p2 ro rootwait"; }; ad9361-phy@0 { compatible = "adi,ad9363a"; }; };\n')
            subprocess.run([BUILD / 'host/bin/dtc', '-I', 'dts', '-O', 'dtb', '-o', build / 'images/libresdr.dtb', dts], check=True, capture_output=True)
            hwfiles = dict(xsa='fixture.xsa', hwh='fixture.hwh', bit='fixture.bit', fsbl='fixture.elf')
            for name in hwfiles.values():
                (handoff / name).write_bytes(b'NOT HARDWARE - HOST FIXTURE\n')
            kit.save_json(handoff / 'manifest.json', dict(id='host-fixture-not-flashable', lineage='synthetic', files=hwfiles))
            metadata = userspace.rootfs_metadata.staging_manifest(root, {}, userspace.rootfs_metadata.tar_metadata(overlay))
            for name in ('home/xilinx', 'home/xilinx/jupyter_notebooks'):
                metadata[name].update(uid=1000, gid=1000)
            userspace.rootfs_metadata.save(view / 'target-metadata.json', metadata)
            userspace.rootfs_metadata.save(view / 'tree-state.json', storage.tree_state(root))
            (view / 'rootfs').symlink_to(root)
            kit.save_json(view / 'result.json', dict(evidence='VERIFIED_ROOTFS_TREE_PREPARED', tree=str(root), work_dir=str(work), size_mib=64))
            original_run = kit.run
            def run(command, **kwargs):
                if str(command[0]) == 'bootgen':
                    if '-image' in command:
                        (kwargs['cwd'] / 'BOOT.BIN').write_bytes(b'NOT BOOTABLE - HOST FIXTURE\n')
                    return
                return original_run(command, **kwargs)
            original_config = kit.final_image_config
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, PACKAGING_BUDGET_GIB='2'))
                stack.enter_context(patch.object(userspace, 'validate_runtime'))
                stack.enter_context(patch.object(kit, 'kernel_result', return_value=kernel))
                stack.enter_context(patch.object(kit, 'hardware_inputs', return_value={'blockers': []}))
                stack.enter_context(patch.object(kit, 'audit_hardware', return_value={'findings': []}))
                stack.enter_context(patch.object(kit, 'board_dtb_contract', return_value={}))
                stack.enter_context(patch.object(kit, 'check_built_uboot', return_value={}))
                stack.enter_context(patch.object(kit, 'WORK', base / 'records'))
                stack.enter_context(patch.object(kit, 'run', side_effect=run))
                stack.enter_context(patch.object(kit, 'final_image_config', side_effect=lambda p: original_config(p).replace('size = 256M', 'size = 64M')))
                with patch.object(kit, 'verify_gzip', side_effect=ValueError('injected gzip readback failure')):
                    with self.assertRaisesRegex(ValueError, 'injected gzip'):
                        kit.package_tree(build, view, base / 'failed-out', base / 'failed-scratch', handoff)
                for path in ('rootfs/rootfs.ext4', 'image/boot.vfat', 'image/libresdr-pynq.img', 'failure.json'):
                    self.assertTrue((base / 'failed-scratch' / path).is_file(), path)
                self.assertFalse((base / 'failed-out/result.json').exists())
                result = kit.package_tree(build, view, base / 'passed-out', base / 'passed-scratch', handoff)
            self.assertTrue(result['storage']['transient_partitions_removed'])
            self.assertTrue(result['compression']['decompressed_byte_compare'])
            for path in ('rootfs/rootfs.ext4', 'image/boot.vfat', 'image/libresdr-pynq.img'):
                self.assertFalse((base / 'passed-scratch' / path).exists(), path)
                self.assertTrue((base / 'failed-scratch' / path).exists(), path)
            self.assertFalse(any((base / 'passed-out').glob('*.vfat')))
            self.assertFalse(any((base / 'passed-out').glob('*.img')))
            self.assertTrue((base / 'passed-out/libresdr-pynq.img.gz').is_file())
            self.assertTrue((base / 'passed-scratch/rootfs/image-metadata.json').is_file())
            self.assertEqual(json.loads((base / 'passed-scratch/rootfs/metadata-differences.json').read_text()), [])
            userspace.check_tree_view(view)
            self.assertEqual((root / 'marker').stat().st_ino, (root / 'hardlink-marker').stat().st_ino)
            print('VERIFIED_NATIVE_STORAGE_FIXTURE: 64 MiB ext4 + 64 MiB FAT; gzip failure preserved; new attempt passed; no board validation')


if __name__ == '__main__':
    unittest.main(verbosity=2)
