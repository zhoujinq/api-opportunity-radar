import test from 'node:test';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn, execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const CHROME = process.env.CHROME_PATH || '/usr/bin/google-chrome';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.woff2': 'font/woff2',
  '.md': 'text/markdown; charset=utf-8',
};

function serveDir(dir) {
  return new Promise(resolve => {
    const server = http.createServer((req, res) => {
      const urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
      let filePath = path.join(dir, urlPath === '/' ? 'index.html' : urlPath);
      if (fs.existsSync(filePath) && fs.statSync(filePath).isDirectory()) {
        filePath = path.join(filePath, 'index.html');
      }
      if (!fs.existsSync(filePath)) {
        res.writeHead(404);
        res.end('Not found');
        return;
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port }));
  });
}

async function launchPage(url, width = 1440, height = 900) {
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'radar-e2e-'));
  const chrome = spawn(CHROME, [
    '--headless=new',
    '--no-sandbox',
    '--disable-gpu',
    '--remote-debugging-port=0',
    '--window-size=' + width + ',' + height,
    '--user-data-dir=' + profileDir,
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });

  const wsUrl = await new Promise((resolve, reject) => {
    let buf = '';
    const timer = setTimeout(() => reject(new Error('Chrome startup timeout: ' + buf)), 15000);
    chrome.stderr.on('data', chunk => {
      buf += chunk.toString();
      const match = buf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) { clearTimeout(timer); resolve(match[1]); }
    });
  });

  const ws = new WebSocket(wsUrl);
  await new Promise(r => ws.addEventListener('open', r, { once: true }));
  let seq = 0;
  const pending = new Map();
  const consoleErrors = [];
  const pageErrors = [];
  const badResponses = [];

  ws.addEventListener('message', ev => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      pending.get(msg.id)(msg);
      pending.delete(msg.id);
      return;
    }
    if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      consoleErrors.push(msg.params);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      pageErrors.push(msg.params);
    } else if (msg.method === 'Log.entryAdded' && msg.params.entry.level === 'error') {
      consoleErrors.push(msg.params.entry);
    } else if (msg.method === 'Network.responseReceived' && msg.params.response.status >= 400) {
      badResponses.push({ url: msg.params.response.url, status: msg.params.response.status });
    }
  });

  const send = (method, params = {}, sessionId) => new Promise(resolve => {
    const id = ++seq;
    pending.set(id, resolve);
    ws.send(JSON.stringify(sessionId ? { id, method, params, sessionId } : { id, method, params }));
  });

  const { result: { targetInfos } } = await send('Target.getTargets');
  const pageTarget = targetInfos.find(t => t.type === 'page');
  const { result: { sessionId } } = await send('Target.attachToTarget', { targetId: pageTarget.targetId, flatten: true });

  await send('Page.enable', {}, sessionId);
  await send('Runtime.enable', {}, sessionId);
  await send('Network.enable', {}, sessionId);
  await send('Log.enable', {}, sessionId);
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width <= 420 }, sessionId);

  const evalJs = async (expression) => {
    const res = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }, sessionId);
    if (res.result?.exceptionDetails) {
      throw new Error('Eval error: ' + JSON.stringify(res.result.exceptionDetails));
    }
    return res.result?.result?.value;
  };

  await send('Page.navigate', { url }, sessionId);
  await new Promise(r => setTimeout(r, 800));

  return {
    evalJs,
    consoleErrors,
    pageErrors,
    badResponses,
    async reload() {
      await send('Page.reload', {}, sessionId);
      await new Promise(r => setTimeout(r, 600));
    },
    async setViewport(w, h) {
      await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: w <= 420 }, sessionId);
      await new Promise(r => setTimeout(r, 200));
    },
    async close() {
      ws.close();
      chrome.kill('SIGKILL');
      await new Promise(r => setTimeout(r, 150));
      fs.rmSync(profileDir, { recursive: true, force: true });
    }
  };
}

