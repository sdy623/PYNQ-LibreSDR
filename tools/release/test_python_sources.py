import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import python_inventory as inventory
import python_sources as source
import resolve_launchpad


class PythonSourceTests(unittest.TestCase):
    def test_origin_query_and_fragment_are_not_published(self):
        base = 'https://github.com/example/project.git'
        self.assertEqual(inventory.public_origin(base), base)
        for value in (base + '?token=private', base + '#private', 'https://secret@github.com/example/project.git'):
            self.assertEqual(inventory.public_origin(value), 'LOCAL_OR_UNREVIEWED_ORIGIN')

    def package(self, name, version):
        return {'name': name, 'version': version, 'metadata_path': '/example', 'notice_paths': []}

    def test_main_source_version_must_match(self):
        row = source.one(self.package('pynq', '3.1.0'), None, Path('.'),
                         {'pynq': {'version': '3.0.1', 'path': '../vendor/pynq', 'commit': 'a'*40}})
        self.assertEqual(row['status'], 'PENDING_SOURCE_PROVENANCE')
        self.assertIn('differs', row['error'])

    def test_main_source_pin_is_consumed(self):
        row = source.one(self.package('pynq', '3.0.1'), None, Path('.'),
                         {'pynq': {'version': '3.0.1', 'path': '../vendor/pynq', 'commit': 'a'*40}})
        self.assertEqual(row['commit'], 'a'*40)
        self.assertEqual(row['gitlink'], 'vendor/pynq')

    def test_tag_exception_does_not_cover_other_versions(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d)
            (cache / 'gTTS-2.2.5.json').write_text(json.dumps({'info': {'version': '2.2.5'}, 'urls': []}), encoding='utf-8')
            row = source.one(self.package('gTTS', '2.2.5'), None, cache, {})
            self.assertEqual(row['status'], 'PENDING_SOURCE_PROVENANCE')
            self.assertIn('no source distribution', row['error'])

    def test_pypi_utf8_and_official_digest(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d)
            (cache / 'demo-1.json').write_text(json.dumps({'info': {'version': '1', 'description': '日本語'}, 'urls': [{'filename': 'demo.tar.gz', 'packagetype': 'sdist', 'url': 'https://files.pythonhosted.org/demo', 'size': 12, 'digests': {'sha256': 'a'*64}}]}, ensure_ascii=False), encoding='utf-8')
            row = source.one(self.package('demo', '1'), None, cache, {})
            self.assertEqual(row['files'][0]['sha256'], 'a'*64)

    def test_no_missing_launchpad_versions_is_valid(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source_plan = {'sources': [{'source': 'a', 'version': '1', 'files': [{'url': 'u', 'size': 3}]}], 'indexes': [], 'errors': []}
            (root / 'plan.json').write_text(json.dumps(source_plan))
            with patch.object(resolve_launchpad.u, 'checked_download') as download:
                result = resolve_launchpad.resolve(root / 'plan.json', root / 'cache', root / 'out.json')
                download.assert_not_called()
            self.assertEqual(result['missing_sources'], 0)

    def test_inventory_keeps_package_notice_and_sanitizes_origin(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / 'root'
            site = root / 'usr/local/share/pynq-venv/lib/python3.10/site-packages'
            dist = site / 'demo-1.dist-info'
            dist.mkdir(parents=True)
            (dist / 'METADATA').write_text('Metadata-Version: 2.1\nName: demo\nVersion: 1\nLicense: MIT\n')
            (dist / 'direct_url.json').write_text(json.dumps({'url': 'file:///private/build/demo'}))
            package = site / 'demo'
            package.mkdir()
            (package / 'LICENSE.txt').write_text('demo notice')
            (dist / 'RECORD').write_text('demo/LICENSE.txt,,\n')
            result = inventory.inventory(root, Path(d) / 'packages.json', Path(d) / 'notices.tar.gz', Path(d) / 'origins.json')
            self.assertEqual(result['distribution_records'], 1)
            self.assertEqual(len(result['distributions'][0]['notice_paths']), 1)
            self.assertEqual(json.loads((Path(d) / 'origins.json').read_text())[0]['origin'], 'LOCAL_OR_UNREVIEWED_ORIGIN')
            with tarfile.open(Path(d) / 'notices.tar.gz') as archive:
                member = archive.getmembers()[0]
                self.assertEqual((member.uid, member.gid, member.uname, member.gname), (0, 0, '', ''))


if __name__ == '__main__':
    unittest.main()
