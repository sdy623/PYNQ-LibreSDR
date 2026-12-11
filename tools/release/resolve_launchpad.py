#!/usr/bin/env python3
"""Resolve only source versions absent from the signed current Ubuntu indexes."""
import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode, urlsplit, unquote
import ubuntu_sources as u


def resolve(plan_path, cache, output):
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    errors = list(plan['errors'])
    result = u.report(plan['sources'], plan['indexes'], errors)
    for package in plan['sources']:
        if package.get('files'):
            continue
        source, version = package['source'], package['version']
        folder = cache / source / version.replace(':', '%3A')
        try:
            query = urlencode({'ws.op': 'getPublishedSources', 'source_name': source,
                               'version': version, 'exact_match': 'true',
                               'distro_series': 'https://api.launchpad.net/devel/ubuntu/jammy'})
            lookup_url = 'https://api.launchpad.net/devel/ubuntu/+archive/primary?' + query
            metadata = folder / 'publication.json'
            u.checked_download(lookup_url, metadata)
            publications = json.loads(metadata.read_text(encoding='utf-8'))['entries']
            exact = [p for p in publications if p['source_package_name'] == source and p['source_package_version'] == version]
            if not exact:
                raise ValueError('no exact Jammy source publication')
            publication = exact[0]
            list_url = publication['self_link'] + '?ws.op=sourceFileUrls'
            links = folder / 'files.json'
            u.checked_download(list_url, links)
            urls = json.loads(links.read_text(encoding='utf-8'))
            by_name = {unquote(urlsplit(url).path.rsplit('/', 1)[-1]): url for url in urls}
            dscs = [name for name in by_name if name.endswith('.dsc')]
            if len(dscs) != 1:
                raise ValueError('expected one source control file')
            dsc_name = dscs[0]
            dsc = folder / dsc_name
            u.checked_download(by_name[dsc_name], dsc)
            fields = next(u.paragraphs(u.unsigned_text(dsc.read_text(encoding='utf-8'))))
            if fields['Source'] != source or fields['Version'] != version:
                raise ValueError('source control identity mismatch')
            checksums = u.sums(fields['Checksums-Sha256'])
            files = []
            for name, values in checksums.items():
                if name not in by_name or Path(name).name != name:
                    raise ValueError('control file references missing or unsafe source file')
                files.append({'name': name, 'url': by_name[name], **values,
                              'checksum_basis': 'OFFICIAL_LAUNCHPAD_DSC'})
            files.append({'name': dsc_name, 'url': by_name[dsc_name], 'size': dsc.stat().st_size,
                          'sha256': hashlib.sha256(dsc.read_bytes()).hexdigest(),
                          'checksum_basis': 'RECORDED_TLS_DSC_TRANSFER'})
            package.update({'corresponding_source': 'LOCATED_EXACT_VERSION',
                            'publication': publication['self_link'], 'publication_status': publication['status'],
                            'dsc_signature': 'NOT_VERIFIED; official HTTPS source publication anchors this control file',
                            'files': files})
            print('resolved', source, version, len(files), flush=True)
        except Exception as exc:
            errors.append({'source': source, 'version': version, 'error': str(exc)})
        result = u.report(plan['sources'], plan['indexes'], errors)
        u.save(output, result)
    u.save(output, result)
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan', type=Path, required=True)
    cli.add_argument('--cache', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    result = resolve(args.plan, args.cache, args.output)
    print(json.dumps({k: v for k, v in result.items() if k not in ('sources', 'indexes')}, indent=2))
    if result['missing_sources']:
        raise SystemExit(1)
