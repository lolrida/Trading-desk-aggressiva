// Dai sorgenti di web/src nascono app/app.js, app/app.css e app/licenze.txt. Si lancia con: cd web && npm ci --ignore-scripts && npm run build
//   node build.mjs [cartella]    scrive altrove invece che in app/
import { build } from 'esbuild';
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url)), src = join(here, 'src'), out = resolve(process.argv[2] ?? join(here, '../app'));
const read = f => readFileSync(join(here, f), 'utf8');

/** L'impronta dei sorgenti: tests/test_app.py la rifà senza Node, e si accorge se in app/ è rimasta la versione di prima. */
export function stamp() {
  const files = readdirSync(src, { recursive: true, withFileTypes: true }).filter(f => f.isFile()).map(f => relative(here, join(f.parentPath, f.name)).replaceAll('\\', '/'));
  const h = createHash('sha256');
  for (const f of ['build.mjs', 'package-lock.json', ...files].sort()) h.update(f + '\0').update(readFileSync(join(here, f))).update('\0');
  return h.digest('hex').slice(0, 16);
}

/** I componenti di affectUI portano lo stile dentro un elemento <style>, che la pagina non ammette (style-src 'self'). I file restano com'erano: qui il loro CSS passa nel foglio di stile. */
const affectui = {
  name: 'affectui',
  setup(b) {
    b.onLoad({ filter: /[\\/]affectui[\\/].*\.tsx$/ }, ({ path }) => {
      const code = readFileSync(path, 'utf8'), css = /const css = \/\* css \*\/ `([\s\S]*?)\n`;/.exec(code), tag = /<style href="[\w-]+" precedence="default">\s*\{css\}\s*<\/style>/g;
      if (!css || !tag.test(code)) throw new Error(`${path}: non riconosco più il suo stile`);
      const sheet = css[1].replace(/\$\{(\w+)\}/g, (_, k) => new RegExp(`const ${k} = (\\d+);`).exec(code)[1]);
      const jsx = code.replace(tag, '').replace(css[0], '').replace(/^/, `import ${JSON.stringify(path + '?css')};\n`);
      sheets.set(path, sheet);
      return { contents: jsx, loader: 'tsx', resolveDir: dirname(path) };
    });
    b.onResolve({ filter: /\?css$/ }, ({ path }) => ({ path, namespace: 'affectui-css' }));
    b.onLoad({ filter: /.*/, namespace: 'affectui-css' }, ({ path }) => ({ contents: `@layer affectui {${sheets.get(path.slice(0, -4))}\n}`, loader: 'css' }));
  },
};
const sheets = new Map();

const r = await build({
  entryPoints: { app: join(src, 'main.tsx') }, outdir: out, write: false, bundle: true, format: 'esm', jsx: 'automatic', minify: true, charset: 'utf8', legalComments: 'none',
  target: ['safari16.4', 'chrome111', 'firefox114'], define: { 'process.env.NODE_ENV': '"production"' }, plugins: [affectui], logLevel: 'warning',
});
const head = `/* Generato da web/ (${stamp()}): non si modifica qui. Licenze in licenze.txt */\n`;
for (const f of r.outputFiles) writeFileSync(f.path, head + f.text);

const mit = n => `${n.toUpperCase()}\n\n${read(`node_modules/${n}/LICENSE`).trim()}`;
writeFileSync(join(out, 'licenze.txt'), [
  'Il sito del desk contiene questi programmi di altri, ciascuno con la sua licenza.',
  ...['react', 'react-dom', 'scheduler'].map(mit),
  `AFFECTUI (i componenti in web/src/affectui, di cui alcune icone di Hugeicons Free, licenza MIT, © Hugeicons)\n\n${read('src/affectui/LICENSE').trim()}`,
].join(`\n\n${'-'.repeat(70)}\n\n`) + '\n');
for (const f of r.outputFiles) console.log(relative(process.cwd(), f.path), `${Math.round(f.contents.length / 1024)} KB`);
