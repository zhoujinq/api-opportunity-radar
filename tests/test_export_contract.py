import contextlib
import copy
import io
import json
import math
import pathlib
import random
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skill' / 'api-opportunity-radar' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import radar

CONFIG_TEXT = ('name', 'focus', 'period')
OPP_TEXT = ('name', 'signal', 'hypothesis', 'buyer', 'nextAction')
GROWTH_TEXT = ('lesson', 'project', 'conversation', 'evidence', 'businessLink', 'nextExperiment')
TEXT_PATHS = (
    [('config', key) for key in CONFIG_TEXT]
    + [('opportunities', 0, key) for key in OPP_TEXT]
    + [('growth', 0, key) for key in GROWTH_TEXT]
)


class InitialDataParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.inside = False
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script' and dict(attrs).get('id') == 'initial-data':
            self.inside = True
            self.blocks.append('')

    def handle_endtag(self, tag):
        if tag == 'script':
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.blocks[-1] += data


def strict_json(text):
    def reject(value):
        raise ValueError(f'non-finite JSON number: {value}')

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            reject(value)
        return number

    return json.loads(text, parse_constant=reject, parse_float=finite_float)


def set_path(data, path, value):
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value


def format_path(path):
    result = ''
    for key in path:
        if isinstance(key, int):
            result += f'[{key}]'
        else:
            result += ('.' if result else '') + key
    return result


def single_line(text):
    return re.sub(r'\r\n|\r|\n|\u2028|\u2029', ' ', text).strip()


def unescape(text):
    return re.sub(r'\\(.)', r'\1', text)


