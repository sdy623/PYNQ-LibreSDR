#!/usr/bin/env python3
"""Make independent tar assets, never splitting a complete source package."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import shutil
import tarfile
import ubuntu_sources as u


def group_packages(packages, max_bytes):
    groups, current, size = [], [], 0
    # JSON manifests, tar end blocks and optional long-name headers.
    payload_limit = max_bytes - 1024 * 1024
    for package in sorted(packages, key=lambda p: (p['source'], p['version'])):
        cost = sum(((f['size'] + 511) // 512 + 4) * 512 for f in package['files'])
        if cost > payload_limit:
            raise ValueError('one complete source package exceeds asset limit: ' + package['source'])
        if current and size + cost > payload_limit:
            groups.append(current)
            current, size = [], 0
        current.append(package)
        size += cost
    if current:
        groups.append(current)
    return groups


def member_name(package, file):
    return 'sources/' + package['source'] + '/' + package['version'].replace(':', '%3A') + '/' + file['name']


class DigestReader:
    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()

    def read(self, size=-1):
        block = self.stream.read(size)
        self.digest.update(block)
        return block


def verify_archive(path, packages, expected_manifest):
    expected = {member_name(p, f): f for p in packages for f in p['files']}
    seen = set()
    with path.open('rb') as raw:
        reader = DigestReader(raw)
        with tarfile.open(fileobj=reader, mode='r|') as archive:
            for member in archive:
                if not member.isfile() or member.name in seen:
                    raise ValueError('unexpected member type or duplicate')
                seen.add(member.name)
                stream = archive.extractfile(member)
                if member.name == 'source-manifest.json':
                    if stream.read() != expected_manifest:
                        raise ValueError('embedded source manifest differs')
                else:
                    item = expected.get(member.name)
                    if item is None or member.size != item['size']:
                        raise ValueError('unexpected source file or size')
                    digest = hashlib.sha256()
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(block)
                    if digest.hexdigest() != item['sha256']:
                        raise ValueError('source payload checksum mismatch: ' + member.name)
        for _ in iter(lambda: reader.read(1024 * 1024), b''):
            pass
    if seen != set(expected) | {'source-manifest.json'}:
        raise ValueError('missing source files')
    return reader.digest.hexdigest()


def pack(plan_path, receipt_path, pool_root, output, prefix, max_bytes, reserve):
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
    verified = {(p['source'], p['version']): p for p in receipt['sources']
                if p['status'] == 'VERIFIED_OFFICIAL_SOURCE_FILES'}
    gaps = [p for p in plan['sources'] if not p.get('files') and p.get('status') != 'COVERED_BY_MAIN_GIT_SOURCE_DELIVERY']
    if gaps:
        raise ValueError('unresolved source versions remain in the plan')
    packages = [p for p in plan['sources'] if p.get('files')]
    for package in packages:
        row = verified.get((package['source'], package['version']))
        if not row or row['files'] != package['files']:
            raise ValueError('missing matching download receipt for ' + package['source'])
    groups = group_packages(packages, max_bytes)
    output.mkdir(parents=True, exist_ok=True)
    result = {'scope': plan['scope'], 'status': 'IN_PROGRESS', 'archives': [],
              'source_packages': len(packages), 'planned_archives': len(groups),
              'grouping': 'Each source package is complete in one independently extractable tar.'}
    record = output / (prefix + '-archives.json')
    if record.exists():
        raise FileExistsError('existing packaging receipt preserved: ' + str(record))
    for index, group in enumerate(groups, 1):
        path = output / (prefix + '-' + str(index).zfill(2) + '.tar')
        payload_size = sum(f['size'] for p in group for f in p['files'])
        if shutil.disk_usage(output).free < reserve + payload_size + 1024 * 1024:
            result['status'] = 'PENDING_STORAGE_FLOOR'
            result['next_group'] = index
            u.save(record, result)
            raise OSError('packaging needs space above the reserved floor')
        manifest = {'scope': plan['scope'], 'group': index, 'total_groups': len(groups),
                    'sources': group}
        manifest_bytes = (json.dumps(manifest, indent=2) + '\n').encode('utf-8')
        with tarfile.open(path, 'x', format=tarfile.PAX_FORMAT) as archive:
            header = tarfile.TarInfo('source-manifest.json')
            header.size = len(manifest_bytes)
            header.mode = 0o644
            archive.addfile(header, io.BytesIO(manifest_bytes))
            for package in group:
                source_dir = pool_root / 'pool' / package['source'] / package['version'].replace(':', '%3A')
                for item in package['files']:
                    file = source_dir / item['name']
                    if file.is_symlink() or file.stat().st_size != item['size']:
                        raise ValueError('source file changed before packaging')
                    header = tarfile.TarInfo(member_name(package, item))
                    header.size = item['size']
                    header.mode = 0o644
                    with file.open('rb') as stream:
                        archive.addfile(header, stream)
        if path.stat().st_size >= max_bytes:
            raise ValueError('asset exceeded the selected size bound')
        digest = verify_archive(path, group, manifest_bytes)
        result['archives'].append({'file': path.name, 'bytes': path.stat().st_size, 'sha256': digest,
                                   'sources': [{'source': p['source'], 'version': p['version']} for p in group],
                                   'source_packages': len(group), 'source_files': sum(len(p['files']) for p in group),
                                   'status': 'VERIFIED_SOURCE_ARCHIVE_FULL_PAYLOAD'})
        u.save(record, result)
        print(path.name, path.stat().st_size, len(group), 'VERIFIED', flush=True)
    result['status'] = 'VERIFIED_COMPLETE_PLANNED_SOURCE_ARCHIVES'
    u.save(record, result)
    checksum_path = output / (prefix + '-SHA256SUMS')
    with checksum_path.open('x', encoding='utf-8', newline='\n') as stream:
        for row in result['archives']:
            stream.write(row['sha256'] + '  ' + row['file'] + '\n')
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan', type=Path, required=True)
    cli.add_argument('--receipt', type=Path, required=True)
    cli.add_argument('--pool-root', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--prefix', required=True)
    cli.add_argument('--max-gib', type=float, default=1)
    cli.add_argument('--reserve-gib', type=float, default=4)
    args = cli.parse_args()
    pack(args.plan, args.receipt, args.pool_root, args.output, args.prefix,
         int(args.max_gib * u.GIB), int(args.reserve_gib * u.GIB))
