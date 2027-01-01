import os
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skill' / 'api-opportunity-radar' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import radar


class SiteOverwriteGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.workspace = self.base / 'workspace'
        radar.init_workspace(self.workspace)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        import subprocess
        return subprocess.run(
            [sys.executable, str(SCRIPTS / 'radar.py'), *map(str, args)],
            capture_output=True,
            text=True,
        )

    def snapshot(self):
        return {
            name: (self.workspace / name).read_bytes()
            for name in ('config.json', 'opportunities.json', 'growth.json')
        }

    def assert_workspace_unchanged(self, before):
        for name, data in before.items():
            self.assertEqual((self.workspace / name).read_bytes(), data, name)
        self.assertEqual(radar.validate_workspace(self.workspace), [])

    def test_site_refuses_index_symlink_to_workspace_data(self):
        before = self.snapshot()
        (self.workspace / 'index.html').symlink_to('config.json')
        result = self.run_cli('site', '--root', self.workspace, '--output', self.workspace)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Refusing to overwrite workspace data file', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assert_workspace_unchanged(before)
        self.assertTrue((self.workspace / 'index.html').is_symlink())

    def test_site_refuses_index_hardlink_to_workspace_data(self):
        before = self.snapshot()
        out = self.base / 'hard-site'
        out.mkdir()
        os.link(self.workspace / 'opportunities.json', out / 'index.html')
        result = self.run_cli('site', '--root', self.workspace, '--output', out)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Refusing to overwrite workspace data file', result.stderr)
        self.assert_workspace_unchanged(before)

    def test_site_refuses_font_symlink_to_workspace_data(self):
        before = self.snapshot()
        out = self.base / 'font-site'
        fonts = out / 'assets' / 'fonts'
        fonts.mkdir(parents=True)
        (fonts / 'maple-regular.woff2').symlink_to(self.workspace / 'growth.json')
        result = self.run_cli('site', '--root', self.workspace, '--output', out)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Refusing to overwrite workspace data file', result.stderr)
        self.assert_workspace_unchanged(before)
        self.assertFalse((out / 'index.html').exists())

    def test_site_still_writes_a_separate_output_directory(self):
        before = self.snapshot()
        out = self.base / 'site'
        result = self.run_cli('site', '--root', self.workspace, '--output', out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((out / 'index.html').is_file())
        self.assertTrue((out / 'assets' / 'fonts' / 'maple-regular.woff2').is_file())
        self.assert_workspace_unchanged(before)

    def test_site_allows_index_symlink_to_an_unrelated_file(self):
        before = self.snapshot()
        out = self.base / 'alias-site'
        out.mkdir()
        unrelated = self.base / 'previous-index.html'
        unrelated.write_text('old', encoding='utf-8')
        (out / 'index.html').symlink_to(unrelated)
        result = self.run_cli('site', '--root', self.workspace, '--output', out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('INITIAL_DATA', unrelated.read_text(encoding='utf-8'))
        self.assert_workspace_unchanged(before)


if __name__ == '__main__':
    unittest.main()
