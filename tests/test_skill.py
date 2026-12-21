import json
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


if __name__ == '__main__':
    unittest.main()
