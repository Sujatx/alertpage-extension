// Builds dist/alertpage-extension.zip (+ .sha256) from extension/. Run: node tools/build-release.mjs
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync, rmSync, mkdirSync, readdirSync, copyFileSync, existsSync } from 'node:fs';
import { join, resolve } from 'node:path';

const root = resolve(import.meta.dirname, '..');
const ext = join(root, 'extension');
const dist = join(root, 'dist');
const zip = join(dist, 'alertpage-extension.zip');

mkdirSync(dist, { recursive: true });
rmSync(zip, { force: true });

// Argus shadow scoring (ADR-0021): the model file is built by `uv run python -m leadml.export` and is never in git
// (its vocabulary comes from lead text), so it is copied in here. Without it the extension logs status "error" per lead.
const exported = join(root, 'ml', 'export', 'model.json');
const shipped = join(ext, 'model', 'argus-model.json');
if (existsSync(exported)) { mkdirSync(join(ext, 'model'), { recursive: true }); copyFileSync(exported, shipped); }
const modelSha = existsSync(shipped) ? createHash('sha256').update(readFileSync(shipped)).digest('hex') : null;
if (!modelSha) console.warn('WARNING: no Argus model (run the export in ml/ first); this build will only log errors.');

// extension/mock is only empty vendor folders (test leftovers), so skip it; README.md is repo documentation.
const items = readdirSync(ext).filter((n) => n !== 'mock' && n !== 'README.md');

if (process.platform === 'win32') {
  const list = items.map((n) => `'${join(ext, n)}'`).join(',');
  execFileSync('powershell', ['-NoProfile', '-Command',
    `Compress-Archive -Path ${list} -DestinationPath '${zip}' -Force`], { stdio: 'inherit' });
} else {
  execFileSync('zip', ['-r', zip, ...items], { cwd: ext, stdio: 'inherit' });
}

const hash = createHash('sha256').update(readFileSync(zip)).digest('hex');
writeFileSync(zip + '.sha256', `${hash}  alertpage-extension.zip\n`);
const version = JSON.parse(readFileSync(join(ext, 'manifest.json'), 'utf8')).version;
console.log(`zip:     ${zip}\nversion: ${version}\nsha256:  ${hash}\nmodel:   ${modelSha ?? 'none'}`);
