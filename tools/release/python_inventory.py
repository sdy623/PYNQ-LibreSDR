#!/usr/bin/env python3
"""Read installed distribution metadata without executing target Python code."""
import argparse
import importlib.metadata
import json
from pathlib import Path
import tarfile
from urllib.parse import urlsplit


def public_origin(value):
    url = urlsplit(value)
    public = (url.scheme == 'https' and url.hostname == 'github.com'
              and not url.username and not url.password and not url.query and not url.fragment)
    return value if public else 'LOCAL_OR_UNREVIEWED_ORIGIN'


def inventory(root, output, notices, origins_output=None):
    root = root.resolve()
    site_paths = sorted(set(root.glob('usr/local/share/pynq-venv/lib/python*/site-packages')) |
                        set(root.glob('usr/local/lib/python*/dist-packages')) |
                        set(root.glob('usr/local/lib/python*/site-packages')) |
                        set(root.glob('usr/lib/python*/dist-packages')))
    entries, licenses, errors, origins = [], set(), [], []
    for site in site_paths:
        for dist in importlib.metadata.distributions(path=[str(site)]):
            try:
                metadata = dist.metadata
                folder = Path(dist._path)
                relative = '/' + str(folder.relative_to(root))
                if not dist.name or not dist.version:
                    raise ValueError('missing installed package name/version: ' + relative)
                files = []
                candidates = set(folder.rglob('*') if folder.is_dir() else [])
                candidates.update(Path(dist.locate_file(item)) for item in (dist.files or []))
                for item in candidates:
                    if item.is_file() and not item.is_symlink() and any(part in item.name.lower() for part in ('license', 'copying', 'copyright', 'notice')):
                        resolved = item.resolve()
                        if resolved.is_relative_to(root):
                            files.append('/' + str(resolved.relative_to(root)))
                            licenses.add(resolved)
                direct = folder / 'direct_url.json'
                if direct.is_file():
                    value = json.loads(direct.read_text(encoding='utf-8'))
                    origins.append({'metadata_path': relative, 'vcs_info': value.get('vcs_info'),
                                    'origin': public_origin(value.get('url', ''))})
                entries.append({'name': dist.name, 'version': dist.version,
                                'metadata_path': relative,
                                'license_metadata': metadata.get('License'),
                                'license_classifiers': [v for v in metadata.get_all('Classifier', []) if v.startswith('License ::')],
                                'notice_paths': sorted(set(files)),
                                'corresponding_source': 'PENDING_PYTHON_DISTRIBUTION_PROVENANCE'})
            except Exception as exc:
                errors.append(str(exc))
    result = {'evidence': 'VERIFIED_INSTALLED_PYTHON_DISTRIBUTION_METADATA',
              'scope': 'Metadata only; no target modules executed. Debian-owned and venv distributions may coexist.',
              'site_paths': ['/' + str(p.relative_to(root)) for p in site_paths],
              'distribution_records': len(entries), 'errors': errors,
              'distributions': sorted(entries, key=lambda x: (x['name'].lower(), x['metadata_path']))}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + '\n')
    if origins_output:
        origins_output.parent.mkdir(parents=True, exist_ok=True)
        origins_output.write_text(json.dumps(origins, indent=2) + '\n')
    notices.parent.mkdir(parents=True, exist_ok=True)
    if notices.exists():
        raise FileExistsError('preserve existing notices: ' + str(notices))
    with tarfile.open(notices, 'w:gz') as archive:
        for item in sorted(licenses):
            header = tarfile.TarInfo(str(item.relative_to(root)))
            header.size = item.stat().st_size
            header.mode = 0o644
            with item.open('rb') as stream:
                archive.addfile(header, stream)
    print(json.dumps({'distribution_records': len(entries), 'notice_files': len(licenses),
                      'notice_bytes': notices.stat().st_size, 'errors': errors}, indent=2))
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--root', required=True, type=Path)
    cli.add_argument('--output', required=True, type=Path)
    cli.add_argument('--notices', required=True, type=Path)
    cli.add_argument('--origins', type=Path)
    args = cli.parse_args()
    inventory(args.root, args.output, args.notices, args.origins)
