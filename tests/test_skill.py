import json
import os
import pathlib
import re
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skill' / 'api-opportunity-radar' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import radar


class RadarSkillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = pathlib.Path(self.tmp.name) / 'workspace'
        radar.init_workspace(self.workspace)

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_creates_customizable_workspace(self):
        config = json.loads((self.workspace / 'config.json').read_text(encoding='utf-8'))
        self.assertEqual(config['name'], 'AI 商机雷达')
        self.assertTrue((self.workspace / 'opportunities.json').exists())
        self.assertTrue((self.workspace / 'growth.json').exists())

    def test_init_refuses_existing_workspace(self):
        with self.assertRaises(FileExistsError):
            radar.init_workspace(self.workspace)

    def test_validate_accepts_template_and_rejects_unsafe_data(self):
        self.assertEqual(radar.validate_workspace(self.workspace), [])
        growth_path = self.workspace / 'growth.json'
        growth = json.loads(growth_path.read_text(encoding='utf-8'))
        growth[0]['rawTranscript'] = 'private chat'
        growth_path.write_text(json.dumps(growth), encoding='utf-8')
        self.assertIn('growth[0].rawTranscript', radar.validate_workspace(self.workspace))

    def test_validate_handles_malformed_max_cards_and_types_without_crashing(self):
        cfg_path = self.workspace / 'config.json'
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        cfg['maxCards'] = 'not-a-number'
        cfg_path.write_text(json.dumps(cfg), encoding='utf-8')
        errors = radar.validate_workspace(self.workspace)
        self.assertIn('config.maxCards', errors)

        cfg['maxCards'] = True
        cfg_path.write_text(json.dumps(cfg), encoding='utf-8')
        self.assertIn('config.maxCards', radar.validate_workspace(self.workspace))

        opp_path = self.workspace / 'opportunities.json'
        opp = json.loads(opp_path.read_text(encoding='utf-8'))
        opp[0]['source'] = None
        opp_path.write_text(json.dumps(opp), encoding='utf-8')
        errors = radar.validate_workspace(self.workspace)
        self.assertIn('opportunities[0].source.url', errors)

        cfg_path.write_text('[]', encoding='utf-8')
        self.assertIn('config', radar.validate_workspace(self.workspace))

    def test_report_contains_both_loops_and_source(self):
        output = self.workspace / 'weekly.md'
        radar.write_report(self.workspace, output)
        text = output.read_text(encoding='utf-8')
        self.assertIn('## 商机卡', text)
        self.assertIn('## 人的成长', text)
        self.assertIn('https://github.com/n8n-io/n8n', text)
        self.assertIn('假设待人工验证', text)

    def test_static_site_export_is_self_contained_and_has_real_data(self):
        output = pathlib.Path(self.tmp.name) / 'site'
        radar.write_site(self.workspace, output)
        html = (output / 'index.html').read_text(encoding='utf-8')
        self.assertNotIn('__RADAR_DATA__', html)
        self.assertIn('AI 商机雷达', html)
        self.assertTrue((output / 'assets' / 'fonts' / 'maple-regular.woff2').exists())

    def test_static_site_export_preserves_multiline_backslashes_and_script_tags(self):
        opp_path = self.workspace / 'opportunities.json'
        opp = json.loads(opp_path.read_text(encoding='utf-8'))
        opp[0]['signal'] = '第一行\n第二行 with \\1 and \\g<0> and </script>'
        opp_path.write_text(json.dumps(opp, ensure_ascii=False), encoding='utf-8')

        output = pathlib.Path(self.tmp.name) / 'site-special'
        radar.write_site(self.workspace, output)
        html = (output / 'index.html').read_text(encoding='utf-8')
        m = re.search(r'const INITIAL_DATA = (.*);\n', html)
        self.assertIsNotNone(m, 'INITIAL_DATA must remain a single valid JSON line')
        parsed = json.loads(m.group(1).replace('<\\/', '</'))
        self.assertEqual(parsed['opportunities'][0]['signal'], opp[0]['signal'])

    def test_root_index_matches_skill_site_template(self):
        root_html = (ROOT / 'index.html').read_text(encoding='utf-8')
        tpl_html = (ROOT / 'skill' / 'api-opportunity-radar' / 'assets' / 'site-template.html').read_text(encoding='utf-8')
        self.assertEqual(root_html, tpl_html)

    def test_cli_validate_and_report_exit_codes(self):
        self.assertEqual(radar.main(['validate', '--root', str(self.workspace)]), 0)
        out = self.workspace / 'cli-report.md'
        self.assertEqual(radar.main(['report', '--root', str(self.workspace), '--output', str(out)]), 0)
        self.assertTrue(out.exists())




    def test_https_source_rejects_missing_host_and_markup(self):
        self.assertTrue(radar.is_safe_https_url('https://github.com/n8n-io/n8n'))
        for url in ('https:///path', 'https://user@host/', 'https://"a.com', 'https://example.com/<x>', 'javascript:alert(1)'):
            self.assertFalse(radar.is_safe_https_url(url), url)
        opp_path = self.workspace / 'opportunities.json'
        opp = json.loads(opp_path.read_text(encoding='utf-8'))
        opp[0]['source']['url'] = 'https:///path'
        opp_path.write_text(json.dumps(opp), encoding='utf-8')
        self.assertIn('opportunities[0].source.url', radar.validate_workspace(self.workspace))

    def test_report_escapes_markdown_injection(self):
        opp_path = self.workspace / 'opportunities.json'
        opp = json.loads(opp_path.read_text(encoding='utf-8'))
        opp[0]['name'] = 'A\n## 注入标题'
        opp[0]['source'] = {'label': 'L](javascript:alert(1))', 'url': 'https://a.com/)x'}
        opp[0]['signal'] = 'line1\n<script>alert(1)</script>'
        opp_path.write_text(json.dumps(opp, ensure_ascii=False), encoding='utf-8')
        text = radar.build_report(radar.load_workspace(self.workspace))
        self.assertNotIn('\n## 注入标题', text)
        self.assertNotIn('<script>', text)
        self.assertIn('%29', text)
        self.assertIn(r'L\](javascript:alert(1))', text)
        self.assertNotIn('[L](javascript:', text)


