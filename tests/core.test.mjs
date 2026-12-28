import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const html = fs.readFileSync(path.join(here, '..', 'index.html'), 'utf8');
const match = html.match(/<script id="core-logic">([\s\S]*?)<\/script>/);
assert.ok(match, 'index.html must contain pure core logic');
const context = {};
vm.createContext(context);
vm.runInContext(`${match[1]}; globalThis.RadarCore = RadarCore;`, context);
const core = context.RadarCore;

const opportunity = {
  id: 'opp-1', name: 'Example', source: { label: 'Official repo', url: 'https://github.com/example/example' },
  signal: 'A verifiable public signal.', hypothesis: 'A hypothesis to validate.', buyer: 'Operations lead',
  nextAction: 'Interview one builder.', status: 'pending', scores: { signal: 4, fit: 5, timing: 3, access: 2 }
};
const growth = {
  id: 'growth-1', lesson: 'Write testable constraints.', project: 'Radar automation',
  conversation: '2026-11-18 17:30 / prompt revision', evidence: 'A revised prompt was executed.',
  businessLink: 'Better report acceptance criteria.', nextExperiment: 'Apply a zero-diff check next week.'
};

test('normalizeConfig keeps a custom identity and clamps card limit', () => {
  const config = core.normalizeConfig({ name: '  API商机雷达  ', focus: ' AI API ', period: '本周', maxCards: 99 });
  assert.equal(config.name, 'API商机雷达');
  assert.equal(config.focus, 'AI API');
  assert.equal(config.maxCards, 10);
  assert.equal(core.normalizeConfig({}).name, 'AI 商机雷达');
});

test('opportunity validation requires evidence and a next action', () => {
  assert.deepEqual(Array.from(core.validateOpportunity(opportunity)), []);
  assert.ok(core.validateOpportunity({ ...opportunity, hypothesis: '' }).includes('hypothesis'));
  assert.ok(core.validateOpportunity({ ...opportunity, source: { url: 'http://unsafe.test' } }).includes('source.url'));
});

test('growth validation requires traceability and rejects raw transcripts', () => {
  assert.deepEqual(Array.from(core.validateGrowth(growth)), []);
  assert.ok(core.validateGrowth({ ...growth, project: '' }).includes('project'));
  assert.ok(core.validateGrowth({ ...growth, rawTranscript: 'private chat' }).includes('rawTranscript'));
});

test('score is deterministic and archived signals are held', () => {
  assert.equal(core.scoreOpportunity(opportunity), 70);
  const archived = { ...opportunity, archived: true };
  assert.equal(core.reviewSuggestion(archived), 'hold');
});

test('status transitions never invent a commercial result', () => {
  const next = core.setReviewStatus(opportunity, 'follow');
  assert.equal(next.status, 'follow');
  assert.equal(opportunity.status, 'pending');
  assert.throws(() => core.setReviewStatus(opportunity, 'closed-won'));
});

test('summary counts review states', () => {
  const summary = core.summarize([opportunity, { ...opportunity, id: '2', status: 'follow' }, { ...opportunity, id: '3', status: 'hold' }]);
  assert.deepEqual({ ...summary }, { total: 3, pending: 1, follow: 1, hold: 1 });
});

test('markdown keeps sources, review status, growth evidence and disclaimer', () => {
  const md = core.buildMarkdown(core.normalizeConfig({ name: 'API商机雷达', period: '2026.11' }), [{ ...opportunity, status: 'follow' }], [growth]);
  assert.match(md, /# API商机雷达/);
  assert.match(md, /https:\/\/github.com\/example\/example/);
  assert.match(md, /进入跟进/);
  assert.match(md, /人的成长/);
  assert.match(md, /Radar automation/);
  assert.match(md, /假设待人工验证/);
});

test('HTML escaping protects user-configurable content', () => {
  assert.equal(core.escapeHtml('<img src=x onerror=alert(1)>'), '&lt;img src=x onerror=alert(1)&gt;');
});

test('opportunity validation accepts trimmed HTTPS URLs and rejects empty host', () => {
  const padded = {
    name: 'Test Org',
    source: { url: '  https://github.com/org/repo  ' },
    signal: 'Public release',
    hypothesis: 'Needs validation',
    buyer: 'Platform lead',
    nextAction: 'Interview maintainer'
  };
  assert.equal(core.validateOpportunity(padded).length, 0);
  assert.ok(core.validateOpportunity({ ...padded, source: { url: 'https://bad url' } }).includes('source.url'));
});

test('HTTPS source rejects missing host, credentials and markup characters', () => {
  assert.equal(core.isSafeHttpsUrl('https://github.com/org/repo'), true);
  assert.equal(core.isSafeHttpsUrl('  HTTPS://ok.com/x  '), true);
  for (const url of ['https:///path', 'https://', 'https://user@host/', 'javascript:alert(1)', 'http://github.com/org/repo', 'https://"a.com', 'https://example.com/<x>', 'https://a b.com']) {
    assert.equal(core.isSafeHttpsUrl(url), false, url);
  }
});

test('markdown export keeps injected headings, links and HTML on one escaped line', () => {
  const md = core.buildMarkdown(
    { name: 'R\n## fake', period: '本周', focus: '方向' },
    [{
      name: 'A\n## 注入标题',
      signal: 'line1\n- injected',
      status: '__proto__',
      source: { label: 'L](javascript:alert(1)) [x', url: 'https://a.com/)\n<script>alert(1)</script>' },
      hypothesis: 'h',
      buyer: 'b',
      nextAction: 'n'
    }],
    [{ lesson: 'g <script>', project: 'p', conversation: 'c', evidence: 'e', businessLink: 'b', nextExperiment: 'n' }]
  );
  assert.equal(md.includes('\n## fake'), false);
  assert.equal(md.includes('\n## 注入标题'), false);
  assert.equal(md.includes('javascript:alert(1)'), true);
  assert.match(md, /\\\]\(javascript:alert\(1\)\)/);
  assert.equal(md.includes('\\<script\\>'), true);
  assert.equal(/(^|[^\\])<script>/.test(md), false);
  assert.match(md, /审核状态：待人工审核/);
  assert.match(md, /\\<script\\>/);
});

