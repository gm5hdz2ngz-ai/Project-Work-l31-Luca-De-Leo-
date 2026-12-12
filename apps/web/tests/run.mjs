// Compila il parser e i suoi test con TypeScript già dichiarato: non richiede il supporto TS nativo di Node.
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawnSync} from 'node:child_process';
import ts from 'typescript';
const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const output = path.resolve(web, '../../.checks/web-unit');
for (const relative of ['src/api/sse.ts', 'src/api/generation.ts', 'tests/sse.test.ts', 'tests/generation.test.ts']) {
  const source = fs.readFileSync(path.join(web, relative), 'utf8').replace(/(\.\.\/src\/api\/[^']+)\.ts/g, '$1.js');
  const result = ts.transpileModule(source, {compilerOptions: {target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext}});
  const target = path.join(output, relative.replace(/\.ts$/, '.js'));
  fs.mkdirSync(path.dirname(target), {recursive: true});
  fs.writeFileSync(target, result.outputText);
}
fs.writeFileSync(path.join(output,'package.json'), '{"type":"module"}');
const result = spawnSync(process.execPath, ['--test',path.join(output,'tests/sse.test.js'),path.join(output,'tests/generation.test.js')], {stdio:'inherit'});
process.exit(result.status ?? 1);