class RadarRound22Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = pathlib.Path(self.tmp.name) / 'workspace'
        radar.init_workspace(self.workspace)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        import subprocess
        return subprocess.run([sys.executable, str(SCRIPTS / 'radar.py'), *map(str, args)], capture_output=True, text=True)

    def test_utf8_bom_files_are_accepted(self):
        for name in ('config.json', 'opportunities.json', 'growth.json'):
            path = self.workspace / name
            path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes())
        self.assertEqual(radar.validate_workspace(self.workspace), [])
        radar.write_report(self.workspace, self.workspace / 'weekly.md')

    def test_unreadable_encodings_and_deep_json_report_errors_without_traceback(self):
        cases = {
            'utf-16': lambda p: p.write_bytes(p.read_text(encoding='utf-8').encode('utf-16')),
            'gbk': lambda p: p.write_bytes(p.read_text(encoding='utf-8').encode('gbk')),
            'deep': lambda p: p.write_text('[' * 100000 + ']' * 100000, encoding='utf-8'),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                workspace = pathlib.Path(self.tmp.name) / label
                radar.init_workspace(workspace)
                mutate(workspace / 'growth.json')
                for command in (['validate', '--root', workspace], ['report', '--root', workspace], ['site', '--root', workspace, '--output', workspace.parent / (label + '-site')]):
                    result = self.run_cli(*command)
                    self.assertEqual(result.returncode, 1, label)
                    self.assertNotIn('Traceback', result.stderr, label)
                    self.assertIn('workspace:', result.stderr, label)

    def test_ids_must_be_unique_non_empty_strings(self):
        cases = [
            ('opportunities.json', lambda o: o[1].__setitem__('id', o[0]['id']), 'opportunities[1].id.duplicate'),
            ('opportunities.json', lambda o: o[0].__setitem__('id', 1), 'opportunities[0].id'),
            ('opportunities.json', lambda o: o[0].pop('id'), 'opportunities[0].id'),
            ('opportunities.json', lambda o: o[0].__setitem__('id', '   '), 'opportunities[0].id'),
            ('growth.json', lambda g: g[1].__setitem__('id', g[0]['id']), 'growth[1].id.duplicate'),
            ('growth.json', lambda g: g[0].__setitem__('id', None), 'growth[0].id'),
        ]
        for index, (name, mutate, expected) in enumerate(cases):
            with self.subTest(expected):
                workspace = pathlib.Path(self.tmp.name) / f'ids-{index}'
                radar.init_workspace(workspace)
                path = workspace / name
                data = json.loads(path.read_text(encoding='utf-8'))
                mutate(data)
                path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
                self.assertIn(expected, radar.validate_workspace(workspace))
                with self.assertRaises(ValueError):
                    radar.write_site(workspace, workspace.parent / f'site-{index}')

    def test_report_refuses_to_overwrite_workspace_data(self):
        target = self.workspace / 'opportunities.json'
        before = target.read_bytes()
        result = self.run_cli('report', '--root', self.workspace, '--output', self.workspace / '.' / 'opportunities.json')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Refusing to overwrite', result.stderr)
        self.assertEqual(target.read_bytes(), before)
        hard = self.workspace / 'hard.md'
        os.link(target, hard)
        result = self.run_cli('report', '--root', self.workspace, '--output', hard)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(radar.validate_workspace(self.workspace), [])

    def test_https_source_rejects_invalid_ports_and_accepts_idn(self):
        for url in ('https://example.com:99999/', 'https://example.com:abc/'):
            self.assertFalse(radar.is_safe_https_url(url), url)
        self.assertTrue(radar.is_safe_https_url('https://example.com:8443/x'))
        self.assertTrue(radar.is_safe_https_url('https://例子.测试/path'))

    def test_https_source_accepts_ipv6_literals_the_page_can_keep(self):
        for url in ('https://[::1]/', 'https://[2001:db8::1]/docs', 'https://[2001:db8::1]:8443/x', 'https://[::ffff:192.0.2.1]/'):
            self.assertTrue(radar.is_safe_https_url(url), url)
        for url in ('https://[not-an-ip]/', 'https://[::1', 'https://[]/', 'https://[fe80::1%eth0]/', 'https://[v1.fe80::a+en1]/', 'https://user@[::1]/'):
            self.assertFalse(radar.is_safe_https_url(url), url)


if __name__ == '__main__':
    unittest.main()
