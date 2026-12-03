import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { execFileSync } from 'node:child_process';

const html = fs.readFileSync(process.argv[2] || 'G:\\Users\\Administrator\\Documents\\deepseek-harness\\default-workspace\\重建车间\\抖音面板.html', 'utf8');
const blocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
console.log('script blocks:', blocks.length);
let fail = 0;
blocks.forEach((m, i) => {
  const tmp = path.join(os.tmpdir(), 'dychk_' + (i + 1) + '.js');
  fs.writeFileSync(tmp, m[1]);
  try {
    execFileSync('node', ['--check', tmp], { stdio: 'pipe' });
    console.log('block', i + 1, 'OK', '(' + m[1].length + ' chars)');
  } catch (e) {
    fail++;
    console.log('block', i + 1, 'FAIL:');
    console.log(String(e.stderr).split('\n').slice(0, 8).join('\n'));
  }
});
process.exit(fail ? 1 : 0);
