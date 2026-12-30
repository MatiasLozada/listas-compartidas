// No browser libraries or downloads: Node 22 + installed Edge/Chrome via CDP.
// Run npm run test:ui. Uses only loopback servers and an isolated temporary database.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, writeFile, rm } from 'node:fs/promises';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const root = path.dirname(frontend);
const testRoot = path.join(root, '.test-data');
await mkdir(testRoot, { recursive: true });
const results = await mkdtemp(path.join(testRoot, 'ui-uruk-v4-'));
const temp = await mkdtemp(path.join(testRoot, 'browser-'));
const processes = [];
const clients = [];
const report = [];
const runtimeErrors = [];
const screenshotErrors = [];
const browserPath = process.env.BROWSER_PATH || [
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/chromium', '/usr/bin/google-chrome'
].find(existsSync);
if (!browserPath) throw new Error('No hay Edge/Chrome instalado. Configurá BROWSER_PATH; esta prueba no descarga navegadores.');

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(fn, label, timeout = 12000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (await fn()) return;
    await delay(70);
  }
  throw new Error('Tiempo agotado: ' + label);
}
async function freePort() {
  const server = net.createServer();
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  await new Promise(resolve => server.close(resolve));
  return port;
}
function launch(command, args, options = {}) {
  const process = spawn(command, args, { cwd: root, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], ...options });
  process.output = '';
  process.stdout.on('data', data => { process.output += data; });
  process.stderr.on('data', data => { process.output += data; });
  process.on('error', error => { process.launchError = error; });
  processes.push(process);
  return process;
}
async function stop(process) {
  if (!process || process.exitCode !== null || process.signalCode !== null) return;
  process.kill();
  await until(() => process.exitCode !== null || process.signalCode !== null, 'detener proceso', 5000);
}
async function healthy(url, process) {
  await until(async () => {
    if (process.launchError) throw process.launchError;
    if (process.exitCode !== null) throw new Error(process.output);
    try { return (await fetch(url)).ok; } catch { return false; }
  }, url);
}
class CDP {
  constructor(url) {
    this.socket = new WebSocket(url);
    this.pending = new Map();
    this.id = 0;
    this.socket.addEventListener('message', event => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const pending = this.pending.get(message.id);
        if (pending) {
          clearTimeout(pending.timer);
          this.pending.delete(message.id);
          message.error ? pending.reject(new Error(JSON.stringify(message.error))) : pending.resolve(message.result);
        }
      } else if (message.method === 'Runtime.exceptionThrown') {
        runtimeErrors.push(message.params.exceptionDetails);
      } else if (message.method === 'Fetch.requestPaused') {
        const request = message.params;
        const url = new URL(request.request.url);
        const allowed = ['127.0.0.1', 'localhost'].includes(url.hostname) || ['data:', 'about:'].includes(url.protocol);
        this.send(allowed ? 'Fetch.continueRequest' : 'Fetch.failRequest',
          { requestId: request.requestId, ...(!allowed ? { errorReason: 'BlockedByClient' } : {}) }).catch(() => {});
      }
    });
    this.ready = new Promise((resolve, reject) => {
      this.socket.addEventListener('open', resolve, { once: true });
      this.socket.addEventListener('error', reject, { once: true });
    });
    clients.push(this);
  }
  async send(method, params = {}) {
    await this.ready;
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('CDP timeout: ' + method)); }, method === 'Page.captureScreenshot' ? 30000 : 12000);
      this.pending.set(id, { resolve, reject, timer });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const response = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (response.exceptionDetails) throw new Error(JSON.stringify(response.exceptionDetails));
    return response.result.value;
  }
  async wait(expression, label = expression) { await until(() => this.eval('Boolean(' + expression + ')'), label); }
  close() { this.socket.close(); }
}
const q = JSON.stringify;
async function setValue(page, selector, value) {
  await page.eval(`(() => { const e=document.querySelector(${q(selector)}); for(let d=e?.closest('details');d;d=d.parentElement?.closest('details')) { if(!d.open) d.querySelector('summary').click(); } })()`);
  await page.eval(`(() => {
    const element = document.querySelector(${q(selector)});
    if (!element) throw new Error('Missing input: ' + ${q(selector)});
    const proto = element.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(element, ${q(value)});
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
}
async function click(page, selector) {
  await page.eval(`(() => { const e=document.querySelector(${q(selector)}); for(let d=e?.closest('details');d;d=d.parentElement?.closest('details')) { if(!d.open && e!==d.querySelector('summary')) d.querySelector('summary').click(); } })()`);
  await page.eval(`(() => {
    const element = document.querySelector(${q(selector)});
    if (!element || element.disabled) throw new Error('Missing or disabled: ' + ${q(selector)});
    element.click();
  })()`);
}
async function button(page, text) {
  await page.eval(`(() => {
    const element = [...document.querySelectorAll('button')].find(b => b.textContent === ${q(text)} || b.firstChild?.textContent.trim() === ${q(text)} || b.getAttribute('aria-label') === ${q(text)});
    if (!element || element.disabled) throw new Error('Missing or disabled button: ' + ${q(text)});
    element.click();
  })()`);
}
async function touchSwipe(page, selector, dx, dy) {
  await page.send('Page.bringToFront');
  const point = await page.eval(`(() => {
    const card = document.querySelector(${q(selector)});
    if (!card) throw new Error('Swipe target not found: ' + ${q(selector)});
    card.scrollIntoView({block:'center',inline:'nearest'});
    const r = card.getBoundingClientRect();
    const x = Math.round(r.left + (${dx} > 0 ? 26 : ${dx} < 0 ? r.width - 26 : r.width/2));
    const y = Math.round(r.top + 8);
    const hit=document.elementFromPoint(x,y);
    if (!card.contains(hit) || hit.closest('button,input,a,select,textarea')) throw new Error('Swipe coordinate outside non-interactive target: ' + hit?.outerHTML?.slice(0,250));
    return {x,y};
  })()`);
  const eventPoint = (x,y) => ({x,y,id:1,radiusX:3,radiusY:3,force:1});
  await page.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[eventPoint(point.x,point.y)]});
  for (let step=1;step<=4;step++) {
    await delay(40);
    await page.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[eventPoint(Math.round(point.x+dx*step/4),Math.round(point.y+dy*step/4))]});
  }
  await page.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  await delay(300);
}
const idle = page => page.wait("document.querySelector('.main-panel')?.getAttribute('aria-busy') === 'false'");
async function screenshot(page, name) {
  // Headless Chromium may stall when capturing an inactive tab after emulation.
  // Capture failures are reported separately and never skip functional assertions.
  try {
    await page.send('Page.bringToFront');
    const image = await page.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
    await writeFile(path.join(results, name + '.png'), Buffer.from(image.data, 'base64'));
  } catch (error) {
    screenshotErrors.push({ name, error: error.message });
    console.warn('CAPTURE FAILED ' + name + ': ' + error.message);
  }
}
function pass(name) { report.push(name); console.log('PASS ' + name); }

let backend;
try {
  const backendPort = await freePort();
  const frontendPort = await freePort();
  const db = path.join(temp, 'test.sqlite3');
  const seed = launch(process.env.PYTHON || 'python', ['-c',
    'from backend.tests.legacy_fixture import create_legacy; import sys; create_legacy(sys.argv[1])', db]);
  await until(() => seed.exitCode !== null || seed.launchError, 'crear fixture v1');
  if (seed.launchError || seed.exitCode !== 0) throw new Error(seed.launchError?.message || seed.output);
  const backendArgs = ['-m', 'uvicorn', 'backend.main:create_app', '--factory', '--host', '127.0.0.1', '--port', String(backendPort)];
  const { LISTAS_ADMIN_USERNAME: ignoredAdmin, LISTAS_CREATE_KEY: ignoredKey, ...localTestEnv } = process.env;
  const backendOptions = { env: { ...localTestEnv, LISTAS_DB: db } };
  backend = launch(process.env.PYTHON || 'python', backendArgs, backendOptions);
  await healthy('http://127.0.0.1:' + backendPort + '/api/v1/health', backend);
  const vite = launch(process.execPath, [path.join(frontend, 'node_modules/vite/bin/vite.js'), 'preview', '--host', '127.0.0.1', '--port', String(frontendPort)],
    { cwd: frontend, env: { ...process.env, LISTAS_API_TARGET: 'http://127.0.0.1:' + backendPort } });
  const url = 'http://127.0.0.1:' + frontendPort;
  await healthy(url, vite);
  const profile = path.join(temp, 'profile');
  const browser = launch(browserPath, ['--headless=new', ...(process.platform==='linux'?['--no-sandbox','--disable-dev-shm-usage']:[]), '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',
    '--user-data-dir=' + profile, '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
    '--disable-component-update', '--disable-sync', '--disable-extensions', 'about:blank']);
  let debugPort;
  await until(async () => {
    if (browser.launchError) throw browser.launchError;
    try { debugPort = (await readFile(path.join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0]; return !!debugPort; }
    catch { return false; }
  }, 'iniciar Edge');
  const version = await (await fetch('http://127.0.0.1:' + debugPort + '/json/version')).json();
  const browserCDP = new CDP(version.webSocketDebuggerUrl);
  async function newPage(destination = url) {
    const { browserContextId } = await browserCDP.send('Target.createBrowserContext');
    const { targetId } = await browserCDP.send('Target.createTarget', { url: 'about:blank', browserContextId });
    const targets = await (await fetch('http://127.0.0.1:' + debugPort + '/json/list')).json();
    const page = new CDP(targets.find(t => t.id === targetId).webSocketDebuggerUrl);
    await page.send('Runtime.enable');
    await page.send('Page.enable');
    await page.send('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
    await page.send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await page.send('Page.addScriptToEvaluateOnNewDocument',{source:"try {if(localStorage.getItem('uruk-layout')===null)localStorage.setItem('uruk-layout','list')}catch{}"});
    await page.send('Page.navigate', { url: destination });
    await page.wait("document.querySelector('.auth-panel')");
    return page;
  }
  async function register(page, username, displayName) {
    await button(page,'Crear una cuenta');
    await page.wait("document.querySelector('#auth-display')");
    await setValue(page,'#auth-display',displayName);
    await setValue(page,'#auth-username',username);
    await setValue(page,'#auth-password','a test password 123');
    await click(page,'#auth-submit');
    await page.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus && document.querySelector('.creation-panel').getAttribute('aria-busy') === 'false'");
  }
  const first = await newPage();
  assert.equal(await first.eval("document.querySelector('.hero-tagline').textContent"), 'Pequeñas tareas en un espacio en común.');
  assert.equal(await first.eval("document.querySelector('.hero-tagline br, .brand small')"), null);
  assert.equal(await first.eval("document.querySelector('.hero-tagline').getBoundingClientRect().height <= parseFloat(getComputedStyle(document.querySelector('.hero-tagline')).lineHeight) + 1"), true);
  await screenshot(first, 'inicio-escritorio');
  for (const width of [320, 390]) {
    await first.send('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:true});
    assert.equal(await first.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
    assert.equal(await first.eval("document.querySelector('.hero-tagline').getBoundingClientRect().height <= parseFloat(getComputedStyle(document.querySelector('.hero-tagline')).lineHeight) + 1"),true);
    await screenshot(first,'login-movil-' + width);
  }
  await first.send('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});
  await register(first, 'matias-a', 'Matías');
  await setValue(first, '.entry-grid .inline-form input', '   ');
  assert.equal(await first.eval("document.querySelector('.entry-grid .inline-form button').disabled"), true);
  await setValue(first, '.entry-grid section:nth-child(2) input', 'INVALIDO');
  await button(first, 'Entrar a la sala');
  await first.wait("document.querySelector('[role=alert]')?.textContent.includes('inválido')");
  pass('Validación de nombre vacío y código inválido en español');

  await setValue(first, '.entry-grid .inline-form input', 'Prueba compartida');
  await click(first, '.entry-grid .inline-form button');
  await idle(first);
  const code = await first.eval("document.querySelector('.invite code').textContent");
  assert.equal(code.length, 10);
  assert.match(await first.eval("document.querySelector('.room-header').innerText"), /Matías/);
  await setValue(first, '.board-form input', 'Compra semanal');
  await setValue(first, '.board-form select', 'simple');
  await click(first, '.board-form button');
  await first.wait("document.querySelector('.item-form')");
  await idle(first);
  assert.equal(await first.eval("document.querySelectorAll('.main-panel input[type=date], .main-panel select:not(.sort-field select):not([aria-label=Unidad])').length"), 0);
  assert.equal(await first.eval("!!document.querySelector('nav[aria-label=Listas]')"), false);
  assert.equal(await first.eval("document.querySelector('.item-form [aria-label=Cantidad]').value"), '1');
  assert.equal(await first.eval("document.querySelector('.item-form [aria-label=Unidad]').value"), 'Un');
  assert.deepEqual(await first.eval("[...document.querySelectorAll('.item-form [aria-label=Unidad] option')].map(e=>e.value)"),['Un','Kg','Gr']);
  await setValue(first, '.item-form input[name=title]', 'Pan');
  await button(first, 'Agregar elemento');
  await first.wait("document.querySelector('.task-check span')?.textContent === 'Pan'");
  await idle(first);
  assert.equal(await first.eval("document.querySelector('.item-quantity').textContent.trim()"),'1 Un');
  assert.equal(await first.eval("document.querySelector('.task').innerText.includes('Anotado por')"),false);
  await click(first, '.task input');
  await first.wait("!document.querySelector('.task')");
  await idle(first);
  await button(first, 'Hechos');
  await first.wait("document.querySelector('.task input')?.checked === true");
  assert.match(await first.eval("document.querySelector('.task').innerText"), /Realizado el .* por Matías/);
  assert.equal(await first.eval("document.querySelector('.task').innerText.includes('Anotado por')"),false);
  await click(first, '.task .text-button');
  await first.wait("document.querySelectorAll('.history li').length === 1");
  assert.equal(await first.eval("!!document.querySelector('.task + .item-history-inline, .task .item-history-inline')"),true);
  assert.match(await first.eval("document.querySelector('.item-history-inline').innerText"), /Anotado por Matías \(@matias-a\)/);
  assert.equal(await first.eval("(document.querySelector('.main-panel').innerText.match(/Anotado por/g)||[]).length"),1);
  await click(first, '.task input');
  await first.wait("!document.querySelector('.task')");
  await idle(first);
  await first.wait("document.querySelector('.item-history-inline .history')?.textContent.includes('Pan') && document.querySelectorAll('.history li').length===2");
  await button(first, 'Pendientes');
  await first.wait("document.querySelector('.task-check span')?.textContent === 'Pan'");
  await first.wait("!!document.querySelector('.task + .item-history-inline, .task .item-history-inline')");
  await click(first, '.task input');
  await first.wait("!document.querySelector('.task')");
  await idle(first);
  await first.wait("document.querySelectorAll('.history li').length === 3");
  // Selected history is above tasks when its card has moved away from this tab.
  assert.equal(await first.eval("document.querySelector('.item-history-inline').getBoundingClientRect().top <= document.querySelector('.tasks').getBoundingClientRect().top"),true);
  await button(first,'Hechos');
  await first.wait("document.querySelector('.task-check span')?.textContent==='Pan'");
  await click(first,'.task .text-button');
  await first.wait("!document.querySelector('.item-history-inline')");
  await button(first,'Pendientes');
  await setValue(first, '.item-form input[name=title]', 'Leche');
  await setValue(first, '.item-form [aria-label=Cantidad]', '1.5');
  await setValue(first, '.item-form [aria-label=Unidad]', 'Kg');
  await button(first, 'Agregar elemento');
  await first.wait("document.querySelector('.task-check span')?.textContent === 'Leche'");
  await idle(first);
  assert.equal(await first.eval("document.querySelector('.item-quantity').textContent.trim()"),'1,5 Kg');
  assert.equal(await first.eval("document.querySelector('.item-form [aria-label=Cantidad]').value"),'1');
  assert.equal(await first.eval("document.querySelector('.item-form [aria-label=Unidad]').value"),'Un');
  pass('Tablero simple: cantidades y unidades (por defecto 1 Un, decimal 1,5 Kg, opción Gr), Pendientes/Hechos e historial de autor único');
  // A real CDP touch stream is used, not synthetic React or DOM toggles.
  await first.send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await first.send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:1});
  // Keep the selected card's title separate from the quantity badge.
  const leche = ".task .item-swipe";
  for (const [dx,dy] of [[15,0],[-120,0],[12,105]]) {
    await touchSwipe(first,leche,dx,dy);
    await idle(first);
    assert.equal(await first.eval("document.querySelector('.task-check span')?.textContent==='Leche' && !document.querySelector('.task input').checked"),true);
  }
  await first.eval("window.__touchTrace=[]; for(const name of ['pointerdown','pointermove','pointerup','pointercancel','lostpointercapture','touchstart','touchmove','touchend','touchcancel']) document.addEventListener(name,e=>window.__touchTrace.push({name,x:e.clientX,y:e.clientY,primary:e.isPrimary,pointer:e.pointerType,target:e.target.className}),{capture:true,once:false});");
  await touchSwipe(first,leche,120,0);
  try { await first.wait("!document.querySelector('.task')"); }
  catch (e) { console.log('TOUCH TRACE', JSON.stringify(await first.eval('window.__touchTrace'))); await screenshot(first,'swipe-failure'); throw e; }
  await first.eval("window.__touchTrace=[]");
  await idle(first);
  await button(first,'Hechos'); await first.wait("document.querySelectorAll('.task').length===2"); await idle(first);
  assert.equal(await first.eval("document.querySelector('.task:nth-child(2) .item-quantity').textContent.trim()"),'1,5 Kg');
  const lecheDone = ".task:nth-child(2) .item-swipe";
  for (const [dx,dy] of [[-15,0],[120,0],[12,105]]) {
    await touchSwipe(first,lecheDone,dx,dy);
    await idle(first);
    assert.equal(await first.eval("document.querySelector('.task:nth-child(2) .task-check span')?.textContent==='Leche' && document.querySelector('.task:nth-child(2) input').checked"),true);
  }
  await touchSwipe(first,lecheDone,-120,0);
  await first.wait("document.querySelectorAll('.task').length===1"); await idle(first);
  await button(first,'Pendientes');
  await first.wait("document.querySelector('.task-check span')?.textContent==='Leche'"); await idle(first);
  assert.equal(await first.eval("document.querySelector('.task input').checked"),false);
  await click(first,'.task .text-button');
  await first.wait("document.querySelector('.item-history-inline .history')?.textContent.includes('Leche') && document.querySelectorAll('.history li').length===2");
  for (const width of [390,320]) {
    await first.send('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:true});
    assert.equal(await first.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
    await screenshot(first,'historial-inline-movil-'+width);
  }
  await first.send('Emulation.setTouchEmulationEnabled',{enabled:false});
  await first.send('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});
  pass('Gestos táctiles reales: deslizar a la derecha completa, izquierda reabre; gestos cortos, dirección incorrecta y verticales no cambian estado; historial inline responsive');

  await setValue(first, '.board-form input', 'Trabajo');
  await setValue(first, '.board-form select', 'multiple');
  await click(first, '.board-form button');
  await first.wait("document.querySelector('aside .inline-form')");
  await idle(first);
  await setValue(first, 'aside .inline-form input', 'Ideas');
  await click(first, 'aside .inline-form button');
  await first.wait("document.querySelector('.item-form')");
  await idle(first);
  await setValue(first, '.item-form input[name=title]', 'Preparar demo');
  await button(first, 'Agregar elemento');
  await first.wait("document.querySelector('.task-check span')?.textContent === 'Preparar demo'");
  await idle(first);
  await button(first, 'Hechos');
  await setValue(first, 'aside .inline-form input', 'Revisión');
  await click(first, 'aside .inline-form button');
  await first.wait("document.querySelector('.main-panel h2')?.textContent === 'Revisión'");
  await idle(first);
  assert.equal(await first.eval("document.querySelector('[data-tab=pending]').getAttribute('aria-selected')"), 'true');
  await button(first, 'Ideas');
  await first.wait("document.querySelector('.task-check span')?.textContent === 'Preparar demo'");
  await idle(first);
  assert.equal(await first.eval("document.querySelectorAll('nav[aria-label=Listas] button').length"), 2);
  pass('Tablero de varias listas, selección explícita y Pendientes por defecto al entrar');

  await button(first, 'Compra semanal');
  await first.wait("document.querySelector('.task-check span')?.textContent === 'Leche'");
  await idle(first);
  const second = await newPage();
  await register(second, 'matias-b', 'Matías');
  await setValue(second, '.entry-grid section:nth-child(2) input', code);
  await button(second, 'Entrar a la sala');
  await idle(second);
  await button(second, 'Compra semanal');
  await second.wait("document.querySelector('.task-check span')?.textContent === 'Leche'");
  await idle(second);
  await click(first, '.task input');
  await first.wait("!document.querySelector('.task')");
  await idle(first);
  await button(second, 'Actualizar');
  await second.wait("!document.querySelector('.task')");
  await idle(second);
  await button(second, 'Hechos');
  await second.wait("document.querySelectorAll('.task').length === 2");
  assert.match(await second.eval("document.querySelector('.task').innerText"), /Matías/);
  assert.deepEqual(await second.eval("[...document.querySelectorAll('.task .item-quantity')].map(e=>e.textContent.trim())"),['1 Un','1,5 Kg']);
  await click(second, '.task:nth-child(2) input');
  await second.wait("document.querySelectorAll('.task').length === 1");
  await idle(second);
  await button(second, 'Pendientes');
  await second.wait("document.querySelectorAll('.task').length === 1");
  await click(second, '.task input');
  await second.wait("!document.querySelector('.task')");
  await idle(second);
  await button(second, 'Hechos');
  await second.wait("document.querySelectorAll('.task').length === 2");
  assert.match(await second.eval("document.querySelector('.task:nth-child(2)').innerText"), /Realizado el .* por Matías \(@matias-b\)/);
  await screenshot(second, 'hechos-escritorio');
  // New desktop workspace: columns, search and card interactions.
  await click(second,'.view-switch button:first-child');
  await second.wait("document.querySelectorAll('.workflow-lane').length === 2");
  assert.deepEqual(await second.eval("[...document.querySelectorAll('.lane-count')].map(e=>e.textContent)"),['0','2']);
  await click(second,'.lane-done .task .text-button');
  await second.wait("document.querySelector('.item-history-panel .history')?.textContent.includes('Pan')");
  assert.equal(await second.eval("!!document.querySelector('.item-history-panel') && !document.querySelector('.item-history-panel').closest('.workflow-lane')"),true);
  assert.equal(await second.eval("document.querySelectorAll('.workflow-lane').length"),2);
  assert.equal(await second.eval("document.querySelector('.item-history-panel').getBoundingClientRect().left >= document.querySelector('.lane-done').getBoundingClientRect().right - 1"),true);
  await click(second,'.lane-done .task input'); await second.wait("document.querySelectorAll('.lane-pending .task').length===1");
  await idle(second);
  await second.wait("document.querySelector('.item-history-panel .history')?.textContent.includes('Pan') && document.querySelectorAll('.item-history-panel .history li').length>=4");
  await screenshot(second,'tablero-escritorio-historial');
  await setValue(second,'.search-field input','no existe');
  assert.equal(await second.eval("document.querySelectorAll('.workflow-lane .task').length"),0);
  await setValue(second,'.search-field input','');
  await click(second,'.lane-pending .task input');
  await second.wait("document.querySelectorAll('.lane-done .task').length===2"); await idle(second);
  await setValue(second,'.sort-field select','reverse');
  assert.deepEqual(await second.eval("[...document.querySelectorAll('.lane-done .task-check span')].map(e=>e.textContent)"),['Leche','Pan']);
  await setValue(second,'.sort-field select','default');
  await click(second,'.view-switch button:nth-child(2)');
  await second.wait("document.querySelector('[data-tab=done]')");
  await idle(second);
  pass('Vista escritorio por columnas, búsqueda y completar/reabrir tareas, vista lista conservada');

  await second.eval("document.querySelector('[data-tab=done]').focus()");
  await second.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'ArrowLeft', code: 'ArrowLeft' });
  await second.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'ArrowLeft', code: 'ArrowLeft' });
  assert.equal(await second.eval("document.querySelector('[data-tab=pending]').getAttribute('aria-selected')"), 'true');
  pass('Sala compartida con dos cuentas Matías de distinto usuario y pestañas navegables con teclado');

  // Edit a completed item from a different member and verify cancellation,
  // history, responsive form, and shared deletion without touching other tasks.
  await setValue(second, '.item-form input[name=title]', 'Prueba de edicion');
  await button(second,'Agregar elemento');
  await second.wait("document.querySelector('.task-check span')?.textContent==='Prueba de edicion'");
  await idle(second);
  await click(second,'.task input');
  await second.wait("!document.querySelector('.task')");
  await idle(second);
  await button(second,'Hechos');
  await second.wait("document.querySelectorAll('.task').length===3");
  await second.send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
  await click(second,'.task:nth-child(3) .item-actions button:nth-child(2)');
  await second.wait("document.querySelector('.item-edit-form')");
  assert.equal(await second.eval("document.querySelector('[name=edit-title]').value"),'Prueba de edicion');
  await setValue(second,'[name=edit-title]','Prueba editada');
  await setValue(second,'[name=edit-quantity]','2');
  await setValue(second,'[name=edit-unit]','Un');
  assert.equal(await second.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
  await screenshot(second,'editar-tarea-320');
  await click(second,'.item-edit-form button[type=submit]');
  await second.wait("document.querySelector('.task:nth-child(3) .task-check span')?.textContent==='Prueba editada'");
  await idle(second);
  assert.equal(await second.eval("document.querySelector('.task:nth-child(3) input').checked"),true);
  assert.equal(await second.eval("document.querySelector('.task:nth-child(3) .item-quantity').textContent"),'2 Un');
  await click(second,'.task:nth-child(3) .item-actions button:first-child');
  await second.wait("document.querySelector('.item-history-inline .history')?.textContent.includes('Tarea editada') && document.querySelector('.item-history-inline .history')?.textContent.includes('@matias-b')");
  await button(first,'Actualizar'); await idle(first);
  if(await first.eval("!!document.querySelector('[data-tab=done]')")) await button(first,'Hechos');
  await first.wait("document.querySelectorAll('.task').length===3 && [...document.querySelectorAll('.task-check span')].some(e=>e.textContent==='Prueba editada')");
  await click(second,'.task:nth-child(3) .item-delete');
  await click(second,'.item-delete-confirm .secondary');
  assert.equal(await second.eval("document.querySelectorAll('.task').length"),3);
  await click(second,'.task:nth-child(3) .item-delete');
  assert.equal(await second.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
  await screenshot(second,'confirmar-eliminar-320');
  await click(second,'.item-delete-confirm .danger-button');
  await second.wait("document.querySelectorAll('.task').length===2");
  await idle(second);
  assert.equal(await second.eval("document.querySelector('.task-check span').textContent"),'Pan');
  await second.send('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});
  await button(first,'Actualizar'); await idle(first);
  if(await first.eval("!!document.querySelector('[data-tab=done]')")) await button(first,'Hechos');
  await first.wait("document.querySelectorAll('.task').length===2 && document.querySelector('.task-check span')?.textContent==='Pan'");
  pass('Edicion de tarea hecha en movil: titulo, cantidad, unidad, historial compartido, cancelar y confirmar borrado; otro miembro ve la lista actualizada');

  // Room owner can rename; another member cannot see management controls.
  await first.wait("document.querySelector('.room-rename-control .rename-toggle')");
  assert.equal(await second.eval("document.querySelector('.rename-toggle')"),null);
  await click(first,'.room-rename-control .rename-toggle');
  await setValue(first,'.rename-room input','Sala renombrada');
  await click(first,'.rename-room button:first-child');
  await first.wait("document.querySelector('.room-header h1')?.textContent === 'Sala renombrada'");
  await idle(first);
  assert.equal(await first.eval("document.querySelector('.invite code').textContent"),code);
  await button(second,'Actualizar');
  await second.wait("document.querySelector('.room-header h1')?.textContent === 'Sala renombrada'");
  await idle(second);
  await click(first,'.room-rename-control .rename-toggle');
  await setValue(first,'.rename-room input','Prueba compartida');
  await click(first,'.rename-room button:first-child');
  await first.wait("document.querySelector('.room-header h1')?.textContent === 'Prueba compartida'");
  await idle(first);
  await click(first,'aside .rename-toggle');
  await setValue(first,'.rename-board input','Compra editada');
  await click(first,'.rename-board button:first-child');
  await first.wait("document.querySelector('.main-panel h2')?.textContent === 'Compra editada'");
  await idle(first);
  await click(first,'aside .rename-toggle');
  await setValue(first,'.rename-board input','Compra semanal');
  await click(first,'.rename-board button:first-child');
  await first.wait("document.querySelector('.main-panel h2')?.textContent === 'Compra semanal'");
  await idle(first);
  await button(second,'Actualizar');
  await idle(second);
  assert.equal(await second.eval("document.querySelector('.rename-toggle')"),null);
  pass('Propietario edita nombres de sala y tablero, códigos/contenido preservados, invitado no puede editar');


  // Shareable fragments must retain the invitation through account registration/login.
  const link = await first.eval("document.querySelector('.invite-link-details input').value");
  assert.equal(new URL(link).hash, '#invite=' + code);
  assert.equal(new URL(link).search, '');
  assert.equal(await first.eval("!![...document.querySelectorAll('.invite-actions button')].find(b => b.textContent==='Copiar enlace')"),true);
  const invited = await newPage(link);
  await invited.wait("document.querySelector('.invitation-notice') && document.querySelector('#auth-display')");
  await invited.send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
  assert.equal(await invited.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
  await screenshot(invited,'invitacion-registro-movil');
  await setValue(invited,'#auth-display','Invitada');
  await setValue(invited,'#auth-username','invitada-link');
  await setValue(invited,'#auth-password','a test password 123');
  await click(invited,'#auth-submit');
  await invited.wait("document.querySelector('.room-header h1')?.textContent === 'Prueba compartida'");
  await idle(invited);
  assert.equal(await invited.eval('location.hash'),'');
  assert.equal(await invited.eval("document.querySelector('.invite code').textContent"),code);
  assert.equal(await invited.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
  await button(invited,'Volver a mis salas');
  await invited.wait("document.querySelectorAll('.my-rooms .nav-item').length===1");
  await button(invited,'Cerrar sesión');
  await invited.wait("document.querySelector('.auth-panel')");
  await invited.send('Page.navigate',{url:link});
  await invited.wait("document.querySelector('.invitation-notice') && document.querySelector('#auth-display')");
  await button(invited,'Ya tengo cuenta');
  await setValue(invited,'#auth-username','invitada-link');
  await setValue(invited,'#auth-password','a test password 123');
  await click(invited,'#auth-submit');
  await invited.wait("document.querySelector('.room-header h1')?.textContent === 'Prueba compartida'");
  await idle(invited);
  assert.equal(await invited.eval('location.hash'),'');
  await button(invited,'Volver a mis salas');
  await invited.wait("document.querySelectorAll('.my-rooms .nav-item').length===1");
  await invited.send('Page.navigate',{url:link});
  await invited.wait("document.querySelector('.room-header h1')?.textContent === 'Prueba compartida'");
  await idle(invited);
  assert.equal(await invited.eval('location.hash'),'');
  await button(invited,'Volver a mis salas');
  await invited.wait("document.querySelectorAll('.my-rooms .nav-item').length===1");
  // A bad invitation does not create any membership or get stuck in an auto-retry loop.
  await invited.send('Page.navigate',{url:url+'/#invite=XXXXXXXXXX'});
  await invited.wait("document.querySelector('[role=alert]')?.textContent.includes('inválido')");
  await invited.wait("document.querySelectorAll('.my-rooms .nav-item').length===1 && !document.querySelector('.invitation-notice .secondary')?.disabled");
  assert.equal(await invited.eval("document.querySelectorAll('.my-rooms .nav-item').length"),1);
  assert.equal(await invited.eval('location.hash'),'#invite=XXXXXXXXXX');
  await button(invited,'Cancelar invitación');
  await invited.wait("!document.querySelector('.invitation-notice')");
  assert.equal(await invited.eval('location.hash'),'');
  assert.equal(await invited.eval("document.querySelectorAll('.my-rooms .nav-item').length"),1);
  pass('Enlace de invitación: registro, inicio de sesión y sesión activa ingresan automáticamente, sin duplicar la sala; invitación inválida cancelable');


  assert.equal(await first.eval("document.querySelector('.calendar-nav, .events-nav')"), null);
  assert.equal(await first.eval("document.querySelector('.calendar-view')"), null);
  // Calendar boards now open directly on their own schedule, without list setup.
  await setValue(first, '.board-form input', 'Personal');
  await setValue(first, '.board-form select', 'calendarized');
  await click(first, '.board-form button');
  await first.wait("document.querySelector('.calendar-view h2')?.textContent === 'Personal'");
  await idle(first);
  assert.equal(await first.eval("document.querySelector('.calendar-add-list, .calendar-view > label select')"), null);
  assert.equal(await first.eval("!!document.querySelector('.calendar-form')"),true);
  await setValue(first, '.board-form input', 'Salud');
  await setValue(first, '.board-form select', 'calendarized');
  await click(first, '.board-form button');
  await first.wait("document.querySelector('.calendar-view h2')?.textContent === 'Salud'");
  await idle(first);
  assert.equal(await first.eval("document.querySelector('.calendar-add-list, .calendar-view > label select')"), null);
  assert.equal(await first.eval("!!document.querySelector('.calendar-form')"),true);
  await first.wait("document.querySelector('.calendar-form')");
  await idle(first);
  await setValue(first,'.calendar-form input:not([type])','Kine');
  await setValue(first,'.calendar-form select','weekly');
  await first.wait("document.querySelectorAll('.calendar-weekdays input').length === 7");
  await click(first,'.calendar-weekdays label:nth-child(1) input');
  await click(first,'.calendar-weekdays label:nth-child(3) input');
  // Date inputs are inside two labels; use selector with index rather than ambiguous last-child.
  await first.eval("(() => {const e=document.querySelectorAll('.calendar-form input[type=date]')[0]; Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,'2027-01-01');e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()");
  await first.eval("(() => {const e=document.querySelectorAll('.calendar-form input[type=date]')[1]; Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,'2027-01-31');e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()");
  await button(first,'Guardar evento');
  await first.wait("document.querySelectorAll('.calendar-occurrence').length === 8");
  await idle(first);
  await click(first,'.calendar-occurrence:nth-child(1) .calendar-actions button:nth-child(1)');
  await first.wait("document.querySelectorAll('.calendar-occurrence').length === 7");
  await idle(first);
  await click(first,'.calendar-occurrence:nth-child(1) .calendar-actions button:nth-child(2)');
  await first.wait("document.querySelectorAll('.calendar-occurrence').length === 6");
  await idle(first);
  await button(first,'Hechos');
  await first.wait("document.querySelectorAll('.calendar-occurrence').length === 2");
  assert.deepEqual(await first.eval("[...document.querySelectorAll('.calendar-summary strong')].map(e=>e.textContent)"),['8','1','1','6']);
  await click(first,'.view-switch button:first-child');
  await first.wait("document.querySelectorAll('.workflow-lane').length===3");
  assert.deepEqual(await first.eval("[...document.querySelectorAll('.lane-count')].map(e=>e.textContent)"),['6','1','1']);
  await screenshot(first,'calendario-columnas-escritorio');
  await setValue(first,'.search-field input','NO EXISTE');
  assert.equal(await first.eval("document.querySelectorAll('.workflow-lane .calendar-occurrence').length"),0);
  await setValue(first,'.search-field input','kine');
  assert.equal(await first.eval("document.querySelectorAll('.workflow-lane .calendar-occurrence').length"),8);
  await setValue(first,'.search-field input','');
  await click(first,'.view-switch button:nth-child(2)');
  await first.wait("document.querySelector('#calendar-results')");
  pass('Calendario escritorio con tres columnas por estado, contadores reales y búsqueda');

  assert.match(await first.eval("document.querySelector('.calendar-occurrence').innerText"), /Matías \(@matias-a\)/);
  await first.eval("(() => {for(const d of document.querySelectorAll('.room-tools, .board-tools')) if(d.open)d.querySelector('summary').click()})()");
  await first.send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
  assert.equal(await first.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
  await screenshot(first,'calendar-movil-320');
  await first.send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  assert.equal(await first.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
  await screenshot(first,'calendar-movil-390');
  await first.send('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});
  pass('Dentro de un tablero calendarizado: Kine lunes/miércoles, ocho planificados, uno aceptado, uno rechazado, seis pendientes, responsive 320 y 390 px');
  // Add another event directly to the same board: both activities share its monthly summary.
  await first.eval("(() => {const details=document.querySelector('.calendar-add-event'); if(!details.open) details.querySelector('summary').click();})()");
  await setValue(first,'.calendar-form input:not([type])','Natación');
  await setValue(first,'.calendar-form select','once');
  await setValue(first,'.calendar-form input[type=date]','2027-01-04');
  await button(first,'Guardar evento');
  await first.wait("document.querySelectorAll('.calendar-occurrence').length === 7");
  await idle(first);
  assert.equal(await first.eval("[...document.querySelectorAll('.calendar-occurrence')].some(e=>e.textContent.includes('Natación'))"),true);
  assert.equal(await first.eval("[...document.querySelectorAll('.calendar-occurrence')].some(e=>e.textContent.includes('Kine'))"),true);
  assert.deepEqual(await first.eval("[...document.querySelectorAll('.calendar-summary strong')].map(e=>e.textContent)"),['9','1','1','7']);
  await button(second,'Actualizar'); await idle(second);
  await button(second,'Personal');
  await second.wait("document.querySelector('.calendar-view h2')?.textContent === 'Personal'"); await idle(second);
  assert.equal(await second.eval("document.querySelector('.calendar-add-list, .calendar-view > label select')"),null);
  assert.deepEqual(await second.eval("[...document.querySelectorAll('.calendar-summary strong')].map(e=>e.textContent)"),['0','0','0','0']);
  await button(second,'Compra semanal');
  await second.wait("document.querySelector('.item-form')"); await idle(second);
  assert.equal(await second.eval("document.querySelector('.calendar-view')"),null);
  await button(second,'Hechos'); await second.wait("document.querySelectorAll('.task').length === 2");
  pass('Varios eventos directamente por tablero, contadores conjuntos y aislamiento entre diferentes tableros; tableros simples intactos');


  const migrated = await newPage();
  await register(migrated, 'invitado', 'Invitado');
  await setValue(migrated, '.entry-grid section:nth-child(2) input', 'LEGACYCODE');
  await button(migrated, 'Entrar a la sala');
  await idle(migrated);
  await button(migrated, 'Compras');
  await migrated.wait("document.querySelector('nav[aria-label=Listas] button')");
  await idle(migrated);
  await button(migrated, 'Pendientes');
  await migrated.wait("document.querySelector('.item-form')");
  await idle(migrated);
  assert.equal(await migrated.eval("document.querySelectorAll('.task').length"), 0);
  await migrated.eval("(() => {const board=[...document.querySelectorAll('nav[aria-label=Tableros] button')].find(b=>b.querySelector('small')?.textContent==='Calendarizado'); if(!board) throw Error('Falta tablero calendarizado anterior'); board.click();})()");
  await migrated.wait("document.querySelector('.legacy-events-nav')");
  await click(migrated,'.legacy-events-nav');
  await migrated.wait("document.querySelector('.date-row input')");
  await idle(migrated);
  assert.equal(await migrated.eval("document.querySelector('.event-form')"),null);
  await setValue(migrated, '.date-row input', '2026-12-24');
  await migrated.wait("document.querySelectorAll('.task').length === 3");
  await idle(migrated);
  assert.equal(await migrated.eval("document.querySelector('.task input').checked"), true);
  assert.match(await migrated.eval("document.querySelector('.task').innerText"), /Origen: Compras \/ Pendientes/);
  assert.match(await migrated.eval("document.querySelector('.task').innerText"), /Persona desconocida/);
  await click(migrated, '.task:nth-child(2) .text-button');
  await migrated.wait("document.querySelectorAll('.history li').length === 3");
  await screenshot(migrated, 'eventos-migrados');
  pass('Base v1 migrada visible solo dentro del tablero calendarizado de eventos anteriores, marcas, origen e historial conservados');

  await button(second, 'Hechos');
  for (const width of [390, 320]) {
    await second.send('Emulation.setDeviceMetricsOverride', { width, height: 844, deviceScaleFactor: 1, mobile: true });
    assert.equal(await second.eval('document.documentElement.scrollWidth <= window.innerWidth'), true);
    assert.equal(await second.eval("getComputedStyle(document.querySelector('.board-directory')).display === 'none'"),true);
    assert.equal(await second.eval("!document.querySelector('.room-tools').open"),true);
    assert.equal(await second.eval("document.querySelector('.item-form').getBoundingClientRect().bottom < innerHeight"),true);
    assert.equal(await second.eval("document.querySelector('.task').getBoundingClientRect().top < innerHeight"),true);
    if (width === 390) await screenshot(second, 'lista-movil');
    await first.send('Emulation.setDeviceMetricsOverride', { width, height: 844, deviceScaleFactor: 1, mobile: true });
    assert.equal(await first.eval('document.documentElement.scrollWidth <= window.innerWidth'), true);
    assert.equal(await first.eval("document.querySelector('.calendar-add-event summary').getBoundingClientRect().bottom < innerHeight"),true);
    assert.equal(await first.eval("document.querySelector('.calendar-occurrence').getBoundingClientRect().top < innerHeight"),true);
    if (width === 390) await screenshot(first, 'tablero-calendarizado-movil');
  }
  pass('Listas simples y calendarizadas sin desborde horizontal en 390 y 320 px');
  await click(second,'.mobile-back'); await idle(second);
  await second.wait("document.querySelectorAll('nav[aria-label=Tableros] button').length === 4");
  assert.equal(await second.eval("getComputedStyle(document.querySelector('nav[aria-label=Tableros]')).display === 'grid'"),true);
  assert.equal(await second.eval("getComputedStyle(document.querySelector('.board-directory')).display !== 'none'"), true);
  assert.equal(await second.eval("!document.querySelector('.create-board').open"), true);
  await screenshot(second,'tableros-movil');
  await button(second,'Trabajo'); await idle(second);
  assert.equal(await second.eval("getComputedStyle(document.querySelector('.list-directory')).display !== 'none'"),true);
  await button(second,'Ideas'); await idle(second);
  assert.equal(await second.eval("getComputedStyle(document.querySelector('.list-directory')).display === 'none'"),true);
  await screenshot(second,'lista-multiple-movil');
  await click(second,'.mobile-back:nth-of-type(2)'); await idle(second);
  assert.equal(await second.eval("getComputedStyle(document.querySelector('.list-directory')).display !== 'none'"),true);
  await click(second,'.mobile-back'); await idle(second);
  await button(second,'Compra semanal'); await idle(second);
  await button(second,'Hechos'); await second.wait("document.querySelectorAll('.task').length === 2");
  pass('Recorrido móvil por niveles: tableros, listas, tareas; creación e invitaciones plegadas y contenido en primera pantalla');


  await stop(backend);
  await button(second, 'Actualizar');
  await second.wait("document.querySelector('[role=alert]')?.textContent.includes('backend')");
  assert.equal(await second.eval("document.querySelectorAll('.task').length"), 0);
  backend = launch(process.env.PYTHON || 'python', backendArgs, backendOptions);
  await healthy('http://127.0.0.1:' + backendPort + '/api/v1/health', backend);
  await button(second, 'Actualizar');
  await second.wait("document.querySelectorAll('.task').length === 2");
  await idle(second);
  await button(first, 'Actualizar');
  await first.wait("document.querySelectorAll('.calendar-occurrence').length === 7");
  await idle(first);
  assert.deepEqual(await first.eval("[...document.querySelectorAll('.calendar-summary strong')].map(e=>e.textContent)"),['9','1','1','7']);
  pass('Error de conexión, reinicio y persistencia de elementos y eventos calendarizados');

  await button(first, 'Volver a mis salas');
  await first.wait("document.querySelector('.entry-grid')");
  await setValue(first, '.entry-grid .inline-form input', 'Otra sala nueva');
  await click(first, '.entry-grid .inline-form button');
  await idle(first);
  assert.equal(await first.eval("document.querySelectorAll('nav[aria-label=Tableros] button').length"), 0);
  assert.equal(await first.eval("document.querySelector('.calendar-nav, .events-nav, .calendar-view')"),null);
  await setValue(first, '.board-form input', 'Salud');
  await setValue(first, '.board-form select', 'calendarized');
  await click(first, '.board-form button');
  await first.wait("document.querySelector('.calendar-view')");
  await idle(first);
  assert.equal(await first.eval("document.querySelector('.calendar-add-list, .calendar-view > label select, .legacy-events-nav')"),null);
  pass('Otra sala no ve tableros ni eventos ajenos');
  // Independent beta database: seed the real owner first in local permissive mode,
  // then bind that existing username by restarting with the beta owner configuration.
  await stop(backend);
  const betaDb = path.join(temp, 'beta.sqlite3');
  const betaSeed = {env:{...localTestEnv, LISTAS_DB: betaDb}};
  backend = launch(process.env.PYTHON || 'python', backendArgs, betaSeed);
  await healthy('http://127.0.0.1:' + backendPort + '/api/v1/health', backend);
  const owner = await newPage();
  await register(owner,'matias','Matías');
  await stop(backend);
  const betaOptions = {env:{...betaSeed.env, LISTAS_ADMIN_USERNAME:'matias'}};
  backend = launch(process.env.PYTHON || 'python', backendArgs, betaOptions);
  await healthy('http://127.0.0.1:' + backendPort + '/api/v1/health', backend);
  await owner.send('Page.reload',{ignoreCache:true});
  await owner.wait("document.querySelector('.admin-toggle') && document.querySelector('.creation-panel .inline-form input')");
  await setValue(owner,'.creation-panel .inline-form input','Sala de beta');
  await click(owner,'.creation-panel .inline-form button');
  await idle(owner);
  const betaCode = await owner.eval("document.querySelector('.invite code').textContent");
  const betaLink = await owner.eval("document.querySelector('.invite-link-details input').value");
  await button(owner,'Volver a mis salas');
  await owner.wait("document.querySelector('.admin-toggle')");
  const applicant = await newPage();
  await register(applicant,'solicitante','Solicitante');
  await applicant.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'not_requested'");
  assert.equal(await applicant.eval("document.querySelector('.admin-toggle, .creation-panel input, .creation-panel [type=password]')"),null);
  assert.equal(await applicant.eval("document.body.innerText.includes('Clave privada de creación')"),false);
  await click(applicant,'.request-permission');
  await applicant.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'pending'");
  assert.equal(await applicant.eval("document.querySelector('.request-permission, .creation-panel input')"),null);
  for (const width of [320,390]) {
    await applicant.send('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:true});
    assert.equal(await applicant.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
    await screenshot(applicant,'beta-pendiente-'+width);
  }
  // Joining by code and by link must remain functional while permission is pending.
  await setValue(applicant,'.entry-grid section:nth-child(2) input',betaCode);
  await button(applicant,'Entrar a la sala'); await idle(applicant);
  await button(applicant,'Volver a mis salas');
  await applicant.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'pending'");
  await applicant.send('Page.navigate',{url:betaLink}); await idle(applicant);
  assert.equal(await applicant.eval("document.querySelector('.room-header h1').textContent"),'Sala de beta');
  await button(applicant,'Volver a mis salas');
  await applicant.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'pending'");
  assert.equal(await applicant.eval("document.querySelectorAll('.my-rooms .nav-item').length"),1);
  await click(owner,'.admin-toggle');
  await owner.wait("document.querySelector('.admin-request[data-username=solicitante][data-status=pending]')");
  await owner.send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
  assert.equal(await owner.eval('document.documentElement.scrollWidth <= window.innerWidth'),true);
  await screenshot(owner,'beta-admin-pendiente-320');
  await owner.send('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});
  await screenshot(owner,'beta-admin-pendiente-desktop');
  await click(owner,'.admin-request[data-username=solicitante] .permission-actions button:first-child');
  await owner.wait("document.querySelector('.admin-request[data-username=solicitante][data-status=approved]')");
  await click(applicant,'.refresh-permission');
  await applicant.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'approved' && document.querySelector('.creation-panel input')");
  for (const name of ['Primera propia','Segunda propia']) {
    await setValue(applicant,'.creation-panel .inline-form input',name);
    await click(applicant,'.creation-panel .inline-form button'); await idle(applicant);
    await button(applicant,'Volver a mis salas');
    await applicant.wait("document.querySelector('.creation-panel input')");
  }
  await applicant.wait("document.querySelectorAll('.my-rooms .nav-item').length === 3");
  await click(owner,'.admin-request[data-username=solicitante] .permission-actions button');
  await owner.wait("document.querySelector('.admin-request[data-username=solicitante][data-status=revoked]')");
  await click(applicant,'.refresh-permission');
  await applicant.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'revoked'");
  assert.equal(await applicant.eval("document.querySelector('.creation-panel input')"),null);
  assert.equal(await applicant.eval("document.querySelectorAll('.my-rooms .nav-item').length"),3);
  await button(applicant,'Primera propia'); await idle(applicant);
  await button(applicant,'Volver a mis salas');
  await applicant.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'revoked'");
  const rejected = await newPage();
  await register(rejected,'rechazado','Rechazado');
  await click(rejected,'.request-permission');
  await rejected.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'pending'");
  await button(owner,'Actualizar solicitudes');
  await owner.wait("document.querySelector('.admin-request[data-username=rechazado][data-status=pending]')");
  await click(owner,'.admin-request[data-username=rechazado] .permission-actions button:nth-child(2)');
  await owner.wait("document.querySelector('.admin-request[data-username=rechazado][data-status=rejected]')");
  await click(rejected,'.refresh-permission');
  await rejected.wait("document.querySelector('.creation-panel')?.dataset.permissionStatus === 'rejected'");
  assert.equal(await rejected.eval("document.querySelector('.creation-panel input, .admin-toggle')"),null);
  await setValue(owner,'.admin-dashboard select','revoked');
  assert.equal(await owner.eval("document.querySelectorAll('.admin-request').length"),1);
  pass('Beta: autorización general por cuenta, administrador exclusivo, invitaciones y códigos pendientes, dos salas aprobadas, revocación conserva salas, rechazo y filtros; sin clave visible y responsive');

  assert.deepEqual(runtimeErrors, []);
  pass('Sin excepciones JavaScript del navegador');
  await writeFile(path.join(results, 'report.json'), JSON.stringify({ date: new Date().toISOString(), browser: version.Browser, tests: report, runtimeErrors, screenshotErrors }, null, 2));
  console.log('Capturas con error: ' + screenshotErrors.length);
  console.log('Resultado funcional: ' + report.length + ' comprobaciones aprobadas. Evidencias: ' + results);
} catch (error) {
  await writeFile(path.join(results, 'failure.txt'), String(error.stack));
  throw error;
} finally {
  for (const client of clients) client.close();
  for (const process of processes.reverse()) {
    await stop(process).catch(() => {});
  }
  await writeFile(path.join(results, 'processes.log'), processes.map(p => p.output).join('\n---\n'));
  // Only the unique directory created by this invocation is disposable.
  if (path.dirname(temp) === testRoot && path.basename(temp).startsWith('browser-')) {
    await rm(temp, { recursive: true, force: true, maxRetries: 8, retryDelay: 200 }).catch(error => console.warn('Limpieza pendiente:', temp, error.message));
  }
}
