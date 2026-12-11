#!/usr/bin/env python3
"""Locate upstream source releases for the extra PYNQ venv distributions."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
from urllib.parse import quote
import ubuntu_sources as u

TAGGED = {
    # Peeled commits verified with git ls-remote --tags on 2026-12-11.
    ('gtts', '2.2.4'): ('pndurette/gTTS', 'v2.2.4', 'd57db26b60286e7f684d32e305757d5587005eee'),
    ('speechrecognition', '3.8.1'): ('Uberi/speech_recognition', '3.8.1', 'b24d05772828a895671c29dfb4f341ea55ee8e58'),
}


def one(package, origin, cache, external):
    name, version = package['name'], package['version']
    row = {'source': 'python-' + name.lower(), 'name': name, 'version': version,
           'metadata_path': package['metadata_path'], 'notice_paths': package['notice_paths']}
    try:
        if name.lower() in external:
            pin = external[name.lower()]
            if version != pin['version']:
                raise ValueError('installed version differs from the main source lock')
            row.update({'status': 'COVERED_BY_MAIN_GIT_SOURCE_DELIVERY',
                        'gitlink': pin['path'].removeprefix('../'), 'commit': pin['commit']})
            return row
        if (origin and origin.get('vcs_info')) or (name.lower(), version) in TAGGED:
            if (name.lower(), version) in TAGGED:
                repo, tag, commit = TAGGED[(name.lower(), version)]
                row['source_tag'] = tag
                state = 'LOCATED_UPSTREAM_TAG_FOR_INSTALLED_VERSION'
            else:
                commit = origin['vcs_info']['commit_id']
                if len(commit) != 40 or origin['origin'] not in ('https://github.com/Xilinx/PYNQ-Metadata.git', 'https://github.com/Xilinx/PYNQ-Utils.git'):
                    raise ValueError('unreviewed VCS source')
                repo = origin['origin'].removeprefix('https://github.com/').removesuffix('.git')
                state = 'LOCATED_RECORDED_VCS_COMMIT'
            url = 'https://codeload.github.com/' + repo + '/tar.gz/' + commit
            file = cache / (name + '-' + commit + '.tar.gz')
            u.checked_download(url, file, unpinned_limit=128 * 1024 * 1024)
            row.update({'status': state, 'vcs_commit': commit,
                        'files': [{'name': file.name, 'url': url, 'size': file.stat().st_size,
                                   'sha256': hashlib.sha256(file.read_bytes()).hexdigest(),
                                   'checksum_basis': 'RECORDED_OFFICIAL_GITHUB_TRANSFER'}]})
        else:
            url = 'https://pypi.org/pypi/' + quote(name, safe='') + '/' + quote(version, safe='') + '/json'
            file = cache / (name + '-' + version + '.json')
            u.checked_download(url, file)
            release = json.loads(file.read_text(encoding='utf-8'))
            if release['info']['version'] != version:
                raise ValueError('PyPI returned a different version')
            sources = [x for x in release['urls'] if x['packagetype'] == 'sdist']
            if not sources:
                raise ValueError('no source distribution for this PyPI version')
            row.update({'status': 'LOCATED_UPSTREAM_VERSION_SDIST', 'metadata_url': url,
                        'files': [{'name': x['filename'], 'url': x['url'], 'size': x['size'],
                                   'sha256': x['digests']['sha256'], 'checksum_basis': 'OFFICIAL_PYPI_JSON'}
                                  for x in sources]})
    except Exception as exc:
        row.update({'status': 'PENDING_SOURCE_PROVENANCE', 'error': str(exc)})
    return row


def plan(inventory, origins, cache, output, lock_path):
    packages = json.loads(inventory.read_text(encoding='utf-8'))['distributions']
    packages = [p for p in packages if '/pynq-venv/' in p['metadata_path']]
    origins = {x['metadata_path']: x for x in json.loads(origins.read_text(encoding='utf-8'))}
    lock = json.loads(lock_path.read_text(encoding='utf-8'))
    external = {'pynq': lock['pynq'], 'pyadi-iio': lock['iio_userspace']['pyadi_iio'],
                'pylibiio': lock['iio_userspace']['libiio']}
    rows = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(one, p, origins.get(p['metadata_path']), cache, external) for p in packages]
        for future in as_completed(futures):
            row = future.result()
            rows.append(row)
            print(row['name'], row['status'], flush=True)
    result = u.report(rows, [], [x for x in rows if 'error' in x])
    result['scope'] = 'PYNQ_VENV_UPSTREAM_SOURCE_ARCHIVES'
    result['main_git_delivery'] = sum(x['status'] == 'COVERED_BY_MAIN_GIT_SOURCE_DELIVERY' for x in rows)
    result['source_identity_limit'] = 'PyPI version metadata locates the upstream release; locally patched base files and bundled third-party assets require separate provenance review.'
    u.save(output, result)
    print(json.dumps({k: v for k, v in result.items() if k not in ('sources', 'indexes', 'errors')}, indent=2))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--inventory', type=Path, required=True)
    cli.add_argument('--origins', type=Path, required=True)
    cli.add_argument('--cache', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--lock', type=Path, required=True)
    args = cli.parse_args()
    plan(args.inventory, args.origins, args.cache, args.output, args.lock)
