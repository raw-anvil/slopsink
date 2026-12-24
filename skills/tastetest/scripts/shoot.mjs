#!/usr/bin/env node
// Screenshot a local HTML file in light mode, dark mode and at phone width.
// node shoot.mjs PAGE.html OUT_DIR     Needs Node 22+ and Chrome or Chromium (or CHROME_PATH).
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const [page, out] = process.argv.slice(2);
const die = (message) => { console.error(message); process.exit(2); };
if (!page || !out || !existsSync(page)) die('usage: node shoot.mjs PAGE.html OUT_DIR');
if (typeof WebSocket === 'undefined') die('Node 22 or newer is needed');
const chrome = [
  process.env.CHROME_PATH,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser',
].find((p) => p && existsSync(p));
if (!chrome) die('Chrome not found. Set CHROME_PATH.');
mkdirSync(out, { recursive: true });

// Light is captured in full. Dark and phone get the top part, to keep judging affordable.
const VIEWS = [
  { name: 'light', width: 1280, height: 800, scheme: 'light', step: 1600, max: 12 },
  { name: 'dark', width: 1280, height: 800, scheme: 'dark', step: 1600, max: 3 },
  { name: 'phone', width: 390, height: 844, scheme: 'light', step: 2400, max: 3, mobile: true },
];

const profile = mkdtempSync(join(tmpdir(), 'tastetest-chrome-'));
const proc = spawn(chrome, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`, '--no-first-run', '--hide-scrollbars', '--disable-extensions', 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
const stop = () => { proc.kill('SIGKILL'); try { rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 }); } catch { /* the OS clears its temp folder */ } };
const guard = setTimeout(() => { stop(); die('timed out after 60 seconds'); }, 60000);

try {
  const url = await new Promise((ok, no) => {
    let text = '';
    proc.stderr.on('data', (d) => { text += d; const m = text.match(/ws:\/\/\S+/); if (m) ok(m[0]); });
    proc.on('error', no);
    proc.on('exit', () => no(new Error('Chrome exited at once')));
  });
  const ws = new WebSocket(url);
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = () => no(new Error('cannot talk to Chrome')); });
  let id = 0;
  const waiting = new Map(), listeners = [];
  ws.onmessage = ({ data }) => {
    const m = JSON.parse(data);
    if (!m.id) return listeners.forEach((f) => f(m));
    const w = waiting.get(m.id);
    waiting.delete(m.id);
    m.error ? w.no(new Error(m.error.message)) : w.ok(m.result);
  };
  const call = (method, params = {}, sessionId) => new Promise((ok, no) => { waiting.set(++id, { ok, no }); ws.send(JSON.stringify({ id, method, params, sessionId })); });

  for (const v of VIEWS) {
    const { targetId } = await call('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await call('Target.attachToTarget', { targetId, flatten: true });
    const send = (m, p) => call(m, p, sessionId);
    const loaded = new Promise((ok) => listeners.push((m) => { if (m.sessionId === sessionId && m.method === 'Page.loadEventFired') ok(); }));
    await send('Page.enable');
    await send('Emulation.setDeviceMetricsOverride', { width: v.width, height: v.height, deviceScaleFactor: 1, mobile: !!v.mobile });
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: v.scheme }, { name: 'prefers-reduced-motion', value: 'reduce' }] });
    await send('Page.navigate', { url: pathToFileURL(resolve(page)).href });
    await Promise.race([loaded, new Promise((r) => setTimeout(r, 10000))]);
    await new Promise((r) => setTimeout(r, 400));
    const { result } = await send('Runtime.evaluate', { expression: 'document.documentElement.scrollHeight', returnByValue: true });
    const save = async (name, y, height) => {
      const clip = { x: 0, y, width: v.width, height, scale: 1 };
      const { data } = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true, clip });
      writeFileSync(join(out, `${v.name}-${name}.png`), Buffer.from(data, 'base64'));
    };
    await save('first', 0, v.height);
    for (let y = 0, n = 1; y < result.value && n <= v.max; y += v.step, n++) await save(n, y, Math.min(v.step, result.value - y));
    await call('Target.closeTarget', { targetId });
  }
  clearTimeout(guard); stop(); process.exit(0);
} catch (e) { stop(); die(`screenshot failed: ${e.message ?? e}`); }
