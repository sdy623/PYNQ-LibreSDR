#!/usr/bin/env python3
"""Collect exact Ubuntu source packages without changing APT or the target image.

The plan is matched against signed Ubuntu Sources indexes, never against the
latest version of a similarly named package. Download checks are transfer
integrity checks against those indexes. Unknown versions remain explicit gaps.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import lzma
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import urllib.request

ARCHIVE = 'https://archive.ubuntu.com/ubuntu/'
COMPONENTS = ('main', 'restricted', 'universe', 'multiverse')
KEYRING = '/usr/share/keyrings/ubuntu-archive-keyring.gpg'
GIB = 1024 ** 3


def paragraphs(text):
    result, key = {}, None
    for line in text.splitlines() + ['']:
        if not line:
            if result:
                yield result
            result, key = {}, None
        elif line[0].isspace():
            if key is None:
                raise ValueError('continuation without a field')
            result[key] += '\n' + line[1:]
        else:
            key, sep, value = line.partition(':')
            if not sep or key in result:
                raise ValueError('malformed or duplicate field: ' + key)
            result[key] = value.lstrip()


def unsigned_text(text):
    if not text.startswith('-----BEGIN PGP SIGNED MESSAGE-----'):
        return text
    body = text.split('\n\n', 1)[1].split('-----BEGIN PGP SIGNATURE-----', 1)[0]
    return '\n'.join(line[2:] if line.startswith('- ') else line for line in body.splitlines())


def sums(value):
    result = {}
    for line in value.splitlines():
        if not line.strip():
            continue
        digest, size, name = line.split()
        path = PurePosixPath(name)
        if path.is_absolute() or '..' in path.parts or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('unsafe or invalid checksum entry')
        result[name] = {'sha256': digest, 'size': int(size)}
    return result


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.new')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(path)


def checked_download(url, path, expected=None, reserve=0, unpinned_limit=8 * 1024 * 1024):
    """Retain failed partials; never accept a truncated or mismatched artifact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + '.partial')
    if path.exists():
        if expected is None:
            return
        h = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                h.update(block)
        if path.stat().st_size != expected['size'] or h.hexdigest() != expected['sha256']:
            raise ValueError('existing file fails the official checksum: ' + str(path))
        return
    if partial.exists():
        raise FileExistsError('failed partial retained; inspect before retry: ' + str(partial))
    expected_size = expected['size'] if expected else 0
    if shutil.disk_usage(path.parent).free < reserve + expected_size:
        raise OSError('insufficient space above the reserved floor')
    request = urllib.request.Request(url, headers={'User-Agent': 'PYNQ-LibreSDR-source-collector/1'})
    h, size = hashlib.sha256(), 0
    with urllib.request.urlopen(request, timeout=45) as response, partial.open('xb') as output:
        for block in iter(lambda: response.read(1024 * 1024), b''):
            size += len(block)
            if expected and size > expected_size:
                raise ValueError('download exceeds official size: ' + url)
            if not expected and size > unpinned_limit:
                raise ValueError('unexpectedly large metadata response')
            if shutil.disk_usage(path.parent).free < reserve + len(block):
                raise OSError('reserved free-space floor reached')
            output.write(block)
            h.update(block)
    if expected and (size != expected_size or h.hexdigest() != expected['sha256']):
        raise ValueError('download differs from official checksum: ' + url)
    partial.replace(path)


def source_files(record, index_url):
    directory = record['Directory']
    folder = PurePosixPath(directory)
    if folder.is_absolute() or '..' in folder.parts:
        raise ValueError('unsafe source directory')
    files = []
    for name, value in sums(record['Checksums-Sha256']).items():
        if PurePosixPath(name).name != name:
            raise ValueError('unexpected nested source filename')
        files.append({'name': name, 'url': ARCHIVE + directory + '/' + name, **value})
    if not any(x['name'].endswith('.dsc') for x in files):
        raise ValueError('source index lacks .dsc')
    return {'index': index_url, 'directory': directory, 'files': files}


