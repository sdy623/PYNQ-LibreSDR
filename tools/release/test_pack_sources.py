import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import pack_sources as p


class PackagingTests(unittest.TestCase):
    def test_unresolved_source_version_prevents_packaging(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'plan.json').write_text(json.dumps({'scope': 'TEST', 'sources': [{'source': 'missing', 'version': '1'}]}))
            (root / 'receipt.json').write_text(json.dumps({'sources': []}))
            with self.assertRaisesRegex(ValueError, 'unresolved source'):
                p.pack(root / 'plan.json', root / 'receipt.json', root, root / 'assets', 'test', 2 * 1024 * 1024, 0)
            self.assertFalse((root / 'assets').exists())

    def test_packages_are_not_split(self):
        items = [{'source': n, 'version': '1', 'files': [{'size': 700000}]} for n in ('a', 'b', 'c')]
        groups = p.group_packages(items, 2 * 1024 * 1024)
        self.assertEqual([[x['source'] for x in group] for group in groups], [['a'], ['b'], ['c']])

    def test_complete_source_payload_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'pool' / 'one' / '1'
            source.mkdir(parents=True)
            raw = b'original source file\n' * 10
            (source / 'one.tar.gz').write_bytes(raw)
            files = [{'name': 'one.tar.gz', 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(), 'url': 'https://example.invalid/one.tar.gz'}]
            package = {'source': 'one', 'version': '1', 'files': files}
            (root / 'plan.json').write_text(json.dumps({'scope': 'TEST', 'sources': [package]}))
            (root / 'receipt.json').write_text(json.dumps({'sources': [{**package, 'status': 'VERIFIED_OFFICIAL_SOURCE_FILES'}]}))
            result = p.pack(root / 'plan.json', root / 'receipt.json', root, root / 'assets', 'test', 2 * 1024 * 1024, 0)
            self.assertEqual(result['status'], 'VERIFIED_COMPLETE_PLANNED_SOURCE_ARCHIVES')
            self.assertEqual(result['archives'][0]['source_files'], 1)
            self.assertLess(result['archives'][0]['bytes'], 2 * 1024 * 1024)

    def test_oversized_single_source_is_explicit(self):
        with self.assertRaises(ValueError):
            p.group_packages([{'source': 'big', 'version': '1', 'files': [{'size': 3 * 1024 * 1024}]}], 2 * 1024 * 1024)


if __name__ == '__main__':
    unittest.main()