class ExportContractTests(unittest.TestCase):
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

    def save_raw(self, path, raw):
        data = copy.deepcopy(self.original)
        set_path(data, path, 'RAW_JSON_MARKER')
        self.save(data)
        target = self.workspace / f'{path[0]}.json'
        text = target.read_text(encoding='utf-8')
        self.assertIn('"RAW_JSON_MARKER"', text)
        target.write_text(text.replace('"RAW_JSON_MARKER"', raw), encoding='utf-8')

    def run_main(self, command, output=None, use_cli=False):
        args = [command, '--root', str(self.workspace)]
        if output is not None:
            args += ['--output', str(output)]
        if use_cli:
            result = subprocess.run([sys.executable, str(SCRIPTS / 'radar.py'), *args], capture_output=True)
            return result.returncode, result.stderr.decode('utf-8')
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = radar.main(args)
        return code, stderr.getvalue()

    def cli(self, command, output=None):
        return self.run_main(command, output, use_cli=True)

    def snapshot(self):
        return {
            str(path.relative_to(self.base)): path.read_bytes() if path.is_file() else None
            for path in self.base.rglob('*')
        }

    def assert_exports(self, data, run=None):
        run = run or self.run_main
        self.assertEqual(run('validate'), (0, ''))
        report = self.base / 'report.md'
        site = self.base / 'site'
        self.assertEqual(run('report', report), (0, ''))
        self.assertEqual(run('site', site), (0, ''))

        lines = iter(report.read_bytes().decode('utf-8').split('\n'))

        def check(prefix, expected):
            self.assertIsInstance(expected, str, f'Report field {prefix!r} must come from text')
            line = next(lines)
            self.assertTrue(line.startswith(prefix), (prefix, line))
            self.assertEqual(unescape(line[len(prefix):]), single_line(expected))

        check('# ', data['config']['name'])
        self.assertEqual(next(lines), '')
        check('- 周期：', data['config']['period'])
        check('- 方向：', data['config']['focus'])
        next(lines)  # evidence policy
        self.assertEqual([next(lines), next(lines), next(lines)], ['', '## 商机卡', ''])
        for index, item in enumerate(data['opportunities'], 1):
            check(f'### {index}. ', item['name'])
            self.assertEqual(next(lines), '')
            status = {'pending': '待人工审核', 'follow': '进入跟进', 'hold': '暂缓'}[item.get('status', 'pending')]
            self.assertEqual(next(lines), f'- 审核状态：{status}')
            check('- 公开信号：', item['signal'])
            source = item['source']
            raw_label = source.get('label')
            self.assertTrue(raw_label is None or isinstance(raw_label, str), 'source.label must be text')
            label = single_line(raw_label or '') or '公开来源'
            link = next(lines)
            url = source['url'].strip().replace('(', '%28').replace(')', '%29')
            prefix, suffix = '- 来源：[', f']({url})'
            self.assertTrue(link.startswith(prefix) and link.endswith(suffix), link)
            self.assertEqual(unescape(link[len(prefix):-len(suffix)]), label)
            check('- 商业假设：', item['hypothesis'])
            check('- 待验证买方：', item['buyer'])
            check('- 下一动作：', item['nextAction'])
            self.assertEqual(next(lines), '')
        self.assertEqual([next(lines), next(lines)], ['## 人的成长', ''])
        for index, item in enumerate(data['growth'], 1):
            check(f'### {index}. ', item['lesson'])
            self.assertEqual(next(lines), '')
            check('- 来源项目：', item['project'])
            check('- 对话定位：', item['conversation'])
            check('- 证据与边界：', item['evidence'])
            check('- 商业关联：', item['businessLink'])
            check('- 下一实验：', item['nextExperiment'])
            self.assertEqual(next(lines), '')
        self.assertEqual(next(lines), '---')

        parser = InitialDataParser()
        parser.feed((site / 'index.html').read_bytes().decode('utf-8'))
        self.assertEqual(len(parser.blocks), 1)
        match = re.fullmatch(r'\s*const INITIAL_DATA = (.*);\s*', parser.blocks[0], re.DOTALL)
        self.assertIsNotNone(match)
        self.assertEqual(strict_json(match.group(1)), data)

    def assert_rejected(self, expected, run=None):
        run = run or self.run_main
        before = self.snapshot()
        code, errors = run('validate')
        self.assertEqual(code, 1, f'validate should reject {expected}; stderr: {errors}')
        self.assertIn(expected, errors)
        self.assertNotIn('Traceback', errors)
        outputs = [
            ('report', None),
            ('report', self.base / 'fresh' / 'report.md'),
            ('site', self.base / 'fresh' / 'site'),
        ]
        existing_report = self.base / 'report.md'
        if existing_report.exists():
            outputs.append(('report', existing_report))
        existing_site = self.base / 'site'
        if existing_site.exists():
            outputs.append(('site', existing_site))
        for command, output in outputs:
            code, errors = run(command, output)
            self.assertEqual(code, 1, f'{command} should reject {expected}; stderr: {errors}')
            self.assertIn(expected, errors)
            self.assertNotIn('Traceback', errors)
        self.assertEqual(self.snapshot(), before)

    def seed_previous_exports(self):
        (self.workspace / 'weekly.md').write_bytes(b'previous default report')
        (self.base / 'report.md').write_bytes(b'previous report')
        fonts = self.base / 'site' / 'assets' / 'fonts'
        fonts.mkdir(parents=True)
        (self.base / 'site' / 'index.html').write_bytes(b'previous site')
        (fonts / 'marker.txt').write_bytes(b'previous asset')

    def test_valid_synthetic_data_always_exports_parseable_artifacts(self):
        rng = random.Random(99)
        tokens = [
            '中文', 'API', '😀', 'e\u0301', ' ', '\n', '\r\n', '\r', '\t', '\u2028', '\u2029',
            '</script>', '<script>', '\\', '\\1', '"', "'", '*_', '[x]', '#|', '\x00',
            '\\ud800', 'NaN', 'Infinity', '$&', '__proto__', '/', chr(96),
        ]
        urls = [
            'https://example.com/docs',
            '  https://example.com/a_(b)?q=1&x=2  ',
            'https://[2001:db8::1]:8443/docs',
            'https://例子.测试/path',
        ]

        def text():
            return '开始' + ''.join(rng.choice(tokens) for _ in range(rng.randint(0, 12))) + '结束'

        for case in range(12):
            data = {
                'config': {key: text() for key in CONFIG_TEXT},
                'opportunities': [],
                'growth': [],
            }
            data['config']['maxCards'] = 10
            count = 0 if case == 0 else (10 if case == 1 else rng.randint(1, 4))
            for index in range(count):
                item = {'id': f'opp-{index}', 'source': {'url': rng.choice(urls)}}
                item.update({key: text() for key in OPP_TEXT})
                label_mode = (case + index) % 4
                if label_mode == 0:
                    item['source']['label'] = text()
                elif label_mode == 1:
                    item['source']['label'] = None
                elif label_mode == 2:
                    item['source']['label'] = ''
                if index % 2 == 0:
                    item['status'] = rng.choice(['pending', 'follow', 'hold'])
                    item['archived'] = rng.choice([True, False])
                    item['scores'] = {
                        key: rng.choice([0, 1, 2.5, 5, -0.0])
                        for key in ('signal', 'fit', 'timing', 'access')
                    }
                data['opportunities'].append(item)
            for index in range(0 if case == 0 else rng.randint(1, 3)):
                item = {'id': f'growth-{index}'}
                item.update({key: text() for key in GROWTH_TEXT})
                data['growth'].append(item)
            data['config']['extra'] = {
                '__proto__': [None, True, False, 0, -12, 10 ** 30, 1.5e-20, 1e308],
                '嵌套😀': {'text': text(), 'empty': []},
            }
            self.save(data)
            with self.subTest(case=case):
                self.assert_exports(data, run=self.cli if case in (0, 1) else self.run_main)

    def test_mutated_data_obeys_export_contract(self):
        rng = random.Random(6400)
        paths = TEXT_PATHS + [
            ('opportunities', 0, 'id'),
            ('opportunities', 0, 'source', 'label'),
            ('opportunities', 0, 'source', 'url'),
            ('opportunities', 0, 'scores'),
            ('opportunities', 0, 'scores', 'fit'),
            ('growth', 0, 'id'),
            ('config', 'extra'),
            ('config', 'maxCards'),
        ]
        values = [
            '正常文本', '😀', {'broken': 'repr'}, ['broken'], 7, True, None,
            float('nan'), float('inf'), float('-inf'), '\ud800', '\udfff',
            [1, {'nested': float('nan')}],
        ]
        accepted = rejected = 0
        for case in range(66):
            data = copy.deepcopy(self.original)
            path = paths[case % len(paths)]
            set_path(data, path, copy.deepcopy(rng.choice(values)))
            self.save(data)
            with self.subTest(case=case, path=format_path(path)):
                code, errors = self.run_main('validate')
                if code == 0:
                    accepted += 1
                    self.assert_exports(data)
                else:
                    rejected += 1
                    self.assertTrue(errors.strip())
                    self.assert_rejected(format_path(path))
        self.assertGreater(accepted, 0)
        self.assertGreater(rejected, 0)

    def test_unpaired_surrogates_are_rejected_before_export(self):
        self.seed_previous_exports()
        data = copy.deepcopy(self.original)
        data['opportunities'][0]['name'] = 'bad\ud800'
        self.save(data)
        self.assert_rejected('opportunities[0].name', run=self.cli)

        cases = [(path, 'bad\udfff') for path in TEXT_PATHS]
        cases += [
            (('opportunities', 0, 'id'), 'bad\ud800'),
            (('growth', 0, 'id'), 'bad\ud800'),
            (('opportunities', 0, 'source', 'label'), 'bad\ud800'),
            (('opportunities', 0, 'source', 'url'), 'https://example.com/\ud800'),
            (('config', 'extra'), ['nested', {'value': '\udc00\ud800'}]),
        ]
        for path, value in cases:
            with self.subTest(path=format_path(path)):
                data = copy.deepcopy(self.original)
                set_path(data, path, value)
                self.save(data)
                self.assert_rejected(format_path(path))
                self.assertIn('Unicode', self.run_main('validate')[1])

        data = copy.deepcopy(self.original)
        data['growth'][0]['extra'] = {'bad\ud800': 'value'}
        self.save(data)
        self.assert_rejected('growth[0].extra', run=self.cli)

    def test_non_string_text_fields_are_rejected(self):
        self.seed_previous_exports()
        data = copy.deepcopy(self.original)
        data['opportunities'][0]['name'] = {'unexpected': 'dictionary'}
        self.save(data)
        self.assert_rejected('opportunities[0].name', run=self.cli)

        paths = TEXT_PATHS + [
            ('opportunities', 0, 'source', 'label'),
            ('opportunities', 0, 'source', 'url'),
        ]
        for path in paths:
            for value in ({'unexpected': 'dictionary'}, ['unexpected'], 42, 1.5, True):
                with self.subTest(path=format_path(path), value=value):
                    data = copy.deepcopy(self.original)
                    set_path(data, path, value)
                    self.save(data)
                    self.assert_rejected(format_path(path))

    def test_non_finite_numbers_are_rejected(self):
        self.seed_previous_exports()
        self.save_raw(('opportunities', 0, 'scores', 'signal'), 'NaN')
        self.assert_rejected('opportunities[0].scores.signal', run=self.cli)

        paths = [
            ('opportunities', 0, 'scores', 'signal'),
            ('opportunities', 0, 'scores', 'fit'),
            ('opportunities', 0, 'scores', 'timing'),
            ('opportunities', 0, 'scores', 'access'),
            ('opportunities', 0, 'scores'),
            ('opportunities', 0, 'archived'),
            ('config', 'extra'),
            ('config', 'maxCards'),
            ('growth', 0, 'extra'),
        ]
        for path in paths:
            for raw in ('NaN', 'Infinity', '-Infinity', '1e999', '-1e999'):
                with self.subTest(path=format_path(path), raw=raw):
                    self.save_raw(path, raw)
                    self.assert_rejected(format_path(path))

        self.save_raw(('config', 'extra'), '[0, {"nested": NaN}]')
        self.assert_rejected('config.extra[1].nested')

    def test_excessively_nested_data_is_rejected_before_export(self):
        self.seed_previous_exports()
        for opening, closing in (('[', ']'), ('{"a":', '}')):
            with self.subTest(opening=opening):
                self.save_raw(('config', 'extra'), opening * 200 + '0' + closing * 200)
                self.assert_rejected('config.extra', run=self.cli)


    def test_html_comment_and_script_text_remain_inside_initial_data(self):
        data = copy.deepcopy(self.original)
        data['config']['name'] = '<!--<script> comment'
        data['opportunities'][0]['signal'] = '<!-- <SCRIPT> text'
        data['growth'][0]['extra'] = {'<!--<script>': '</script>'}
        self.save(data)
        self.assert_exports(data, run=self.cli)
        html = (self.base / 'site' / 'index.html').read_text(encoding='utf-8')
        block = html.split('<script id="initial-data">', 1)[1].split('</script>', 1)[0]
        # A literal '<' can change the browser's HTML parsing state inside a script.
        self.assertNotIn('<', block)


if __name__ == '__main__':
    unittest.main()
