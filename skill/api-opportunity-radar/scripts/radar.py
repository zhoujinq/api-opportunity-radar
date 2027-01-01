"""Deterministic workspace, report and static-site tools for API Opportunity Radar."""
from __future__ import annotations

import argparse
import ipaddress
import json
import math
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlparse
from typing import Any

SKILL_DIR = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = SKILL_DIR / 'assets' / 'workspace-template'
SITE_TEMPLATE = SKILL_DIR / 'assets' / 'site-template.html'
FONT_DIR = SKILL_DIR / 'assets' / 'fonts'
STATUS_LABELS = {'pending': '待人工审核', 'follow': '进入跟进', 'hold': '暂缓'}
HTTPS_URL_RE = re.compile(r'^https://\S+$', re.IGNORECASE)
UNSAFE_URL_CHARS = re.compile(r'[\s<>"\'`\\\\]')
SURROGATE_RE = re.compile('[\ud800-\udfff]')
SIMPLE_KEY_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
MAX_JSON_DEPTH = 100
MARKDOWN_SPECIALS = re.compile(r'([\\\\`*_{}\[\]<>#|])')


def is_safe_https_url(value: Any) -> bool:
    url = str(value or '').strip()
    if not HTTPS_URL_RE.match(url) or UNSAFE_URL_CHARS.search(url):
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme.lower() != 'https' or not parsed.hostname:
        return False
    if parsed.username or parsed.password:
        return False
    try:
        parsed.port
    except ValueError:
        return False
    # Keep bracketed hosts aligned with the page: only browser-usable IPv6 literals.
    if parsed.netloc.startswith('['):
        address = parsed.hostname or ''
        if '%' in address:
            return False
        try:
            ipaddress.IPv6Address(address)
        except ValueError:
            return False
    return True


def markdown_text(value: Any) -> str:
    text = str(value if value is not None else '')
    text = re.sub(r'\r\n|\r|\n|\u2028|\u2029', ' ', text)
    return MARKDOWN_SPECIALS.sub(lambda match: '\\' + match.group(1), text).strip()


def markdown_link(source: Any) -> str:
    src = source if isinstance(source, dict) else {}
    label = markdown_text(src.get('label')) or '公开来源'
    url = str(src.get('url', '') or '').strip()
    if not is_safe_https_url(url):
        return label
    safe_url = url.replace('(', '%28').replace(')', '%29')
    return f'[{label}]({safe_url})'


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8-sig'))


def init_workspace(target: Path) -> None:
    target = Path(target)
    if target.exists():
        raise FileExistsError(f'Workspace already exists: {target}')
    shutil.copytree(TEMPLATE_DIR, target)


def load_workspace(root: Path) -> dict[str, Any]:
    root = Path(root)
    return {
        'config': read_json(root / 'config.json'),
        'opportunities': read_json(root / 'opportunities.json'),
        'growth': read_json(root / 'growth.json'),
    }


def check_ids(items: list[Any], label: str) -> list[str]:
    # Each card needs a stable string id, unique within its list, so review buttons target the right card.
    errors: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        value = item.get('id')
        if not isinstance(value, str) or not value.strip():
            errors.append(f'{label}[{index}].id')
            continue
        key = value.strip()
        if key in seen:
            errors.append(f'{label}[{index}].id.duplicate')
        seen.add(key)
    return errors


def is_nonempty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def field_path(path: str, key: str) -> str:
    if SIMPLE_KEY_RE.fullmatch(key):
        return f'{path}.{key}'
    quoted = json.dumps(key, ensure_ascii=False).encode('utf-8', 'backslashreplace').decode('utf-8')
    return f'{path}[{quoted}]'


def check_json_export(data: dict[str, Any]) -> list[str]:
    """Reject values that cannot be written as UTF-8 and embedded as strict JSON."""
    errors: list[str] = []
    stack = [(data[name], name, 1) for name in reversed(('config', 'opportunities', 'growth'))]
    while stack:
        value, path, depth = stack.pop()
        if isinstance(value, str):
            if SURROGATE_RE.search(value):
                errors.append(f'{path}: unpaired Unicode surrogate cannot be written as UTF-8')
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                finite = math.isfinite(value)
            except OverflowError:
                # Integers beyond the double-precision range become Infinity in the browser.
                finite = False
            if not finite:
                errors.append(f'{path}: expected a finite number')
        elif isinstance(value, (dict, list)):
            if depth > MAX_JSON_DEPTH:
                errors.append(f'{path}: JSON nesting exceeds {MAX_JSON_DEPTH} levels')
                continue
            children = []
            if isinstance(value, dict):
                for key, child in value.items():
                    child_path = field_path(path, key)
                    if SURROGATE_RE.search(key):
                        errors.append(f'{child_path}: key contains unpaired Unicode surrogate; cannot be written as UTF-8')
                    children.append((child, child_path, depth + 1))
            else:
                children = [(child, f'{path}[{index}]', depth + 1) for index, child in enumerate(value)]
            stack.extend(reversed(children))
    return errors


