#!/usr/bin/env node
/**
 * Idempotently patch android/app/src/main/AndroidManifest.xml for Xiaoyu APK:
 *   1. Ensure android.permission.INTERNET exists
 *   2. Ensure android.permission.POST_NOTIFICATIONS exists (Android 13+)
 *   3. Ensure <application ...> contains android:usesCleartextTraffic="true"
 *
 * Pure Node.js ESM, zero external dependencies. Running twice yields
 * byte-identical output.
 *
 * Usage:
 *   node scripts/prepare-android.mjs [--android-dir <dir>]
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const SCAFFOLD_ROOT = path.resolve(__dirname, '..');

const REQUIRED_PERMISSIONS = [
  'android.permission.INTERNET',
  'android.permission.POST_NOTIFICATIONS',
];

function parseArgs(argv) {
  const opts = { androidDir: path.join(SCAFFOLD_ROOT, 'android') };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--android-dir' && i + 1 < argv.length) {
      opts.androidDir = path.resolve(argv[++i]);
    }
  }
  return opts;
}

export function patchAndroidManifest(xmlContent) {
  let xml = String(xmlContent);
  let changed = false;

  // 1. Ensure <uses-permission> tags exist inside <manifest>.
  const missingPermissions = REQUIRED_PERMISSIONS.filter((perm) => {
    const escaped = perm.replace(/\./g, '\\.');
    const re = new RegExp(`<uses-permission\\b[^>]*android:name\\s*=\\s*["']${escaped}["'][^>]*\\/?>`);
    return !re.test(xml);
  });

  if (missingPermissions.length > 0) {
    const insertion = missingPermissions
      .map((perm) => `    <uses-permission android:name="${perm}" />`)
      .join('\n') + '\n';
    if (/<application\b/.test(xml)) {
      xml = xml.replace(/([ \t]*<application\b)/, `${insertion}$1`);
    } else if (/<\/manifest>/.test(xml)) {
      xml = xml.replace(/<\/manifest>/, `${insertion}</manifest>`);
    } else {
      throw new Error('Invalid AndroidManifest.xml: missing <application> and </manifest>');
    }
    changed = true;
  }

  // 2. Ensure <application ...> has android:usesCleartextTraffic="true".
  const appTagMatch = xml.match(/<application\b[^>]*>/);
  if (!appTagMatch) {
    throw new Error('Invalid AndroidManifest.xml: missing <application> tag');
  }
  const appTag = appTagMatch[0];
  if (/android:usesCleartextTraffic\s*=/.test(appTag)) {
    const updatedTag = appTag.replace(
      /android:usesCleartextTraffic\s*=\s*["'][^"']*["']/,
      'android:usesCleartextTraffic="true"'
    );
    if (updatedTag !== appTag) {
      xml = xml.replace(appTag, updatedTag);
      changed = true;
    }
  } else {
    const updatedTag = appTag.replace(
      /<application\b/,
      '<application\n        android:usesCleartextTraffic="true"'
    );
    xml = xml.replace(appTag, updatedTag);
    changed = true;
  }

  return { xml, changed };
}

export function prepareAndroidDir(androidDir = path.join(SCAFFOLD_ROOT, 'android')) {
  const manifestPath = path.join(androidDir, 'app', 'src', 'main', 'AndroidManifest.xml');
  if (!fs.existsSync(manifestPath)) {
    throw new Error(`AndroidManifest.xml not found at: ${manifestPath}`);
  }
  const before = fs.readFileSync(manifestPath, 'utf-8');
  const { xml, changed } = patchAndroidManifest(before);
  if (changed) {
    fs.writeFileSync(manifestPath, xml, 'utf-8');
  }
  return { manifestPath, changed, bytes: Buffer.byteLength(xml, 'utf-8') };
}

if (process.argv[1] && path.resolve(process.argv[1]) === __filename) {
  const opts = parseArgs(process.argv.slice(2));
  const res = prepareAndroidDir(opts.androidDir);
  console.log(
    `[prepare-android] ${res.changed ? 'patched' : 'unchanged'} ${res.manifestPath} (${res.bytes} bytes)`
  );
}