def source_inventory(data):
    """Accept composer binary output and the existing grouped source format."""
    if 'sources' in data:
        return data['sources']
    grouped = {}
    for package in data['packages']:
        key = (package['source'], package['source_version'])
        row = grouped.setdefault(key, {'source': key[0], 'version': key[1], 'binaries': []})
        row['binaries'].append({k: package[k] for k in ('package', 'version', 'architecture')})
    return [grouped[key] for key in sorted(grouped)]


def plan(inventory, cache, destination, pockets, keyring=KEYRING):
    data = json.loads(inventory.read_text(encoding='utf-8'))
    wanted = {(x['source'], x['version']): dict(x) for x in source_inventory(data)}
    indexes, errors = [], []
    for pocket in pockets:
        if pocket not in ('jammy', 'jammy-updates', 'jammy-security', 'jammy-backports'):
            raise ValueError('only Jammy source indexes are allowed')
        release = cache / pocket / 'InRelease'
        url = ARCHIVE + 'dists/' + pocket + '/InRelease'
        try:
            checked_download(url, release)
            signature = subprocess.run(['gpgv', '--keyring', str(keyring), str(release)],
                                       text=True, capture_output=True)
            (release.parent / 'signature.txt').write_text(signature.stdout + signature.stderr)
            if signature.returncode:
                raise ValueError('Ubuntu InRelease signature failed: ' + pocket)
            fields = next(paragraphs(unsigned_text(release.read_text(encoding='utf-8'))))
            if fields.get('Origin') != 'Ubuntu' or fields.get('Suite') != pocket:
                raise ValueError('wrong Ubuntu archive identity')
            checksums = sums(fields['SHA256'])
            for component in COMPONENTS:
                relative = component + '/source/Sources.xz'
                file = cache / pocket / component / 'Sources.xz'
                index_url = ARCHIVE + 'dists/' + pocket + '/' + relative
                checked_download(index_url, file, checksums[relative])
                indexes.append({'url': index_url, **checksums[relative],
                                'signature': 'VERIFIED_UBUNTU_ARCHIVE_KEYRING'})
                with lzma.open(file, 'rt', encoding='utf-8') as stream:
                    for item in paragraphs(stream.read()):
                        key = (item['Package'], item['Version'])
                        if key in wanted and 'files' not in wanted[key]:
                            wanted[key].update(source_files(item, index_url))
                            wanted[key]['corresponding_source'] = 'LOCATED_EXACT_VERSION'
        except Exception as exc:
            errors.append({'pocket': pocket, 'error': str(exc)})
        print('indexed', pocket, sum('files' in x for x in wanted.values()), 'of', len(wanted), flush=True)
        result = report(wanted.values(), indexes, errors)
        save(destination, result)
    return result


def report(packages, indexes, errors):
    packages = sorted(packages, key=lambda x: (x['source'], x['version']))
    located = [x for x in packages if 'files' in x]
    unique = {f['url']: f for p in located for f in p['files']}
    return {'schema': 1, 'scope': 'DPKG_SOURCE_PACKAGES_ONLY',
            'installed_sources': len(packages), 'located_sources': len(located),
            'missing_sources': len(packages) - len(located),
            'unique_files': len(unique), 'download_bytes': sum(x['size'] for x in unique.values()),
            'indexes': indexes, 'errors': errors, 'sources': packages}


def fetch_one(package, output, reserve):
    row = {'source': package['source'], 'version': package['version']}
    files = package['files']
    folder = output / 'pool' / package['source'] / package['version'].replace(':', '%3A')
    missing_cost = sum(x['size'] for x in files if not (folder / x['name']).exists())
    if shutil.disk_usage(output).free < reserve + missing_cost:
        row['status'] = 'PENDING_STORAGE_FLOOR'
        return row
    try:
        for item in files:
            checked_download(item['url'], folder / item['name'], item, reserve)
        row['status'] = 'VERIFIED_OFFICIAL_SOURCE_FILES'
        row['files'] = files
        row['directory'] = str(folder.relative_to(output))
    except Exception as exc:
        row['status'] = 'PENDING_DOWNLOAD_ERROR'
        row['error'] = str(exc)
    return row


