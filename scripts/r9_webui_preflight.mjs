// R9 environment probe, not a test receipt or an authorization grant.
// Run in the same managed execution context as ci_gate.sh, before review.
// The paths must match ci_gate.sh and webui/vite.config.ts exactly.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

// The deployed, hash-pinned copy can probe another candidate via managed cwd.
// No caller-controlled script path or shell expression is evaluated here.
const args = process.argv.slice(2);
if (args.length && (args.length !== 1 || args[0] !== '--cwd')) {
  console.error('[R9_WEBUI_ENV_UNAVAILABLE] invalid preflight arguments');
  process.exit(78);
}
const root = fs.realpathSync(args.length ? process.cwd() : path.join(path.dirname(fileURLToPath(import.meta.url)), '..'));

function ensureDirectory(dir) {
  try {
    fs.lstatSync(dir);
  } catch (err) {
    if (err.code !== 'ENOENT') throw err;
    try { fs.mkdirSync(dir, { mode: 0o700 }); } catch (mkdirError) {
      if (mkdirError.code !== 'EEXIST') throw mkdirError;
    }
  }
  // Never probe a symlink into another worktree or the live dependency cache.
  if (!fs.lstatSync(dir).isDirectory()) {
    throw Object.assign(new Error('not a real directory'), { code: 'UNSAFE_PATH', path: dir });
  }
}

function probeDirectory(dir) {
  const probe = fs.mkdtempSync(path.join(dir, '.r9-probe-'));
  const original = path.join(probe, 'marker');
  const renamed = path.join(probe, 'renamed');
  let failure;
  try {
    fs.writeFileSync(original, 'r9-preflight\n', { flag: 'wx', mode: 0o600 });
    fs.renameSync(original, renamed);
    if (fs.readFileSync(renamed, 'utf8') !== 'r9-preflight\n') {
      throw Object.assign(new Error('probe readback mismatch'), { code: 'EIO', path: dir });
    }
  } catch (err) {
    failure = err;
  } finally {
    // Remove only files created by this invocation; never clear a shared cache.
    // Keep the original error if cleanup also fails.
    for (const file of [original, renamed]) {
      try { fs.unlinkSync(file); } catch (err) { if (err.code !== 'ENOENT') failure ??= err; }
    }
    try { fs.rmdirSync(probe); } catch (err) { failure ??= err; }
  }
  if (failure) throw failure;
}

function probeExistingResult(file) {
  let stat;
  try { stat = fs.lstatSync(file); } catch (err) {
    if (err.code === 'ENOENT') return;
    throw err;
  }
  if (!stat.isFile()) {
    throw Object.assign(new Error('not a regular result file'), { code: 'UNSAFE_PATH', path: file });
  }
  // Test opening the existing results file for writing without truncating it.
  const fd = fs.openSync(file, fs.constants.O_RDWR | fs.constants.O_NOFOLLOW);
  fs.closeSync(fd);
}

try {
  const data = path.join(root, 'data');
  const home = path.join(data, '.ci-test-home');
  const tmp = path.join(home, 'tmp');
  const cache = path.join(home, 'vite-cache');
  const vitest = path.join(cache, 'vitest');
  for (const dir of [data, home, tmp, cache, vitest]) ensureDirectory(dir);
  for (const dir of [tmp, cache, vitest]) probeDirectory(dir);
  probeExistingResult(path.join(vitest, 'results.json'));
  console.log('[R9_WEBUI_PREFLIGHT_OK] temp and Vitest cache filesystem probe passed (not R9)');
} catch (err) {
  const location = err.path ? path.relative(root, err.path) : 'unknown';
  console.error(`[R9_WEBUI_ENV_UNAVAILABLE] ${err.code || 'UNKNOWN'} ${location}; run the gate in its authorized writable execution context`);
  process.exitCode = 78;
}
