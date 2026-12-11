import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import ubuntu_sources as u


class SourceCollectionTests(unittest.TestCase):
    def test_fetch_cli_returns_failure_for_partial_delivery(self):
        with patch('sys.argv', ['collector', 'fetch', '--plan', 'p', '--output', 'o', '--max-gib', '1']), \
             patch.object(u, 'fetch', return_value={'status': 'PARTIAL_SOURCE_DOWNLOADS', 'sources': []}), \
             patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(u.main(), 1)

    def test_composer_binary_inventory_groups_exact_source_versions(self):
        items = [{'package': name, 'version': 'binary-1', 'architecture': arch,
                  'source': 'shared', 'source_version': version}
                 for name, arch, version in [('a', 'armhf', '2:1'), ('b', 'all', '2:1'), ('c', 'armhf', '2:2')]]
        result = u.source_inventory({'packages': items})
        self.assertEqual([(x['source'], x['version'], len(x['binaries'])) for x in result],
                         [('shared', '2:1', 2), ('shared', '2:2', 1)])

    def test_grouped_inventory_contract_is_preserved(self):
        rows = [{'source': 'one', 'version': '1', 'binaries': []}]
        self.assertIs(u.source_inventory({'sources': rows}), rows)

    def test_deb822_continuations_and_multiple_records(self):
        records = list(u.paragraphs('Package: a\nFiles:\n abc\n def\n\nPackage: b\n'))
        self.assertEqual(records, [{'Package': 'a', 'Files': '\nabc\ndef'}, {'Package': 'b'}])

    def test_bad_field_rejected(self):
        with self.assertRaises(ValueError):
            list(u.paragraphs('Package: a\nPackage: b\n'))

    def test_signed_envelope_and_dash_escaping(self):
        self.assertEqual(u.unsigned_text('-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\nPackage: a\n- -x\n-----BEGIN PGP SIGNATURE-----\na'), 'Package: a\n-x')

    def test_transfer_manifest_contains_dsc(self):
        entry = {'Directory': 'pool/main/a/a', 'Checksums-Sha256': '\n' + 'a'*64 + ' 42 a_1.dsc\n' + 'b'*64 + ' 12 a_1.tar.xz'}
        files = u.source_files(entry, 'https://example.invalid/Sources.xz')['files']
        self.assertEqual(files[0]['url'], u.ARCHIVE + 'pool/main/a/a/a_1.dsc')
        self.assertEqual(sum(x['size'] for x in files), 54)

    def test_unsafe_names_rejected(self):
        with self.assertRaises(ValueError):
            u.sums('a'*64 + ' 12 ../secret')

    def test_exact_version_gap_not_upgraded(self):
        packages = [{'source': 'a', 'version': '1'}, {'source': 'a', 'version': '2', 'files': [{'url': 'x', 'size': 12}]}]
        result = u.report(packages, [], [])
        self.assertEqual((result['located_sources'], result['missing_sources']), (1, 1))
        self.assertEqual(result['download_bytes'], 12)

    def test_valid_download_and_resume(self):
        expected = {'size': 3, 'sha256': hashlib.sha256(b'abc').hexdigest()}
        with tempfile.TemporaryDirectory() as d, patch.object(u.urllib.request, 'urlopen', return_value=io.BytesIO(b'abc')) as request:
            path = Path(d) / 'a.dsc'
            u.checked_download('https://example.invalid/a', path, expected)
            u.checked_download('https://example.invalid/a', path, expected)
            self.assertEqual(path.read_bytes(), b'abc')
            self.assertEqual(request.call_count, 1)

    def test_bad_download_keeps_partial_and_fails(self):
        expected = {'size': 3, 'sha256': hashlib.sha256(b'abc').hexdigest()}
        with tempfile.TemporaryDirectory() as d, patch.object(u.urllib.request, 'urlopen', return_value=io.BytesIO(b'ab')):
            path = Path(d) / 'a.dsc'
            with self.assertRaises(ValueError):
                u.checked_download('https://example.invalid/a', path, expected)
            self.assertFalse(path.exists())
            self.assertEqual(path.with_name('a.dsc.partial').read_bytes(), b'ab')

    def test_free_space_floor_prevents_network_request(self):
        with tempfile.TemporaryDirectory() as d, patch.object(u.urllib.request, 'urlopen') as request:
            with self.assertRaises(OSError):
                u.checked_download('https://example.invalid/a', Path(d) / 'a.dsc', {'size': 3, 'sha256': 'a'*64}, reserve=10**20)
            request.assert_not_called()

    def test_parallel_fetch_retains_exact_gaps_and_budget(self):
        packages = [{'source': 'a', 'version': '1', 'files': [{'name': 'a.dsc', 'url': 'x', 'size': 3}]},
                    {'source': 'b', 'version': '1', 'files': [{'name': 'b.dsc', 'url': 'y', 'size': 3}]},
                    {'source': 'c', 'version': '1'}]
        with tempfile.TemporaryDirectory() as d:
            plan = Path(d) / 'plan.json'
            plan.write_text(json.dumps({'installed_sources': 3, 'sources': packages}))
            def fake_fetch(package, output, reserve):
                return {'source': package['source'], 'version': package['version'],
                        'status': 'VERIFIED_OFFICIAL_SOURCE_FILES', 'files': package['files']}
            with patch.object(u, 'fetch_one', side_effect=fake_fetch):
                result = u.fetch(plan, Path(d) / 'out', 3, 0, jobs=2)
            self.assertEqual(result['complete_sources'], 1)
            self.assertEqual(result['verified_file_bytes'], 3)
            self.assertEqual(result['status'], 'PARTIAL_SOURCE_DOWNLOADS')
            self.assertEqual({r['source']: r['status'] for r in result['sources']},
                             {'a': 'VERIFIED_OFFICIAL_SOURCE_FILES', 'b': 'PENDING_DOWNLOAD_BUDGET',
                              'c': 'PENDING_EXACT_VERSION_METADATA'})


if __name__ == '__main__':
    unittest.main()