def fetch(plan_path, output, max_bytes, reserve, jobs=4):
    source_plan = json.loads(plan_path.read_text(encoding='utf-8'))
    output.mkdir(parents=True, exist_ok=True)
    receipt = {'scope': source_plan.get('scope', 'DPKG_SOURCE_PACKAGES_ONLY'), 'download_budget_bytes': max_bytes,
               'reserve_bytes': reserve, 'sources': [], 'complete_sources': 0,
               'verified_file_bytes': 0, 'errors': []}
    planned = 0
    selected = []
    for package in source_plan['sources']:
        row = {'source': package['source'], 'version': package['version']}
        files = package.get('files', [])
        if not files:
            row['status'] = package.get('status', 'PENDING_EXACT_VERSION_METADATA')
        else:
            cost = sum(x['size'] for x in files)
            if planned + cost > max_bytes:
                row['status'] = 'PENDING_DOWNLOAD_BUDGET'
            else:
                selected.append(package)
                planned += cost
                continue
        receipt['sources'].append(row)
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        pending = [executor.submit(fetch_one, package, output, reserve) for package in selected]
        for future in as_completed(pending):
            row = future.result()
            if row['status'] == 'VERIFIED_OFFICIAL_SOURCE_FILES':
                receipt['complete_sources'] += 1
                receipt['verified_file_bytes'] += sum(x['size'] for x in row['files'])
            elif row['status'] == 'PENDING_DOWNLOAD_ERROR':
                receipt['errors'].append(row.copy())
            receipt['sources'].append(row)
            save(output / 'receipt.json', receipt)
            print(receipt['complete_sources'], row['source'], row['status'], flush=True)
    finalize_receipt(source_plan, receipt)
    save(output / 'receipt.json', receipt)
    return receipt


def finalize_receipt(source_plan, receipt):
    receipt['planned_download_sources'] = sum(bool(p.get('files')) for p in source_plan['sources'])
    receipt['external_source_deliveries'] = [p for p in source_plan['sources'] if p.get('status') == 'COVERED_BY_MAIN_GIT_SOURCE_DELIVERY']
    receipt['unlocated_sources'] = [{'source': p['source'], 'version': p['version']}
                                   for p in source_plan['sources'] if not p.get('files') and p.get('status') != 'COVERED_BY_MAIN_GIT_SOURCE_DELIVERY']
    complete = receipt['complete_sources'] == receipt['planned_download_sources'] and not receipt['unlocated_sources']
    receipt['status'] = 'VERIFIED_PLANNED_SOURCE_DOWNLOADS' if complete else 'PARTIAL_SOURCE_DOWNLOADS'


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='command', required=True)
    p = commands.add_parser('plan')
    p.add_argument('--inventory', type=Path, required=True)
    p.add_argument('--cache', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--pockets', nargs='+', default=['jammy', 'jammy-updates', 'jammy-security'])
    p.add_argument('--keyring', default=KEYRING)
    f = commands.add_parser('fetch')
    f.add_argument('--plan', type=Path, required=True)
    f.add_argument('--output', type=Path, required=True)
    f.add_argument('--max-gib', type=float, required=True)
    f.add_argument('--reserve-gib', type=float, default=4)
    f.add_argument('--jobs', type=int, choices=range(1, 9), default=4)
    args = cli.parse_args()
    if args.command == 'plan':
        result = plan(args.inventory, args.cache, args.output, args.pockets, args.keyring)
        print(json.dumps({k: v for k, v in result.items() if k not in ('sources', 'indexes')}, indent=2))
    else:
        result = fetch(args.plan, args.output, int(args.max_gib * GIB), int(args.reserve_gib * GIB), args.jobs)
        print(json.dumps({k: v for k, v in result.items() if k != 'sources'}, indent=2))

    return 1 if args.command == 'fetch' and result['status'] != 'VERIFIED_PLANNED_SOURCE_DOWNLOADS' else 0


if __name__ == '__main__':
    raise SystemExit(main())
