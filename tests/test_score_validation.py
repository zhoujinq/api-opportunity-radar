import contextlib
import copy
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skill' / 'api-opportunity-radar' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import radar

SCORE_KEYS = ('signal', 'fit', 'timing', 'access')


class ScoreValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.workspace = self.base / 'workspace'
        radar.init_workspace(self.workspace)
        self.original = radar.load_workspace(self.workspace)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, data):
        for name, value in data.items():
            (self.workspace / f'{name}.json').write_text(json.dumps(value), encoding='utf-8')

    def run_main(self, command, output=None):
        args = [command, '--root', str(self.workspace)]
        if output is not None:
            args += ['--output', str(output)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = radar.main(args)
        return code, stderr.getvalue()

    def set_path(self, path, value):
        data = copy.deepcopy(self.original)
        target = data
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        self.save(data)
        return data

    def assert_rejected(self, expected):
        report = self.base / 'report.md'
        site = self.base / 'site'
        site.mkdir(exist_ok=True)
        report.write_text('previous report', encoding='utf-8')
        (site / 'index.html').write_text('previous site', encoding='utf-8')

        code, errors = self.run_main('validate')
        self.assertEqual(code, 1, f'validate should reject {expected}')
        self.assertIn(expected, errors)
        for command, output in (('report', report), ('site', site)):
            code, errors = self.run_main(command, output)
            self.assertEqual(code, 1, f'{command} should reject {expected}')
            self.assertIn(expected, errors)
        self.assertEqual(report.read_text(encoding='utf-8'), 'previous report')
        self.assertEqual((site / 'index.html').read_text(encoding='utf-8'), 'previous site')

    def page_scores(self, data):
        self.save(data)
        self.assertEqual(self.run_main('validate'), (0, ''))
        self.assertEqual(self.run_main('report', self.base / 'report.md'), (0, ''))
        site = self.base / 'site'
        self.assertEqual(self.run_main('site', site), (0, ''))
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node.js is required to check exported scores')
        script = r"""
const fs = require('fs'), vm = require('vm');
const html = fs.readFileSync(process.argv[1], 'utf8');
const core = html.match(/<script id="core-logic">([\s\S]*?)<\/script>/)[1];
const initial = html.match(/const INITIAL_DATA = ([\s\S]*?);\n/)[1];
const context = {};
vm.createContext(context);
vm.runInContext(core + '; globalThis.RadarCore = RadarCore;', context);
const data = JSON.parse(initial);
const state = context.RadarCore.sanitizeState(data, data);
const scores = state.opportunities.map(item => context.RadarCore.scoreOpportunity(item));
const extra = data.config.extra;
console.log(JSON.stringify({scores, extraFinite: Array.isArray(extra) ? extra.every(v => typeof v !== 'number' || Number.isFinite(v)) : true}));
"""
        result = subprocess.run([node, '-e', script, str(site / 'index.html')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_bundled_examples_validate_and_score_on_page(self):
        result = self.page_scores(copy.deepcopy(self.original))
        self.assertEqual(result['scores'], [75, 85, 45])

    def test_integers_outside_browser_range_are_rejected_everywhere(self):
        paths = [
            (('config', 'extra'), 'config.extra'),
            (('config', 'maxCards'), 'config.maxCards'),
            (('opportunities', 1, 'scores', 'signal'), 'opportunities[1].scores.signal'),
            (('opportunities', 0, 'extra'), 'opportunities[0].extra'),
            (('opportunities', 0, 'source', 'extra'), 'opportunities[0].source.extra'),
            (('growth', 0, 'extra'), 'growth[0].extra'),
        ]
        overflow = 2 ** 1024 - 2 ** 970
        for path, expected in paths:
            for value in (10 ** 309, -(10 ** 309), overflow, -overflow):
                with self.subTest(path=expected, negative=value < 0, bits=abs(value).bit_length()):
                    self.set_path(path, value)
                    self.assert_rejected(expected)

        for value in (10 ** 309, -(10 ** 309)):
            with self.subTest(nested=True, negative=value < 0):
                self.set_path(('growth', 0, 'extra'), [0, {'nested': value}])
                self.assert_rejected('growth[0].extra[1].nested')
                self.assertIn('expected a finite number', self.run_main('validate')[1])

    def test_finite_extension_integers_and_booleans_remain_valid(self):
        maximum = 2 ** 1024 - 2 ** 970 - 1
        data = copy.deepcopy(self.original)
        data['config']['extra'] = [0, -12, 10 ** 30, -(10 ** 30), maximum, -maximum, True, False]
        data['growth'][0]['extra'] = {'count': -(10 ** 100), 'enabled': True}
        result = self.page_scores(data)
        self.assertTrue(result['extraFinite'])
        self.assertEqual(result['scores'], [75, 85, 45])

    def test_scores_must_be_an_object_when_present(self):
        for value in (None, [], [1, 2], '', '3', 0, 3, 2.5, True, False):
            with self.subTest(value=value):
                self.set_path(('opportunities', 0, 'scores'), value)
                self.assert_rejected('opportunities[0].scores')

    def test_score_values_must_be_finite_numbers_from_zero_to_five(self):
        invalid = [
            {'toString': 1}, {}, [], [3], '3', '', None, True, False,
            -1, -0.001, 5.0001, 6, 10 ** 308, -(10 ** 308),
            10 ** 309, -(10 ** 309), float('nan'), float('inf'), float('-inf'),
        ]
        for key in (*SCORE_KEYS, 'custom-key'):
            for index, value in enumerate(invalid):
                if key == 'custom-key' and index not in (0, 2, 3, 7, 9, 11):
                    continue
                with self.subTest(key=key, case=index):
                    self.set_path(('opportunities', 0, 'scores'), {key: value})
                    expected = 'opportunities[0].scores'
                    expected += '["custom-key"]' if key == 'custom-key' else f'.{key}'
                    self.assert_rejected(expected)

    def test_optional_partial_fractional_and_boundary_scores_remain_valid(self):
        cases = [
            ({'signal': 0, 'fit': 0, 'timing': 0, 'access': 0}, 0),
            ({'signal': 5, 'fit': 5.0, 'timing': 5, 'access': 5}, 100),
            ({'signal': 2.5, 'fit': 0.5, 'timing': -0.0}, 15),
            ({}, 0),
            ({'access': 4, 'custom-key': 3}, 20),
        ]
        for scores, expected in cases:
            with self.subTest(scores=scores):
                data = copy.deepcopy(self.original)
                data['opportunities'][0]['scores'] = scores
                del data['opportunities'][1]['scores']
                result = self.page_scores(data)
                self.assertEqual(result['scores'], [expected, 0, 45])


if __name__ == '__main__':
    unittest.main()
