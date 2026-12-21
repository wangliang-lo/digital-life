#!/usr/bin/env node
/**
 * Idempotently copy the latest mobile web UI HTML into www/index.html
 * and generate a matching www/manifest.json.
 * Zero external dependencies (pure Node.js ESM).
 *
 * Usage:
 *   node scripts/sync-web.mjs [--src <path-to-html>] [--out-dir <www-dir>]
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const SCAFFOLD_ROOT = path.resolve(__dirname, '..');

function parseArgs(argv) {
  const opts = { src: null, outDir: path.join(SCAFFOLD_ROOT, 'www') };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--src' && i + 1 < argv.length) {
      opts.src = path.resolve(argv[++i]);
    } else if (arg === '--out-dir' && i + 1 < argv.length) {
      opts.outDir = path.resolve(argv[++i]);
    }
  }
  return opts;
}

function findDefaultSource() {
  const candidates = [
    path.resolve(SCAFFOLD_ROOT, '..', 'mobile_app_ui.html'),
    path.resolve(SCAFFOLD_ROOT, '..', 'www', 'index.html'),
    path.resolve(SCAFFOLD_ROOT, 'www', 'index.html'),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      return candidate;
    }
  }
  return null;
}

export function syncWebAssets({ src = null, outDir = path.join(SCAFFOLD_ROOT, 'www') } = {}) {
  const resolvedSrc = src ? path.resolve(src) : findDefaultSource();
  if (!resolvedSrc || !fs.existsSync(resolvedSrc)) {
    throw new Error(`Source HTML not found: ${resolvedSrc ?? '(auto-discovery failed)'}`);
  }

  fs.mkdirSync(outDir, { recursive: true });
  const targetHtml = path.join(outDir, 'index.html');
  const htmlBytes = fs.readFileSync(resolvedSrc);
  const sameTarget = path.resolve(resolvedSrc) === path.resolve(targetHtml);
  if (!sameTarget) {
    fs.writeFileSync(targetHtml, htmlBytes);
  }

  const manifest = {
    name: '小鱼',
    short_name: '小鱼',
    start_url: './index.html',
    display: 'standalone',
    background_color: '#111318',
    theme_color: '#111318',
    icons: [
      {
        src: './icon.svg',
        sizes: 'any',
        type: 'image/svg+xml',
        purpose: 'any maskable',
      },
    ],
  };
  const manifestPath = path.join(outDir, 'manifest.json');
  fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n', 'utf-8');

  return {
    source: resolvedSrc,
    targetHtml,
    manifestPath,
    bytesCopied: htmlBytes.length,
    sameTarget,
  };
}

if (process.argv[1] && path.resolve(process.argv[1]) === __filename) {
  const opts = parseArgs(process.argv.slice(2));
  const result = syncWebAssets(opts);
  console.log(
    `[sync-web] ${result.sameTarget ? 'kept' : 'copied'} ${result.bytesCopied} bytes -> ${result.targetHtml}`
  );
  console.log(`[sync-web] manifest updated -> ${result.manifestPath}`);
}