test('E2E: desktop & mobile render cleanly with 0 errors and full interactive workflow', { skip: !fs.existsSync(CHROME) }, async () => {
  const { server, port } = await serveDir(ROOT);
  const page = await launchPage('http://127.0.0.1:' + port + '/', 1440, 900);
  try {
    // 1. Initial render & zero errors
    const init = await page.evalJs(`({
      title: document.title,
      total: document.querySelector('#stat-total').textContent,
      growth: document.querySelector('#stat-growth').textContent,
      follow: document.querySelector('#stat-follow').textContent,
      cards: document.querySelectorAll('.opportunity').length,
      overflowX: document.documentElement.scrollWidth > window.innerWidth
    })`);
    assert.equal(init.total, '03');
    assert.equal(init.growth, '02');
    assert.equal(init.follow, '00');
    assert.equal(init.cards, 3);
    assert.equal(init.overflowX, false);

    // 2. Mobile 390px no horizontal overflow
    await page.setViewport(390, 844);
    const mobileOverflow = await page.evalJs('document.documentElement.scrollWidth > window.innerWidth');
    assert.equal(mobileOverflow, false, '390px mobile viewport must not overflow horizontally');
    await page.setViewport(1440, 900);

    // 3. Review status change persists across reload
    await page.evalJs(`document.querySelector('[data-review="follow"][data-id="n8n"]').click()`);
    assert.equal(await page.evalJs(`document.querySelector('#stat-follow').textContent`), '01');
    await page.reload();
    assert.equal(await page.evalJs(`document.querySelector('#stat-follow').textContent`), '01');

    // 4. Stale form validation error clears when dialog is closed and reopened
    await page.evalJs(`document.querySelector('[data-open="opportunity-dialog"]').click()`);
    await page.evalJs(`document.querySelector('#opportunity-form button[type="submit"]').click()`);
    const errText = await page.evalJs(`document.querySelector('#opportunity-form .form-error').textContent`);
    assert.ok(errText.length > 0, 'Empty submit should display validation error');
    await page.evalJs(`document.querySelector('#opportunity-dialog [data-close]').click()`);
    await page.evalJs(`document.querySelector('[data-open="opportunity-dialog"]').click()`);
    const reopenedErr = await page.evalJs(`document.querySelector('#opportunity-form .form-error').textContent`);
    assert.equal(reopenedErr, '', 'Reopening dialog must clear stale validation error');

    // 5. Add opportunity with padded HTTPS URL
    await page.evalJs(`(() => {
      const f = document.querySelector('#opportunity-form');
      f.elements.name.value = 'Acme AI';
      f.elements.url.value = '  https://github.com/acme/ai  ';
      f.elements.signal.value = 'Public API v2 release';
      f.elements.hypothesis.value = 'Needs multi-model routing validation';
      f.elements.buyer.value = 'Platform Engineering Lead';
      f.elements.nextAction.value = 'Review public benchmark issue';
      f.requestSubmit();
    })()`);
    assert.equal(await page.evalJs(`document.querySelector('#stat-total').textContent`), '04');

    // 6. Add growth item
    await page.evalJs(`document.querySelector('[data-open="growth-dialog"]').click()`);
    await page.evalJs(`(() => {
      const f = document.querySelector('#growth-form');
      f.elements.lesson.value = '学会用变异测试验证测试网是否真能抓错。';
      f.elements.project.value = '商机雷达加固';
      f.elements.conversation.value = '2026-12-22 / 工程加固';
      f.elements.evidence.value = '故意破坏逻辑后测试立刻失败。';
      f.elements.businessLink.value = '减少周报导出时的静默损坏。';
      f.elements.nextExperiment.value = '把变异检查纳入每次发布。';
      f.requestSubmit();
    })()`);
    assert.equal(await page.evalJs(`document.querySelector('#stat-growth').textContent`), '03');

    // 7. Customize radar settings
    await page.evalJs(`document.querySelector('[data-open="settings-dialog"]').click()`);
    await page.evalJs(`(() => {
      const f = document.querySelector('#settings-form');
      f.elements.name.value = '机器人出海雷达';
      f.elements.period.value = '2026.12.22—12.28';
      f.requestSubmit();
    })()`);
    assert.ok((await page.evalJs('document.title')).includes('机器人出海雷达'));

    // 8. Export markdown captures updated state without error
    const exportedText = await page.evalJs(`(() => {
      let captured = null;
      const origCreate = URL.createObjectURL;
      URL.createObjectURL = blob => { captured = blob; return origCreate.call(URL, blob); };
      document.querySelector('[data-action="export"]').click();
      URL.createObjectURL = origCreate;
      return captured.text();
    })()`);
    assert.ok(exportedText.includes('# 机器人出海雷达'));
    assert.ok(exportedText.includes('Acme AI'));
    assert.ok(exportedText.includes('学会用变异测试验证测试网是否真能抓错。'));

    // 9. Reset restores demo snapshot
    await page.evalJs(`document.querySelector('[data-action="reset"]').click()`);
    assert.equal(await page.evalJs(`document.querySelector('#stat-total').textContent`), '03');
    assert.equal(await page.evalJs(`document.querySelector('#stat-growth').textContent`), '02');
    assert.equal(await page.evalJs(`document.querySelector('#stat-follow').textContent`), '00');

    assert.deepEqual(page.consoleErrors, [], 'Expected 0 console errors');
    assert.deepEqual(page.pageErrors, [], 'Expected 0 page errors');
    assert.deepEqual(page.badResponses, [], 'Expected 0 HTTP >= 400 responses (including favicon)');
  } finally {
    await page.close();
    server.close();
  }
});

