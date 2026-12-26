// The real extension in a real Chromium, against a local stand-in for claude.ai.
// Every host name resolves to this machine, so nothing reaches the real site.
// Usage: task test-browser
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright');
const https = require('node:https'), http = require('node:http'), fs = require('node:fs');
const os = require('node:os'), path = require('node:path'), { execFileSync } = require('node:child_process');

const EXT = path.resolve(__dirname, '../..');
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'claude-usage-'));
execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=claude.ai',
  '-keyout', `${dir}/key`, '-out', `${dir}/cert`], { stdio: 'ignore' });
const tls = { key: fs.readFileSync(`${dir}/key`), cert: fs.readFileSync(`${dir}/cert`) };
const go = to => `<script>location.href=${JSON.stringify(to)}</script>`;
const LOGIN = '/login?from=logout&reauth=1&returnTo=%2Fsettings%2Fusage';
const usage = ['Plan usage limits', 'Current session', 'Resets in 20 min', '10% used', 'Weekly limits', 'All models', '32% used'];
const cases = {
  'signed out, by redirect': ['signed_out', { '/settings/usage': r => r.writeHead(302, { location: LOGIN }).end(), '/login': r => r.end('Log in') }],
  'signed out, by script': ['signed_out', { '/settings/usage': r => r.end(go('/new#settings/usage')), '/new': r => r.end(go('/logout?involuntary=1')),
    '/logout': r => r.writeHead(302, { location: LOGIN }).end(), '/login': r => r.end('Log in') }],
  'page changed': ['page_changed', { '/settings/usage': r => r.end('A new design') }],
  'no connection': ['page_unreachable', null],
  'working': [undefined, { '/settings/usage': r => r.end(usage.map(l => `<div>${l}</div>`).join('')) }],
};

async function run(name, [want, pages], index) {
  const site = https.createServer(tls, (q, r) => {
    r.setHeader('content-type', 'text/html');
    const page = pages?.[q.url.split('?')[0]];
    page ? page(r) : r.writeHead(404).end();
  });
  await new Promise(done => site.listen(0, '127.0.0.1', done));
  const port = pages ? site.address().port : 1;
  let post;
  const posted = new Promise(done => { post = done; });
  const collector = http.createServer((q, r) => {
    r.setHeader('X-Claude-Usage-Server', 'test'); r.setHeader('access-control-allow-origin', '*');
    if (q.url === '/hello') return r.end('{"app":"claude-usage","version":"test"}');
    let body = ''; q.on('data', d => { body += d; }).on('end', () => { r.end('ok'); if (body) post(body); });
  });
  await new Promise(done => collector.listen(0, '127.0.0.1', done));
  // Each case has its own copy of the extension, whose first port is this case's collector.
  const ext = path.join(dir, `ext${index}`);
  fs.cpSync(EXT, ext, { recursive: true, filter: f => !f.includes(`${path.sep}test`) });
  const own = collector.address().port;
  for (const file of ['background.js', 'manifest.json']) {
    const text = fs.readFileSync(`${ext}/${file}`, 'utf8');
    if (!text.includes('7331')) throw new Error(`${file} no longer names port 7331`);
    fs.writeFileSync(`${ext}/${file}`, text.replaceAll('7331', String(own)));
  }
  const browser = await chromium.launchPersistentContext(path.join(dir, `profile${index}`), {
    channel: 'chromium', headless: true, ignoreHTTPSErrors: true,
    args: [`--disable-extensions-except=${ext}`, `--load-extension=${ext}`, '--ignore-certificate-errors',
      `--host-resolver-rules=MAP claude.ai:443 127.0.0.1:${port}, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1`],
  });
  let deadline;
  try {
    const body = await Promise.race([posted, new Promise((_, no) => { deadline = setTimeout(() => no(new Error('nothing was posted in 80 s')), 80_000); })]);
    const data = JSON.parse(body);
    if (data._problem !== want) throw new Error(`reported ${data._problem}, expected ${want}`);
    if (want ? /claude\.ai|returnTo|Log in|design/i.test(body) : data.meters.length !== 2) throw new Error(`unexpected content: ${body}`);
    console.log(`PASS  ${name}: ${want || data.meters.length + ' meters'}`);
    return true;
  } catch (error) { console.log(`FAIL  ${name}: ${error.message}`); return false; }
  finally { clearTimeout(deadline); await browser.close(); site.close(); collector.close(); }
}
Promise.all(Object.entries(cases).map(([name, value], i) => run(name, value, i)))
  .then(results => { fs.rmSync(dir, { recursive: true, force: true }); process.exit(results.every(Boolean) ? 0 : 1); });
