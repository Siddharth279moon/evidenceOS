import { spawn } from 'node:child_process';
import { join } from 'node:path';

const root = process.cwd();
const node = process.execPath;
const python = process.platform === 'win32'
  ? join(root, '..', '.venv', 'Scripts', 'python.exe')
  : join(root, '..', '.venv', 'bin', 'python');
const children = [];
const pause = (milliseconds) => new Promise(resolve => setTimeout(resolve, milliseconds));

async function ready(url, timeout = 60_000) {
  const until = Date.now() + timeout;
  while (Date.now() < until) {
    try { if ((await fetch(url, { signal: AbortSignal.timeout(2000) })).ok) return; }
    catch { /* Startup is still in progress. */ }
    await pause(500);
  }
  throw new Error(`Local service did not become ready: ${url}`);
}

function start(command, args, env = {}) {
  const child = spawn(command, args, { cwd: root, env: { ...process.env, ...env }, stdio: 'ignore', windowsHide: true });
  children.push(child);
  return child;
}

async function run() {
  await ready('http://127.0.0.1:8000/health/live', 5000);
  if (process.env.EVIDENCEOS_DEMO_API_EXTERNAL !== 'true') {
    start(python, ['-m', 'uvicorn', 'p13_fixture_api:app', '--app-dir', '../tests', '--host', '127.0.0.1', '--port', '8001']);
  }
  await ready('http://127.0.0.1:8001/health/live');
  start(node, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5173', '--strictPort'], { EVIDENCEOS_FRONTEND_API_TARGET: 'http://127.0.0.1:8001', VITE_DEMO_MODE: 'true' });
  start(node, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5174', '--strictPort'], { EVIDENCEOS_FRONTEND_API_TARGET: 'http://127.0.0.1:8000' });
  await Promise.all([ready('http://127.0.0.1:5173'), ready('http://127.0.0.1:5174')]);
  const result = await new Promise(resolve => {
    const child = spawn(node, ['node_modules/@playwright/test/cli.js', 'test', ...process.argv.slice(2)], { cwd: root, stdio: 'inherit', windowsHide: true });
    child.on('exit', code => resolve(code ?? 1));
    child.on('error', () => resolve(1));
  });
  return result;
}

let result = 1;
try { result = await run(); }
catch (error) { process.stderr.write(`${error instanceof Error ? error.message : 'Browser test setup failed'}\n`); }
finally { for (const child of children.reverse()) if (!child.killed) child.kill(); }
process.exitCode = result;