def validate_workspace(root: Path) -> list[str]:
    root = Path(root)
    errors: list[str] = []
    try:
        data = load_workspace(root)
    except (OSError, ValueError, RecursionError) as exc:
        # ValueError covers JSONDecodeError, UnicodeDecodeError and oversized integers.
        return [f'workspace: {exc}']

    config = data['config']
    opportunities = data['opportunities']
    growth = data['growth']

    limit: int | None = None
    if not isinstance(config, dict):
        errors.append('config')
    else:
        for key in ('name', 'focus', 'period'):
            if not is_nonempty_text(config.get(key)):
                errors.append(f'config.{key}')
        raw_limit = config.get('maxCards')
        if isinstance(raw_limit, bool):
            errors.append('config.maxCards')
        else:
            try:
                parsed = int(raw_limit)
                if 1 <= parsed <= 10:
                    limit = parsed
                else:
                    errors.append('config.maxCards')
            except (TypeError, ValueError, OverflowError):
                errors.append('config.maxCards')

    if not isinstance(opportunities, list):
        errors.append('opportunities')
    else:
        if limit is not None and len(opportunities) > limit:
            errors.append('opportunities.maxCards')
        for index, item in enumerate(opportunities):
            if not isinstance(item, dict):
                errors.append(f'opportunities[{index}]')
                continue
            for key in ('name', 'signal', 'hypothesis', 'buyer', 'nextAction'):
                if not is_nonempty_text(item.get(key)):
                    errors.append(f'opportunities[{index}].{key}')
            source = item.get('source')
            url = source.get('url') if isinstance(source, dict) else None
            if not isinstance(url, str) or not is_safe_https_url(url):
                errors.append(f'opportunities[{index}].source.url')
            if isinstance(source, dict):
                label = source.get('label')
                if label is not None and not isinstance(label, str):
                    errors.append(f'opportunities[{index}].source.label: expected a string')
            status = item.get('status', 'pending')
            if not isinstance(status, str) or status not in STATUS_LABELS:
                errors.append(f'opportunities[{index}].status')
            if 'scores' in item:
                scores = item['scores']
                scores_path = f'opportunities[{index}].scores'
                if not isinstance(scores, dict):
                    errors.append(f'{scores_path}: expected an object')
                else:
                    for key, value in scores.items():
                        # Comparisons also reject NaN, infinities and oversized integers without converting them.
                        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 5:
                            errors.append(f'{field_path(scores_path, key)}: expected a finite number from 0 to 5')
        errors.extend(check_ids(opportunities, 'opportunities'))

    if not isinstance(growth, list):
        errors.append('growth')
    else:
        for index, item in enumerate(growth):
            if not isinstance(item, dict):
                errors.append(f'growth[{index}]')
                continue
            for key in ('lesson', 'project', 'conversation', 'evidence', 'businessLink', 'nextExperiment'):
                if not is_nonempty_text(item.get(key)):
                    errors.append(f'growth[{index}].{key}')
            if 'rawTranscript' in item:
                errors.append(f'growth[{index}].rawTranscript')
        errors.extend(check_ids(growth, 'growth'))

    errors.extend(check_json_export(data))
    return errors


def build_report(data: dict[str, Any]) -> str:
    config = data['config']
    lines = [
        f"# {markdown_text(config['name'])}", '',
        f"- 周期：{markdown_text(config['period'])}",
        f"- 方向：{markdown_text(config['focus'])}",
        '- 口径：公开信号为事实来源，商业假设待人工验证；不代表采购意向或实际成交。',
        '', '## 商机卡', '',
    ]
    for index, item in enumerate(data['opportunities'], 1):
        lines.extend([
            f"### {index}. {markdown_text(item['name'])}", '',
            f"- 审核状态：{STATUS_LABELS.get(item.get('status', 'pending') if isinstance(item.get('status', 'pending'), str) else 'pending', '待人工审核')}",
            f"- 公开信号：{markdown_text(item['signal'])}",
            f"- 来源：{markdown_link(item.get('source'))}",
            f"- 商业假设：{markdown_text(item['hypothesis'])}",
            f"- 待验证买方：{markdown_text(item['buyer'])}",
            f"- 下一动作：{markdown_text(item['nextAction'])}", '',
        ])
    lines.extend(['## 人的成长', ''])
    for index, item in enumerate(data['growth'], 1):
        lines.extend([
            f"### {index}. {markdown_text(item['lesson'])}", '',
            f"- 来源项目：{markdown_text(item['project'])}",
            f"- 对话定位：{markdown_text(item['conversation'])}",
            f"- 证据与边界：{markdown_text(item['evidence'])}",
            f"- 商业关联：{markdown_text(item['businessLink'])}",
            f"- 下一实验：{markdown_text(item['nextExperiment'])}", '',
        ])
    lines.extend(['---', '由可自定义的商机雷达 Skill 生成；公开分享前请再次脱敏。'])
    return '\n'.join(lines)