test('markdown source links encode parentheses without dropping a normal HTTPS URL', () => {
  const md = core.buildMarkdown({ name: '雷达' }, [{
    name: 'Paren',
    signal: 's', hypothesis: 'h', buyer: 'b', nextAction: 'n', status: 'follow',
    source: { label: '公开来源', url: 'https://example.com/a(b)' }
  }], []);
  assert.match(md, /\[公开来源\]\(https:\/\/example\.com\/a%28b%29\)/);
  assert.match(md, /进入跟进/);
});

test('sanitizeState drops broken records, unsafe links and prototype statuses', () => {
  const fallback = { config: { name: 'demo' }, opportunities: [{ id: 'demo' }], growth: [] };
  const cleaned = core.sanitizeState({
    config: { name: 'x' },
    opportunities: [
      null,
      { id: 'a', name: '<b>', source: { url: 'javascript:alert(1)' }, status: 'constructor' },
      { id: 'a', name: 'B', source: { url: 'https://ok.com' }, status: 'follow' }
    ],
    growth: [null, { lesson: 'ok', rawTranscript: 'private' }]
  }, fallback);
  assert.equal(cleaned.opportunities.length, 2);
  assert.equal(cleaned.opportunities[0].source.url, '');
  assert.equal(cleaned.opportunities[0].status, 'pending');
  assert.equal(cleaned.opportunities[1].id, 'a-2');
  assert.equal(cleaned.growth.length, 1);
  assert.equal(Object.prototype.hasOwnProperty.call(cleaned.growth[0], 'rawTranscript'), false);
  const restored = core.sanitizeState({ config: 'bad', opportunities: [], growth: [] }, fallback);
  assert.equal(restored.config.name, 'demo');
});

test('summary ignores prototype status names', () => {
  const summary = core.summarize([{ status: '__proto__' }, { status: 'constructor' }, { status: 'follow' }]);
  assert.deepEqual({ ...summary }, { total: 3, pending: 2, follow: 1, hold: 0 });
});

test('HTTPS check accepts IDN hosts and rejects invalid ports', () => {
  assert.equal(core.isSafeHttpsUrl('https://例子.测试/path'), true);
  assert.equal(core.isSafeHttpsUrl('https://xn--fsqu00a.xn--0zwm56d/'), true);
  for (const url of ['https://example.com:99999/', 'https://example.com:abc/', 'https://user@例子.测试/']) {
    assert.equal(core.isSafeHttpsUrl(url), false, url);
  }
  assert.equal(core.isSafeHttpsUrl('https://example.com:8443/x'), true);
});

test('sanitizeState gives embedded cards with numeric, missing or duplicate ids usable ids', () => {
  const fallback = { config: { name: 'demo' }, opportunities: [], growth: [] };
  const cleaned = core.sanitizeState({
    config: { name: 'x' },
    opportunities: [{ id: 1, name: 'A' }, { id: 2, name: 'B' }, { name: 'C' }, { id: '1', name: 'D' }],
    growth: [{ id: 7, lesson: 'L' }]
  }, fallback);
  const ids = cleaned.opportunities.map(item => item.id);
  assert.ok(ids.every(id => typeof id === 'string' && id.length > 0));
  assert.equal(new Set(ids).size, ids.length);
  assert.equal(typeof cleaned.growth[0].id, 'string');
});

test('HTTPS check accepts browser-usable IPv6 literals and keeps them in sanitized state', () => {
  for (const url of ['https://[::1]/', 'https://[2001:db8::1]/docs', 'https://[2001:db8::1]:8443/x', 'https://[::1]:/', 'https://[::ffff:192.0.2.1]/']) {
    assert.equal(core.isSafeHttpsUrl(url), true, url);
  }
  for (const url of ['https://[not-an-ip]/', 'https://[::1', 'https://[]/', 'https://[::1]:99999/', 'https://[::1]:abc/', 'https://[2001:db8::1]extra/', 'https://[fe80::1%eth0]/', 'https://[v1.fe80::a+en1]/', 'https://user@[::1]/']) {
    assert.equal(core.isSafeHttpsUrl(url), false, url);
  }
  const fallback = { config: { name: 'demo' }, opportunities: [], growth: [] };
  const cleaned = core.sanitizeState({
    config: { name: 'x' },
    opportunities: [{ id: 'v6', name: 'IPv6', source: { label: '公开来源', url: 'https://[2001:db8::1]/docs' }, status: 'pending' }],
    growth: []
  }, fallback);
  assert.equal(cleaned.opportunities[0].source.url, 'https://[2001:db8::1]/docs');
});
