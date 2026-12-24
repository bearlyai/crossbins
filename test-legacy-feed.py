"""Only the legacy Mac archive and its shared tool version can change."""
import copy
import json
import runpy
import tempfile
import unittest
from pathlib import Path

root = Path(__file__).resolve().parent
guard = runpy.run_path(str(root / 'validate-release.py'))
config = json.loads((root / 'binaries.json').read_text())


class LegacyFeed(unittest.TestCase):
    def setUp(self):
        self.lock, self.manifest = guard['legacy_release']()
        self.original = guard['load_baseline']('2026-12-21-driver-4-b')

    def validate(self):
        guard['validate'](config, lock=self.lock, manifest=self.manifest)

    def test_changes(self):
        self.validate()
        expected = copy.deepcopy(self.original)
        expected['release_tag'] = '2027-01-05-legacy-1'
        expected['download_base'] = 'https://github.com/bearlyai/crossbins/releases/download/2027-01-05-legacy-1'
        for tool in expected['tools']:
            for asset in tool['assets']:
                asset['url'] = expected['download_base'] + '/' + asset['url'].split('/')[-1]
                if tool['name'] == 'cua-driver' and asset['os'] == 'darwin':
                    self.assertNotEqual(asset['sha256'], guard['SIGNED_MAC'])
                    asset['sha256'] = guard['SIGNED_MAC']
                    tool['version'] = '0.28.2-bearly.1'
        self.assertEqual(self.manifest, expected)

    def test_reject_changed_assets(self):
        for tool in self.manifest['tools']:
            for asset in tool['assets']:
                with self.subTest(tool=tool['name'], asset=asset['name']):
                    old = asset['sha256']
                    asset['sha256'] = '0' * 64
                    with self.assertRaises(ValueError):
                        self.validate()
                    asset['sha256'] = old

    def test_reject_relabelled_old_mac(self):
        legacy = next(t for t in self.manifest['tools'] if t['name'] == 'cua-driver')
        old = next(t for t in self.original['tools'] if t['name'] == 'cua-driver')
        next(a for a in legacy['assets'] if a['os'] == 'darwin')['sha256'] = next(
            a for a in old['assets'] if a['os'] == 'darwin')['sha256']
        with self.assertRaises(ValueError):
            self.validate()

    def test_reject_unsigned_input(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'output'
            with self.assertRaisesRegex(ValueError, 'signing run'):
                guard['stage_legacy'](root / 'binaries.json', target)
            self.assertFalse(target.exists())

    def test_reject_unpinned_url(self):
        self.manifest['tools'][0]['assets'][0]['url'] = self.original['tools'][0]['assets'][0]['url']
        with self.assertRaises(ValueError):
            self.validate()

    def test_reject_modern_channel_change(self):
        tool = next(t for t in self.manifest['tools'] if t['name'] == 'computer-use-driver')
        tool['version'] = '0.28.2-bearly.1'
        with self.assertRaises(ValueError):
            self.validate()

    def test_missing_or_corrupt_legacy_output_names_file_and_source(self):
        entry = next(t for t in self.lock['tools'] if t['name'] == 'cua-driver')
        asset = entry['assets'][0]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            for problem in ('missing', 'differs'):
                with self.assertRaisesRegex(ValueError, problem) as error:
                    guard['validate_outputs'](output, {'cua-driver': entry})
                self.assertIn(asset['normalized'], str(error.exception))
                self.assertIn(asset['download_url'], str(error.exception))
                (output / asset['normalized']).write_bytes(b'broken')

    def test_reject_wrong_lock(self):
        tool = next(t for t in self.lock['tools'] if t['name'] == 'cua-driver')
        next(a for a in tool['assets'] if a['os'] == 'windows')['normalized'] = 'unexpected.exe'
        with self.assertRaises(ValueError):
            self.validate()


if __name__ == '__main__':
    unittest.main()
