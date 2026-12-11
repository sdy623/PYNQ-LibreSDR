import importlib.util
from pathlib import Path
import tempfile
import unittest
import shutil
from unittest.mock import patch
from types import SimpleNamespace

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hardware", HERE / "hardware.py")
hardware = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hardware)


class HardwarePreparationTests(unittest.TestCase):
    def make_board(self, root):
        board = root / "projects/libresdr"
        board.mkdir(parents=True)
        ps7 = ('ad_ip_parameter sys_ps7 CONFIG.PCW_PACKAGE_NAME fbg676\n'
               'ad_ip_parameter sys_ps7 CONFIG.PCW_UART0_PERIPHERAL_ENABLE 1\n'
               'ad_ip_parameter sys_ps7 CONFIG.PCW_UIPARAM_DDR_BOARD_DELAY0 0.202\n'
               'ad_ip_parameter sys_ps7 CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ 100.0\n')
        bd = 'source ./adrv9363z7020_bd.tcl\nsysid_gen_sys_init_file\n'
        (board / "adrv9363z7020_bd.tcl").write_text(ps7)
        (board / "system_bd.tcl").write_text(bd)
        return board, ps7, bd

    def test_uart_patch_preserves_all_other_ps7_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, before, _ = self.make_board(root)
            hardware.patch_board(root)
            after = (board / "adrv9363z7020_bd.tcl").read_text()
            line = 'ad_ip_parameter sys_ps7 CONFIG.PCW_UART0_UART0_IO "MIO 14 .. 15"\n'
            self.assertEqual(after.count(line), 1)
            self.assertEqual(after.replace(line, ''), before)

    def test_rom_identity_uses_existing_custom_field_without_changing_generator(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, _, before = self.make_board(root)
            hardware.patch_board(root)
            after = (board / "system_bd.tcl").read_text()
            self.assertEqual(after, 'source ./adrv9363z7020_bd.tcl\n'
                'sysid_gen_sys_init_file "LibreSDR PYNQ static; hdl=5b9bcef97dec; uart0-mio14-15"\n')

    def test_unexpected_input_is_rejected_before_any_source_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, ps7, _ = self.make_board(root)
            changed = 'source ./adrv9363z7020_bd.tcl\n# missing ROM call\n'
            (board / "system_bd.tcl").write_text(changed)
            with self.assertRaisesRegex(ValueError, 'ROM'):
                hardware.patch_board(root)
            self.assertEqual((board / "adrv9363z7020_bd.tcl").read_text(), ps7)
            self.assertEqual((board / "system_bd.tcl").read_text(), changed)

    def test_authorized_package_fix_keeps_ddr_and_clock_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, before, _ = self.make_board(root)
            try:
                hardware.patch_board(root, package_clg400=True)
            except TypeError:
                self.fail("explicitly authorized package correction is not implemented")
            after = (board / "adrv9363z7020_bd.tcl").read_text()
            without_uart = after.replace('ad_ip_parameter sys_ps7 CONFIG.PCW_UART0_UART0_IO "MIO 14 .. 15"\n', '')
            self.assertEqual(without_uart, before.replace('PCW_PACKAGE_NAME fbg676', 'PCW_PACKAGE_NAME clg400'))
            self.assertIn('uart0-mio14-15; clg400"', (board / "system_bd.tcl").read_text())

    def test_vio_refresh_precedes_synthesis_without_changing_rtl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board = root / "projects/libresdr"
            board.mkdir(parents=True)
            original = 'add_files {./include/ip/vio_0/vio_0.xci}\nadi_project_run libresdr\n'
            (board / 'system_project.tcl').write_text(original)
            (board / 'system_top.v').write_text('// original RTL\n')
            function = getattr(hardware, 'patch_tool_compatibility', None)
            self.assertIsNotNone(function, 'VIO tool-compatibility preparation is missing')
            diff = function(root)
            result = (board / 'system_project.tcl').read_text()
            self.assertEqual(result.replace('source ./bootkit_vio_compat.tcl\n', ''), original)
            self.assertLess(result.index('source ./bootkit'), result.index('adi_project_run'))
            self.assertEqual((board / 'system_top.v').read_text(), '// original RTL\n')
            self.assertTrue((board / 'bootkit_vio_compat.tcl').is_file())
            self.assertIn('bootkit_vio_compat.tcl', diff)

    def test_tezuka_alignment_keeps_scope_and_caps_cpu_frequency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, before, _ = self.make_board(root)
            extra = ('ad_ip_instance processing_system7 sys_ps7\n'
                     'ad_ip_parameter sys_ps7 CONFIG.PCW_PRESET_BANK0_VOLTAGE "LVCMOS 1.8V"\n'
                     'ad_ip_parameter sys_ps7 CONFIG.PCW_PRESET_BANK1_VOLTAGE "LVCMOS 1.8V"\n'
                     'ad_ip_parameter sys_ps7 CONFIG.PCW_ENET0_RESET_IO "MIO 8"\n'
                     'ad_ip_parameter sys_ps7 CONFIG.PCW_USB0_RESET_IO "MIO 7"\n'
                     'ad_ip_parameter sys_ps7 CONFIG.PCW_SD0_GRP_CD_ENABLE 1\n')
            (board / 'adrv9363z7020_bd.tcl').write_text(extra + before)
            hardware.patch_board(root, tezuka_ps=True)
            after = (board / 'adrv9363z7020_bd.tcl').read_text()
            expected = (extra + before).replace('PCW_PACKAGE_NAME fbg676', 'PCW_PACKAGE_NAME clg400')
            expected = expected.replace('BANK0_VOLTAGE "LVCMOS 1.8V"', 'BANK0_VOLTAGE "LVCMOS 3.3V"')
            expected = expected.replace('BANK1_VOLTAGE "LVCMOS 1.8V"', 'BANK1_VOLTAGE "LVCMOS 2.5V"')
            expected = expected.replace('ENET0_RESET_IO "MIO 8"', 'ENET0_RESET_IO "MIO 46"')
            expected = expected.replace('ad_ip_instance processing_system7 sys_ps7\n',
                'ad_ip_instance processing_system7 sys_ps7\n'
                'ad_ip_parameter sys_ps7 CONFIG.PCW_CRYSTAL_PERIPHERAL_FREQMHZ 50\n'
                'ad_ip_parameter sys_ps7 CONFIG.PCW_APU_PERIPHERAL_FREQMHZ 650\n')
            expected = expected.replace('CONFIG.PCW_UART0_PERIPHERAL_ENABLE 1\n',
                'CONFIG.PCW_UART0_PERIPHERAL_ENABLE 1\n'
                'ad_ip_parameter sys_ps7 CONFIG.PCW_UART0_UART0_IO "MIO 14 .. 15"\n')
            self.assertEqual(after, expected)
            self.assertLess(len(hardware.TEZUKA_IDENTITY.encode()), 64)
            self.assertIn(hardware.TEZUKA_IDENTITY, (board / 'system_bd.tcl').read_text())

    def test_tezuka_alignment_rejects_unexpected_input_without_partial_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, before, bd = self.make_board(root)
            with self.assertRaisesRegex(ValueError, 'Tezuka'):
                hardware.patch_board(root, tezuka_ps=True)
            self.assertEqual((board / 'adrv9363z7020_bd.tcl').read_text(), before)
            self.assertEqual((board / 'system_bd.tcl').read_text(), bd)

    def make_rev5_board(self, root):
        board, ps7, bd = self.make_board(root)
        before = ('ad_ip_instance processing_system7 sys_ps7\n'
                  'ad_ip_parameter sys_ps7 CONFIG.PCW_PRESET_BANK0_VOLTAGE "LVCMOS 1.8V"\n'
                  'ad_ip_parameter sys_ps7 CONFIG.PCW_PRESET_BANK1_VOLTAGE "LVCMOS 1.8V"\n'
                  'ad_ip_parameter sys_ps7 CONFIG.PCW_ENET0_RESET_IO "MIO 8"\n'
                  'ad_ip_parameter sys_ps7 CONFIG.PCW_USB0_RESET_IO "MIO 7"\n'
                  'ad_ip_parameter sys_ps7 CONFIG.PCW_SD0_GRP_CD_ENABLE 1\n' + ps7)
        (board / 'adrv9363z7020_bd.tcl').write_text(before)
        return board, before, bd

    def test_rev5_peripherals_extend_tezuka_without_changing_ddr_or_ethernet_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, before, _ = self.make_rev5_board(root)
            try:
                hardware.patch_board(root, rev5_io_timing=True)
            except TypeError:
                self.fail('authorized Rev.5 USB/SD preparation is missing')
            result = (board / 'adrv9363z7020_bd.tcl').read_text()
            self.assertIn('PCW_USB0_RESET_IO "MIO 47"', result)
            self.assertIn('PCW_SD0_GRP_CD_ENABLE 0', result)
            self.assertIn('PCW_ENET0_RESET_IO "MIO 46"', result)
            self.assertIn('PCW_CRYSTAL_PERIPHERAL_FREQMHZ 50', result)
            self.assertIn('PCW_UIPARAM_DDR_BOARD_DELAY0 0.202', result)
            self.assertLess(len(hardware.REV5_IDENTITY.encode()), 64)

    def test_rev5_unexpected_sd_source_is_rejected_before_any_ps7_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, before, bd = self.make_rev5_board(root)
            before = before.replace('PCW_SD0_GRP_CD_ENABLE 1', 'PCW_SD0_GRP_CD_ENABLE 0')
            (board / 'adrv9363z7020_bd.tcl').write_text(before)
            try:
                with self.assertRaisesRegex(ValueError, 'Rev.5'):
                    hardware.patch_board(root, rev5_io_timing=True)
            except TypeError:
                self.fail('Rev.5 source validation is missing')
            self.assertEqual((board / 'adrv9363z7020_bd.tcl').read_text(), before)
            self.assertEqual((board / 'system_bd.tcl').read_text(), bd)

    def test_tcxo_patch_changes_only_external_reference_synchronizer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board = root / 'projects/libresdr'
            (board / 'include').mkdir(parents=True)
            rtl = '    reg [3:0] refsmp;\n    reg [3:0] refclksmp;\n'
            (board / 'include/b205_ref_pll.v').write_text(rtl)
            project = 'adi_project_files libresdr [list \\\n  "./ccbob_constr.xdc" \\\n  "system_top.v" ]\nadi_project_run libresdr\n'
            (board / 'system_project.tcl').write_text(project)
            function = getattr(hardware, 'patch_tcxo_timing', None)
            self.assertIsNotNone(function, 'TCXO timing preparation is missing')
            function(root)
            self.assertEqual((board / 'include/b205_ref_pll.v').read_text(),
                rtl.replace('reg [3:0] refsmp;', '(* ASYNC_REG = "TRUE" *) reg [3:0] refsmp;'))
            self.assertEqual((board / 'system_project.tcl').read_text(), project.replace(
                '  "./ccbob_constr.xdc" \\\n', '  "./ccbob_constr.xdc" \\\n  "./bootkit_tcxo.xdc" \\\n'))
            self.assertTrue((board / 'bootkit_tcxo.xdc').is_file())
            with self.assertRaises((ValueError, FileExistsError)):
                function(root)

    def make_reviewed_source(self, root):
        board, _, _ = self.make_rev5_board(root)
        (board / 'include').mkdir()
        (board / 'include/b205_ref_pll.v').write_text('    reg [3:0] refsmp;\n')
        (board / 'system_project.tcl').write_text(
            'adi_project_files libresdr [list \\\n  "./ccbob_constr.xdc" \\\n  "system_top.v" ]\nadi_project_run libresdr\n')
        hardware.patch_board(root, rev5_io_timing=True)
        hardware.patch_tool_compatibility(root)
        hardware.patch_tcxo_timing(root)
        return board

    def test_submodule_exports_reviewed_source_without_reapplying_patches(self):
        import vendor_sources
        with tempfile.TemporaryDirectory() as tmp:
            source, work = Path(tmp) / 'source', Path(tmp) / 'build'
            board = self.make_reviewed_source(source)
            expected = (board / 'adrv9363z7020_bd.tcl').read_bytes()
            pin = dict(commit='reviewed', base_commit='original', source_mode='submodule')
            with patch.object(vendor_sources, 'checked', return_value=source), \
                    patch.object(vendor_sources, 'export', side_effect=lambda name, out: shutil.copytree(source, out)), \
                    patch.object(hardware.subprocess, 'run'), \
                    patch.object(hardware.subprocess, 'check_output', return_value='reviewed diff'), \
                    patch.object(hardware.kit, 'save_json'), \
                    patch.object(hardware, 'patch_board', side_effect=AssertionError('must not patch')), \
                    patch.object(hardware, 'patch_tool_compatibility', side_effect=AssertionError('must not patch')), \
                    patch.object(hardware, 'patch_tcxo_timing', side_effect=AssertionError('must not patch')):
                result = hardware.prepare_submodule(work, pin)
            self.assertFalse(result['patches_applied'])
            self.assertEqual(result['source_commit'], 'reviewed')
            self.assertEqual(result['source_mode'], 'PINNED_SUBMODULE_EXPORT')
            self.assertEqual((work / 'hdl/projects/libresdr/adrv9363z7020_bd.tcl').read_bytes(), expected)

    def test_submodule_rejects_changed_r5_parameters_before_export(self):
        import vendor_sources
        with tempfile.TemporaryDirectory() as tmp:
            source, work = Path(tmp) / 'source', Path(tmp) / 'build'
            board = self.make_reviewed_source(source)
            ps7 = board / 'adrv9363z7020_bd.tcl'
            ps7.write_text(ps7.read_text().replace('MIO 47', 'MIO 7'))
            with patch.object(vendor_sources, 'checked', return_value=source), \
                    patch.object(vendor_sources, 'export') as export, \
                    patch.object(hardware.subprocess, 'run'):
                with self.assertRaisesRegex(ValueError, 'r5 PS'):
                    hardware.prepare_submodule(work, dict(commit='reviewed', base_commit='original'))
            export.assert_not_called()
            self.assertFalse(work.exists())

    def test_reviewed_old_r5_handoff_keeps_its_original_commit_identity(self):
        import hardware_handoff
        pin = dict(hdl=dict(commit='new-pin', base_commit='old-pin', source_mode='submodule'))
        prep = dict(evidence='VERIFIED_SOURCE_PREPARATION', uart='UART0/MIO14-15',
                    package_source='clg400', ps_alignment='TEZUKA_50MHZ_3V3_2V5_ENET_MIO46',
                    rev5_peripherals='USB_MIO47_SD_CD_DISABLED', tcxo_timing=True,
                    source_commit='old-pin')
        with patch.object(hardware_handoff, 'read', return_value=pin):
            hardware_handoff.require_r5(prep)
            self.assertEqual(prep['source_commit'], 'old-pin')
            hardware_handoff.require_r5(dict(prep, source_commit='new-pin'))
            with self.assertRaises(ValueError):
                hardware_handoff.require_r5(dict(prep, source_commit='unknown'))
            with self.assertRaises(ValueError):
                hardware_handoff.require_r5(dict(prep, tcxo_timing=False))

    def test_vendor_environment_uses_only_selected_tools_and_local_dependencies(self):
        function = getattr(hardware, 'vendor_environment', None)
        self.assertIsNotNone(function, 'reproducible vendor environment is missing')
        env = function(Path('/new/Xilinx'), Path('/new/deps'), Path('/new/build'), 4)
        self.assertEqual(env['XILINX_VIVADO'], '/new/Xilinx/Vivado/2022.2')
        self.assertEqual(env['HOME'], '/new/build/home')
        self.assertEqual(env['LOCPATH'], '/new/deps/locales')
        self.assertEqual(env['LD_LIBRARY_PATH'], '/new/deps/local/lib/x86_64-linux-gnu')
        self.assertEqual(env['ADI_MAX_OOC_JOBS'], '4')
        self.assertNotIn('/mnt/oldlinux-ro', ':'.join(env.values()))

    def test_version_probe_rejects_zero_exit_loader_failure(self):
        function = getattr(hardware, 'check_tool_output', None)
        self.assertIsNotNone(function, 'vendor output validation is missing')
        with self.assertRaisesRegex(ValueError, 'runtime'):
            function(0, 'Vivado v2022.2\nerror while loading shared libraries: libtinfo.so.5', 'Vivado v2022.2')
        self.assertTrue(function(0, 'Vivado v2022.2 (64-bit)\n', 'Vivado v2022.2'))

    def test_runtime_probe_uses_headless_xsct_like_the_fsbl_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'probe'
            outputs = [SimpleNamespace(returncode=0, stdout='Vivado v2022.2\n'),
                       SimpleNamespace(returncode=0, stdout='2022.2\n')]
            with patch.object(hardware.subprocess, 'run', side_effect=outputs) as run:
                hardware.tool_probe(work, Path('/new/Xilinx'), Path('/new/deps'))
            xsct_command = run.call_args_list[1].args[0]
            self.assertIn('-nodisp', xsct_command)
            self.assertEqual(xsct_command[-2:], ['-eval', 'puts [version]'])
            self.assertNotIn('-version', xsct_command)

    def test_build_refuses_to_overwrite_an_existing_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            p = work / 'hdl/projects/libresdr'
            p.mkdir(parents=True)
            (p / 'libresdr.xpr').write_text('existing project')
            function = getattr(hardware, 'build', None)
            self.assertIsNotNone(function, 'complete hardware build entry is missing')
            with self.assertRaisesRegex(FileExistsError, 'preserved'):
                function(work, Path('/no/tools'), Path('/no/deps'), 4)
            self.assertEqual((p / 'libresdr.xpr').read_text(), 'existing project')

    def test_timing_review_retains_negative_slack_and_all_coverage_counts(self):
        report = '''1. checking no_clock (0)
4. checking unconstrained_internal_endpoints (0)
5. checking no_input_delay (10)
6. checking no_output_delay (16)
    WNS(ns) TNS(ns) TNS Failing Endpoints TNS Total Endpoints WHS(ns) THS(ns) THS Failing Endpoints THS Total Endpoints WPWS(ns) TPWS(ns) TPWS Failing Endpoints TPWS Total Endpoints
    ------- ------ -------------------- ------------------- ------- ------ -------------------- ------------------- -------- -------- --------------------- --------------------
    -1.804 -42.410 80 48090 -4.520 -37.162 35 48012 0.264 0.000 0 23328
'''
        function = getattr(hardware, 'timing_report', None)
        self.assertIsNotNone(function, 'timing report parser is missing')
        result = function(report)
        self.assertFalse(result['internal_timing_pass'])
        self.assertEqual(result['wns_ns'], -1.804)
        self.assertEqual(result['whs_ns'], -4.520)
        self.assertEqual(result['coverage_counts'], dict(no_clock=0,
            unconstrained_internal_endpoints=0, no_input_delay=10, no_output_delay=16))

    def test_timing_review_rejects_missing_reports_instead_of_assuming_zero(self):
        function = getattr(hardware, 'timing_report', None)
        self.assertIsNotNone(function, 'timing report parser is missing')
        with self.assertRaisesRegex(ValueError, 'timing'):
            function('All user specified timing constraints are met.\n')

    def test_timing_review_requires_zero_failures_even_when_slack_rounds_to_zero(self):
        header = '''checking no_clock (0)
checking unconstrained_internal_endpoints (0)
checking no_input_delay (10)
checking no_output_delay (16)
WNS(ns) TNS(ns) TNS Failing Endpoints TNS Total Endpoints WHS(ns) THS(ns) THS Failing Endpoints THS Total Endpoints WPWS(ns) TPWS(ns) TPWS Failing Endpoints TPWS Total Endpoints
------- ------ -------------------- ------------------- ------- ------ -------------------- ------------------- -------- -------- --------------------- --------------------
'''
        values = ['0.000', '0.000', '0', '48090', '0.000', '0.000', '0', '48004', '0.000', '0.000', '0', '23328']
        self.assertTrue(hardware.timing_report(header + ' '.join(values))['internal_timing_pass'])
        for failing_column in (2, 6, 10):
            with self.subTest(failing_column=failing_column):
                failed = values.copy()
                failed[failing_column] = '1'
                self.assertFalse(hardware.timing_report(header + ' '.join(failed))['internal_timing_pass'])


if __name__ == "__main__":
    unittest.main()
