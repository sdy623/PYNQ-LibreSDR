"""Host-profile compatibility; no package download, installation or compiler."""
import json
import os
import shlex
import shutil
from pathlib import Path
import sys
import tempfile
import subprocess
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import hostdeps
import kit
import recipes


class JammyHostTests(unittest.TestCase):
    def pins(self):
        return json.loads((ROOT / 'sources.lock.json').read_text())['host_userspace_tools']

    def test_profile_selects_installed_release_not_a_requested_noble_fallback(self):
        for version, expected in [('22.04', 'ubuntu_jammy_amd64'), ('24.04', 'ubuntu_noble_amd64')]:
            self.assertEqual(hostdeps.profile_key(dict(ID='ubuntu', VERSION_ID=version), 'x86_64'), expected)
        for release, machine in [(dict(ID='ubuntu', VERSION_ID='26.04'), 'x86_64'),
                                 (dict(ID='debian', VERSION_ID='12'), 'x86_64'),
                                 (dict(ID='ubuntu', VERSION_ID='22.04'), 'aarch64')]:
            with self.assertRaisesRegex(ValueError, '22.04 or 24.04 amd64'):
                hostdeps.profile_key(release, machine)

    def test_jammy_prefix_is_separate_and_old_noble_path_is_unchanged(self):
        self.assertEqual(hostdeps.deps_root(dict(ID='ubuntu', VERSION_ID='22.04')), kit.WORK / 'host-deps/ubuntu-jammy-amd64')
        self.assertEqual(hostdeps.deps_root(dict(ID='ubuntu', VERSION_ID='24.04')), kit.WORK / 'host-deps')

    def test_nonlinux_static_import_does_not_read_linux_os_release(self):
        with patch.object(hostdeps.platform, 'system', return_value='Windows'), \
             patch.object(hostdeps.platform, 'freedesktop_os_release', side_effect=AssertionError('not a Linux host')):
            self.assertEqual(hostdeps.deps_root(), kit.WORK / 'host-deps')

    def test_pins_use_the_existing_jammy_candidates_and_same_proot_source(self):
        pins = self.pins()
        jammy = hostdeps.selected_pins(pins, 'ubuntu_jammy_amd64')
        self.assertNotIn('ubuntu_noble_amd64', jammy)
        self.assertEqual(jammy['proot']['version'], '5.3.1')
        self.assertEqual(jammy['ubuntu_jammy_amd64']['qemu-user-static'], '1:6.2+dfsg-2ubuntu6.32')
        self.assertEqual(jammy['ubuntu_jammy_amd64']['libtalloc2'], '2.3.3-2build1')
        self.assertTrue(set(pins['ubuntu_noble_amd64']).issubset(jammy['ubuntu_jammy_amd64']))
        self.assertEqual(jammy['ubuntu_jammy_amd64']['cmake-data']['architecture'], 'all')

    def test_matching_old_noble_receipt_is_reused_but_never_accepted_on_jammy(self):
        pins = self.pins()
        legacy = dict(evidence='VERIFIED_LOCAL_HOST_TOOLS',
                      pins={key: value for key, value in pins.items() if key != 'ubuntu_jammy_amd64'})
        self.assertTrue(hostdeps.receipt_matches(legacy, pins, 'ubuntu_noble_amd64'))
        self.assertFalse(hostdeps.receipt_matches(legacy, pins, 'ubuntu_jammy_amd64'))
        current = dict(evidence='VERIFIED_LOCAL_HOST_TOOLS', host_profile='ubuntu_jammy_amd64',
                       pins=hostdeps.selected_pins(pins, 'ubuntu_jammy_amd64'))
        self.assertTrue(hostdeps.receipt_matches(current, pins, 'ubuntu_jammy_amd64'))
        self.assertFalse(hostdeps.receipt_matches(dict(current, host_profile='ubuntu_noble_amd64'), pins, 'ubuntu_jammy_amd64'))
        self.assertFalse(hostdeps.receipt_matches(dict(current, evidence='INCOMPLETE'), pins, 'ubuntu_jammy_amd64'))

    def test_software_accepts_both_hosts_but_hardware_keeps_22_requirement(self):
        with patch.object(recipes.platform, 'system', return_value='Linux'), \
             patch.object(recipes.platform, 'machine', return_value='x86_64'):
            for version in ('22.04', '24.04'):
                with patch.object(recipes.platform, 'freedesktop_os_release', return_value=dict(ID='ubuntu', VERSION_ID=version)):
                    recipes.require_host(('22.04','24.04'))
                    if version == '22.04':
                        recipes.require_host('22.04')
                    else:
                        with self.assertRaisesRegex(ValueError, 'Ubuntu 22.04 amd64'):
                            recipes.require_host('22.04')

    def test_missing_secure_tar_api_stops_before_bootstrap_side_effects(self):
        with patch.object(hostdeps, 'profile_key', return_value='ubuntu_jammy_amd64'), \
             patch.object(hostdeps.inspect, 'signature') as signature, patch.object(hostdeps.kit, 'run') as run:
            signature.return_value.parameters = {}
            with self.assertRaisesRegex(ValueError, 'tar extraction filters'):
                hostdeps.prepare('/unused/no-output')
            run.assert_not_called()

    def test_architecture_all_is_explicit_not_a_relaxed_amd64_identity(self):
        self.assertEqual(hostdeps.package_identity('1.2'), ('1.2', 'amd64'))
        self.assertEqual(hostdeps.package_identity(dict(version='3.22', architecture='all')), ('3.22', 'all'))
        fields = dict(Package='cmake-data', Version='3.22', Architecture='all')
        self.assertFalse(hostdeps.matches_deb(fields, 'cmake-data', '3.22'))
        self.assertTrue(hostdeps.matches_deb(fields, 'cmake-data', '3.22', 'all'))

    def test_project_local_cmake_wrapper_has_first_path_and_only_child_library_env(self):
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp) / 'local'
            (local / 'usr/bin').mkdir(parents=True)
            executable = local / 'usr/bin/cmake'
            executable.write_text('#!/bin/sh\nprintf "%s\\n" "$LD_LIBRARY_PATH" "$@"\n')
            executable.chmod(0o755)
            wrapper = hostdeps.write_cmake_wrapper(local)
            self.assertEqual(hostdeps.tool_paths(local)[0], str(local / 'bin'))
            before = os.environ.get('LD_LIBRARY_PATH')
            output = subprocess.check_output([wrapper, '--version'], text=True)
            self.assertEqual(output.splitlines()[0].split(':')[0], str(local / 'usr/lib/x86_64-linux-gnu'))
            self.assertEqual(output.splitlines()[1], '--version')
            self.assertEqual(os.environ.get('LD_LIBRARY_PATH'), before)
            self.assertEqual(hostdeps.write_cmake_wrapper(local), wrapper)
            wrapper.write_text('user script\n')
            with self.assertRaisesRegex(ValueError, 'wrapper preserved'):
                hostdeps.write_cmake_wrapper(local)

    @unittest.skipUnless(shutil.which('pkg-config'), 'pkg-config unavailable')
    def test_private_talloc_flags_survive_system_directory_filtering(self):
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp) / 'local'
            pc_dir = local / 'usr/lib/x86_64-linux-gnu/pkgconfig'
            pc_dir.mkdir(parents=True)
            (pc_dir / 'talloc.pc').write_text(
                'prefix=/usr\nlibdir=${prefix}/lib/x86_64-linux-gnu\n'
                'includedir=${prefix}/include\nName: talloc\n'
                'Description: Private talloc fixture\nVersion: 2.3.3\n'
                'Libs: -L${libdir} -ltalloc\nCflags: -I${includedir}\n')
            before = dict(os.environ)
            env = hostdeps.proot_build_environment(local)
            flags = shlex.split(subprocess.check_output(
                ['pkg-config', '--cflags', '--libs', 'talloc'], env=env, text=True))
            self.assertIn('-I' + str(local / 'usr/include'), flags)
            self.assertIn('-L' + str(local / 'usr/lib/x86_64-linux-gnu'), flags)
            self.assertIn('-ltalloc', flags)
            self.assertEqual(dict(os.environ), before)

    def test_native_host_tools_include_depmod_without_target_kernel_build(self):
        with tempfile.TemporaryDirectory() as temp:
            build = Path(temp) / 'native-build'
            with patch.object(kit, 'preflight', return_value={'blockers': []}), \
                 patch.object(kit, 'save_json'), patch.object(kit, 'configure', return_value=(['make'], build)), \
                 patch.object(kit, 'run') as run:
                self.assertEqual(kit.host_tools(2, build), build / 'host')
            command = run.call_args.args[0]
            self.assertIn('host-kmod', command)
            self.assertIn('host-e2fsprogs', command)
            self.assertNotIn('linux', command)
            self.assertNotIn('uboot', command)

    def test_unsupported_host_never_downloads_or_extracts(self):
        with patch.object(hostdeps.platform, 'freedesktop_os_release', return_value=dict(ID='ubuntu', VERSION_ID='26.04')), \
             patch.object(hostdeps.platform, 'machine', return_value='x86_64'), patch.object(hostdeps.kit, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'requires Ubuntu'):
                hostdeps.prepare('/unused/no-output')
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
