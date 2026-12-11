// Translation check: `npm run i18n:check`.
//   1. every t('...') / tn(n, '...', '...') key in src/ has an Arabic entry in src/lib/i18n/ar.ts;
//   2. English-looking text that isn't passed through t() (likely forgotten), as a hint list.
// Exits 1 when keys are missing, so it can run in CI.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

const root = new URL('../src/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const files = [];
(function walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p);
    else if (/\.(tsx?|mts)$/.test(name) && !p.includes(join('lib', 'i18n'))) files.push(p);
  }
})(root);

const arSource = readFileSync(join(root, 'lib', 'i18n', 'ar.ts'), 'utf8');
const unescape = (s) => s.replace(/\\(['"\\])/g, '$1');
const arKeys = new Set();
for (const m of arSource.matchAll(/^\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")\s*:/gm)) arKeys.add(unescape(m[1] ?? m[2]));

const STRING = String.raw`'((?:[^'\\\n]|\\.)*)'`;
const keyCalls = [
  new RegExp(String.raw`\b(?:t|translate|tNodes)\(\s*` + STRING, 'g'),
  new RegExp(String.raw`\btn\(\s*[^,]+,\s*` + STRING + String.raw`\s*,\s*` + STRING, 'g'),
  // Strings handed to helpers that translate them (toast titles, required() labels, NAV labels…).
  new RegExp(String.raw`/\*\s*i18n\s*\*/\s*` + STRING, 'g'),
  // Toast titles and descriptions are translated by the Toast component when shown.
  new RegExp(String.raw`\btoast\.(?:success|error|info)\(\s*` + STRING, 'g'),
  new RegExp(String.raw`\btoast\.(?:success|error|info)\([^;]*?,\s*` + STRING + String.raw`\s*\)`, 'g'),
];

const missing = new Map();
const allKeys = new Set();
const suspects = [];
for (const file of files) {
  const src = readFileSync(file, 'utf8');
  const rel = relative(root, file);
  for (const re of keyCalls) {
    for (const m of src.matchAll(re)) {
      for (const key of m.slice(1).filter((k) => k !== undefined).map(unescape)) {
        allKeys.add(key);
        if (!arKeys.has(key)) missing.set(key, rel);
      }
    }
  }
  // Hints: string literals with a space and a lowercase word, not already a t() key, outside imports and classNames.
  src.split('\n').forEach((line, i) => {
    if (/^\s*(import|\/\/|\*)|className=|cn\(|console\.|i18n-ignore|toast\.\w+\(\s*'/.test(line)) return;
    for (const m of line.matchAll(/(?<![\w(]t\(\s*|tn\([^,]+,\s*|\/\*\s*i18n\s*\*\/\s*)'([A-Z][^'\\]*\s[a-z][^'\\]*)'/g)) {
      if (!/\b(?:t|tn|translate)\(\s*$/.test(line.slice(0, m.index))) suspects.push({ where: `${rel}:${i + 1}`, text: m[1] });
    }
  });
}

const unwrapped = suspects.filter((s) => !allKeys.has(s.text));
if (unwrapped.length) {
  console.log(`Possibly untranslated (${unwrapped.length}):`);
  for (const s of unwrapped) console.log(`  ${s.where}  ${s.text}`);
}
if (missing.size) {
  console.log(`\nMissing Arabic translations (${missing.size}):`);
  for (const [k, f] of missing) console.log(`  ${JSON.stringify(k)}  (${f})`);
  process.exit(1);
}
console.log(`\nAll ${arKeys.size} Arabic entries cover every t() key.`);
