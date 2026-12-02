import { cpSync, mkdirSync, readdirSync, symlinkSync, writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { join } from 'node:path';

const gate = process.argv[2];
if (!['typecheck', 'unit', 'build', 'browser'].includes(gate)) throw Error('Unknown gate');
const work = '/tmp/desk';
mkdirSync(work);
cpSync('/candidate/src', join(work, 'src'), { recursive: true });
cpSync('/candidate/tests', join(work, 'tests'), { recursive: true });
// Keep installed packages immutable while giving Vite a writable cache directory.
const modules = join(work, 'node_modules');
mkdirSync(modules);
for (const entry of readdirSync('/opt/desk/node_modules')) {
  if (!entry.startsWith('.')) symlinkSync(join('/opt/desk/node_modules', entry), join(modules, entry));
}
writeFileSync(join(work, 'package.json'), '{"private":true,"type":"module"}');
writeFileSync(join(work, 'index.html'), '<html lang="en"><head><meta charset="UTF-8"><title>AegisQuant</title></head><body><div id="root"></div><script type="module" src="/src/main.tsx"></script></body></html>');
function run(bin, args) {
  const child = spawnSync('/opt/desk/node', [bin, ...args], { cwd: work, encoding: 'utf8', maxBuffer: 131072, env: { ...process.env, CI:'1' } });
  process.stdout.write((child.stdout ?? '').slice(-12000));
  process.stderr.write((child.stderr ?? '').slice(-12000));
  if (child.error || child.status !== 0) throw Error(`Gate failed: ${gate} (${child.error?.code ?? child.status})`);
}
const pkg = '/opt/desk/node_modules';
const vite = pkg + '/vite/bin/vite.js';
if (gate === 'typecheck') {
  writeFileSync(join(work, 'tsconfig.json'), JSON.stringify({
    compilerOptions: { target:'ES2022', module:'ESNext', moduleResolution:'Bundler',
      strict:true, noEmit:true, jsx:'react-jsx', lib:['ES2022','DOM','DOM.Iterable'], skipLibCheck:true,
      types:['vite/client','node'], isolatedModules:true },
    include:['src','tests']
  }));
  run(pkg + '/typescript/bin/tsc', ['--project', 'tsconfig.json']);
}
if (gate === 'unit') {
  writeFileSync(join(work, 'vitest.config.mjs'), "export default { test:{ include:['tests/**/*.test.ts','tests/**/*.test.tsx'], passWithNoTests:false, environment:'node', maxWorkers:1 } };");
  run(pkg + '/vitest/vitest.mjs', ['run', '--config', join(work, 'vitest.config.mjs')]);
}
if (gate === 'build' || gate === 'browser') {
  writeFileSync(join(work, 'vite.config.mjs'), "export default { esbuild:{ jsx:'automatic' } };");
  run(vite, ['build', '--config', join(work, 'vite.config.mjs')]);
}
if (gate === 'browser') {
  // Mandatory image-owned smoke plus new journeys. The integration suite must exist.
  run(pkg + '/@playwright/test/cli.js', ['--version']);
  writeFileSync(join(work, 'playwright.config.mjs'), `export default {
    workers:1, retries:0, timeout:20000, reporter:'line',
    use:{ browserName:'chromium', headless:true, baseURL:'http://127.0.0.1:4173' },
    webServer:{ command:'/opt/desk/node ${vite} preview --host 127.0.0.1 --port 4173 --strictPort', url:'http://127.0.0.1:4173', reuseExistingServer:false, timeout:10000 },
    projects:[{name:'desk',testDir:'./tests',testMatch:/\\.spec\\.tsx?$/},{name:'image-smoke',testDir:'./trusted'}]
  };`);
  mkdirSync(join(work,'trusted'));
  cpSync('/opt/desk/smoke.spec.ts',join(work,'trusted/smoke.spec.ts'));
  const cli = pkg + '/@playwright/test/cli.js';
  for (const project of ['image-smoke', 'desk'])
    run(cli, ['test', '--config', join(work,'playwright.config.mjs'), '--project', project]);
}