test('E2E: radar.py exported site with multiline strings renders with 0 errors', { skip: !fs.existsSync(CHROME) }, async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'radar-export-'));
  const wsDir = path.join(tmpDir, 'ws');
  const siteDir = path.join(tmpDir, 'site');
  const radarPy = path.join(ROOT, 'skill', 'api-opportunity-radar', 'scripts', 'radar.py');
  try {
    execFileSync('python3', [radarPy, 'init', '--root', wsDir]);
    const oppPath = path.join(wsDir, 'opportunities.json');
    const opp = JSON.parse(fs.readFileSync(oppPath, 'utf8'));
    opp[0].signal = 'Line 1\nLine 2 with \\1 and </script> safe';
    fs.writeFileSync(oppPath, JSON.stringify(opp, null, 2), 'utf8');
    execFileSync('python3', [radarPy, 'site', '--root', wsDir, '--output', siteDir]);

    const { server, port } = await serveDir(siteDir);
    const page = await launchPage('http://127.0.0.1:' + port + '/', 1440, 900);
    try {
      const firstSignal = await page.evalJs(`document.querySelector('.opportunity .signal')?.textContent`);
      assert.equal(firstSignal, opp[0].signal);
      assert.deepEqual(page.consoleErrors, []);
      assert.deepEqual(page.pageErrors, []);
      assert.deepEqual(page.badResponses, []);
    } finally {
      await page.close();
      server.close();
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('E2E: broken localStorage, unsafe links and review focus stay usable', { skip: !fs.existsSync(CHROME) }, async () => {
  const { server, port } = await serveDir(ROOT);
  const page = await launchPage('http://127.0.0.1:' + port + '/', 1440, 900);
  try {
    const cases = [
      ['null item', JSON.stringify({ config: { name: 'x' }, opportunities: [null], growth: [] })],
      ['missing source', JSON.stringify({ config: { name: 'x' }, opportunities: [{ id: 'a', name: 'A', status: 'pending' }], growth: [] })],
      ['unsafe link', JSON.stringify({ config: { name: 'x' }, opportunities: [{ id: 'a', name: '<img src=x onerror=alert(1)>', source: { label: 'L', url: 'javascript:alert(1)' }, signal: 's', hypothesis: 'h', buyer: 'b', nextAction: 'n', status: 'constructor' }], growth: [null, { lesson: 'ok', project: 'p', conversation: 'c', evidence: 'e', businessLink: 'b', nextExperiment: 'n' }] })]
    ];
    for (const [label, raw] of cases) {
      await page.evalJs(`localStorage.setItem('api-opportunity-radar-v1', ${JSON.stringify(raw)})`);
      await page.reload();
      const info = await page.evalJs(`({
        cards: document.querySelectorAll('.opportunity').length,
        hrefs: [...document.querySelectorAll('a.source-link')].map(a => a.getAttribute('href')),
        imgs: document.querySelectorAll('#opportunity-list img, #growth-list img').length,
        status: [...document.querySelectorAll('.status')].map(s => s.textContent),
        growth: document.querySelectorAll('.growth-item').length
      })`);
      if (label === 'null item') assert.equal(info.cards, 0, 'a null-only draft should drop the broken card without crashing');
      else assert.ok(info.cards >= 1, label + ' should still render cards');
      assert.equal(page.pageErrors.length, 0, label + ' page errors: ' + JSON.stringify(page.pageErrors));
      assert.equal(info.imgs, 0, label + ' must not inject elements');
      assert.ok(info.hrefs.every(href => /^https:\/\//i.test(href)), label + ' hrefs: ' + JSON.stringify(info.hrefs));
      assert.ok(info.status.every(text => text === '待人工审核' || text === '进入跟进' || text === '暂缓'), label + ' status ' + JSON.stringify(info.status));
    }

    await page.evalJs(`localStorage.removeItem('api-opportunity-radar-v1')`);
    await page.reload();
    await page.evalJs(`document.querySelector('[data-review="follow"][data-id="n8n"]').focus()`);
    await page.evalJs(`document.activeElement.click()`);
    const focused = await page.evalJs(`({ review: document.activeElement?.dataset?.review || '', id: document.activeElement?.dataset?.id || '', follow: document.querySelector('#stat-follow').textContent })`);
    assert.equal(focused.follow, '01');
    assert.equal(focused.review, 'follow');
    assert.equal(focused.id, 'n8n');

    await page.evalJs(`document.querySelector('[data-review="pending"][data-id="n8n"]').click()`);
    assert.equal(await page.evalJs(`document.querySelector('#stat-follow').textContent`), '00');
    assert.equal(await page.evalJs(`document.querySelector('.opportunity[data-id="n8n"] .status').textContent`), '待人工审核');

    await page.setViewport(390, 844);
    const mobile = await page.evalJs(`({
      overflow: document.documentElement.scrollWidth > window.innerWidth,
      buttons: document.querySelectorAll('.opportunity[data-id="n8n"] [data-review]').length,
      minHeight: Math.min(...[...document.querySelectorAll('.review-buttons .btn')].map(b => b.getBoundingClientRect().height))
    })`);
    assert.equal(mobile.overflow, false);
    assert.equal(mobile.buttons, 3);
    assert.ok(mobile.minHeight >= 44, 'mobile review buttons should be at least 44px tall, got ' + mobile.minHeight);

    assert.deepEqual(page.consoleErrors, [], 'Expected 0 console errors');
    assert.deepEqual(page.pageErrors, [], 'Expected 0 page errors');
    assert.deepEqual(page.badResponses, [], 'Expected 0 HTTP >= 400 responses');
  } finally {
    await page.close();
    server.close();
  }
});

test('E2E: embedded duplicate or numeric ids, IDN sources and long unbroken text stay usable', { skip: !fs.existsSync(CHROME) }, async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'radar-r22-'));
  const siteDir = path.join(tmpDir, 'site');
  fs.cpSync(ROOT, siteDir, { recursive: true, filter: src => !src.includes(path.sep + '.git') });
  const indexPath = path.join(siteDir, 'index.html');
  let html = fs.readFileSync(indexPath, 'utf8');
  const block = html.match(/const INITIAL_DATA = (\{[\s\S]*?\n    \});\n/);
  assert.ok(block, 'INITIAL_DATA block');
  const data = vm.runInNewContext(`(${block[1]})`);
  data.opportunities[0].id = 1;
  data.opportunities[1].id = 1;
  delete data.opportunities[2].id;
  data.opportunities[0].source.url = 'https://例子.测试/path';
  data.opportunities[1].buyer = 'b'.repeat(160);
  data.opportunities[1].nextAction = 'n'.repeat(240);
  data.opportunities[1].signal = 'https://example.com/' + 'a'.repeat(560);
  data.growth[0].evidence = 'G'.repeat(600);
  html = html.replace(block[0], 'const INITIAL_DATA = ' + JSON.stringify(data) + ';\n');
  fs.writeFileSync(indexPath, html, 'utf8');

  const { server, port } = await serveDir(siteDir);
  const page = await launchPage('http://127.0.0.1:' + port + '/', 1440, 900);
  const statuses = "[...document.querySelectorAll('.opportunity')].map(a => a.querySelector('h3').textContent + ':' + a.querySelector('.status').textContent)";
  try {
    const ids = await page.evalJs("[...document.querySelectorAll('.opportunity')].map(a => a.dataset.id)");
    assert.equal(new Set(ids).size, 3, 'embedded ids must be unique: ' + JSON.stringify(ids));
    await page.evalJs("document.querySelectorAll('.opportunity')[1].querySelector('[data-review=\"follow\"]').click()");
    assert.deepEqual(await page.evalJs(statuses), ['n8n:待人工审核', 'Dify:进入跟进', 'Flowise:暂缓']);
    await page.evalJs("document.querySelectorAll('.opportunity')[2].querySelector('[data-review=\"hold\"]').click()");
    await page.evalJs("document.querySelectorAll('.opportunity')[0].querySelector('[data-review=\"follow\"]').click()");
    const expected = ['n8n:进入跟进', 'Dify:进入跟进', 'Flowise:暂缓'];
    assert.deepEqual(await page.evalJs(statuses), expected);
    assert.equal(await page.evalJs("document.querySelector('#stat-follow').textContent"), '02');
    await page.reload();
    assert.deepEqual(await page.evalJs(statuses), expected, 'review choices persist after reload');

    const firstSource = await page.evalJs("(() => { const n = document.querySelector('.opportunity .source-link'); return { tag: n.tagName, href: n.getAttribute('href') }; })()");
    assert.equal(firstSource.tag, 'A', 'IDN HTTPS source should stay a link');
    assert.match(firstSource.href, /^https:\/\//);

    for (const [w, h] of [[1440, 900], [390, 844]]) {
      await page.setViewport(w, h);
      const size = await page.evalJs('({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })');
      assert.ok(size.sw <= size.iw, 'long unbroken text must not overflow at ' + w + ': ' + JSON.stringify(size));
    }
    assert.deepEqual(page.pageErrors, []);
    assert.deepEqual(page.consoleErrors, []);
  } finally {
    await page.close();
    server.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