WORKSPACE_DATA_FILES = ('config.json', 'opportunities.json', 'growth.json')


def _workspace_sources(root: Path) -> list[Path]:
    return [Path(root) / name for name in WORKSPACE_DATA_FILES]


def _targets_workspace_data(root: Path, target: Path) -> bool:
    """True when writing target would replace a workspace JSON file.

    resolve() catches a symlink, including one whose name differs from the data
    file. samefile() catches a hard link, which resolve() does not.
    """
    target = Path(target)
    sources = _workspace_sources(root)
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError):
        resolved = None
    for source in sources:
        try:
            if resolved is not None and resolved == source.resolve():
                return True
        except (OSError, RuntimeError):
            pass
        try:
            if source.exists() and (target.exists() or target.is_symlink()) and target.samefile(source):
                return True
        except OSError:
            pass
    return False


def _refuse_workspace_overwrite(root: Path, target: Path) -> None:
    if _targets_workspace_data(root, target):
        raise ValueError(f'Refusing to overwrite workspace data file: {target}')


def write_report(root: Path, output: Path) -> None:
    errors = validate_workspace(root)
    if errors:
        raise ValueError('Invalid workspace: ' + ', '.join(errors))
    output = Path(output)
    _refuse_workspace_overwrite(root, output)
    report = build_report(load_workspace(root))
    report.encode('utf-8')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report, encoding='utf-8')


def write_site(root: Path, output: Path) -> None:
    errors = validate_workspace(root)
    if errors:
        raise ValueError('Invalid workspace: ' + ', '.join(errors))
    output = Path(output)
    data = load_workspace(root)
    payload = (
        json.dumps(data, ensure_ascii=False, allow_nan=False)
        .replace('<', '\\u003c')
        .replace('\u2028', '\\u2028')
        .replace('\u2029', '\\u2029')
    )
    template = SITE_TEMPLATE.read_text(encoding='utf-8')
    html, replacements = re.subn(
        r'const INITIAL_DATA = [\s\S]*?;\n',
        lambda _: f'const INITIAL_DATA = {payload};\n',
        template,
        count=1,
    )
    if replacements != 1:
        raise ValueError('Site template is missing the INITIAL_DATA block')
    html.encode('utf-8')
    destinations = [output / 'index.html']
    if FONT_DIR.is_dir():
        destinations.extend(output / 'assets' / 'fonts' / item.name for item in FONT_DIR.iterdir() if item.is_file())
    for destination in destinations:
        _refuse_workspace_overwrite(root, destination)
    output.mkdir(parents=True, exist_ok=True)
    (output / 'index.html').write_text(html, encoding='utf-8')
    shutil.copytree(FONT_DIR, output / 'assets' / 'fonts', dirs_exist_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Generate an evidence-led opportunity and human-growth weekly report.')
    commands = parser.add_subparsers(dest='command', required=True)
    init_parser = commands.add_parser('init', help='Create a new customizable workspace without overwriting files.')
    init_parser.add_argument('--root', type=Path, required=True)
    for name in ('validate', 'report', 'site'):
        sub = commands.add_parser(name)
        sub.add_argument('--root', type=Path, required=True)
        if name == 'report':
            sub.add_argument('--output', type=Path)
        if name == 'site':
            sub.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'init':
            init_workspace(args.root)
            print(f'Workspace created: {args.root}')
        elif args.command == 'validate':
            errors = validate_workspace(args.root)
            if errors:
                print('\n'.join(errors), file=sys.stderr)
                return 1
            print('Workspace valid.')
        elif args.command == 'report':
            output = args.output or args.root / 'weekly.md'
            write_report(args.root, output)
            print(f'Report written: {output}')
        elif args.command == 'site':
            write_site(args.root, args.output)
            print(f'Static site written: {args.output}')
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
