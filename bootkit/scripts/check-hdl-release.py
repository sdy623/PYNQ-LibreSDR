#!/usr/bin/env python3
"""Compare the locked HDL commit with the reviewed r5 source transformation."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import hardware
import vendor_sources


def check():
    lock = json.loads((HERE / 'sources.lock.json').read_text(encoding="utf-8"))['hdl']
    source = vendor_sources.checked('hdl')
    base = lock['base_commit']
    if base != '5b9bcef97dec9202b1c5d43871a1ca2c543c0460':
        raise ValueError('r5 comparison requires the original LibreSDR baseline')

    def git(*args):
        return subprocess.check_output(['git', '-C', source, *args], text=True, encoding="utf-8").strip()

    existing = ('adrv9363z7020_bd.tcl', 'system_bd.tcl', 'system_project.tcl',
                'include/b205_ref_pll.v')
    added = ('bootkit_tcxo.xdc', 'bootkit_vio_compat.tcl')
    prefix = 'projects/libresdr/'
    expected_changes = {prefix + name for name in existing + added}
    docs = {prefix + 'YURI_R5.md', prefix + 'YURI_R5.zh-CN.md'}
    changed = set(git('diff', '--name-only', base, 'HEAD').splitlines())
    if changed != expected_changes | docs:
        raise ValueError('unexpected HDL changes: ' + repr(sorted(changed ^ (expected_changes | docs))))
    with tempfile.TemporaryDirectory() as directory:
        expected = Path(directory)
        for name in existing:
            target = expected / prefix / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = subprocess.check_output(['git', '-C', source, 'show', base + ':' + prefix + name])
            target.write_bytes(data)
        hardware.patch_board(expected, rev5_io_timing=True)
        hardware.patch_tool_compatibility(expected)
        hardware.patch_tcxo_timing(expected)
        for name in existing + added:
            if (expected / prefix / name).read_text(encoding="utf-8") != (source / prefix / name).read_text(encoding="utf-8"):
                raise ValueError('released source differs from reviewed r5 transformation: ' + name)
    return dict(evidence='VERIFIED_HDL_SOURCE_R5_EQUIVALENCE',
                source_commit=git('rev-parse', 'HEAD'), base_commit=base,
                parent_commit=git('rev-parse', 'HEAD^'),
                source_files=sorted(expected_changes), source_texts_equal=True,
                additional_changes=sorted(docs), history_commits=int(git('rev-list', '--count', 'HEAD')),
                vivado_rebuild='NOT_RUN', board_validation='PENDING')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = check()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
