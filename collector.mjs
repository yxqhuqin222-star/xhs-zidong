import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
const python = path.join(root, '.venv', 'bin', 'python');
const result = spawnSync(python, [path.join(root, 'collector.py'), process.argv[2] || 'sync'], {
  cwd: root,
  encoding: 'utf8',
  stdio: 'inherit',
  timeout: 15 * 60 * 1000,
});

if (result.error) {
  console.error(`采集器启动失败：${result.error.message}`);
  process.exit(1);
}
process.exit(result.status ?? 1);
