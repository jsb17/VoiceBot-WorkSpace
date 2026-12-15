import {build} from 'esbuild';
import {mkdir, copyFile} from 'node:fs/promises';
import {readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import path from 'node:path';
// Resolve files through Node so the build also works in restricted Windows workspaces.
const localFiles={name:'local-files',setup(build){
 build.onResolve({filter:/.*/},args=>{
  const from=args.importer||path.join(process.cwd(),'package.json');
  const target=args.path.startsWith('.')||path.isAbsolute(args.path)?path.resolve(path.dirname(from),args.path):createRequire(from).resolve(args.path);
  return {path:target,namespace:'local'};
 });
 build.onLoad({filter:/.*/,namespace:'local'},async args=>({contents:await readFile(args.path,'utf8'),loader:args.path.endsWith('.css')?'css':args.path.endsWith('.jsx')?'jsx':'js',resolveDir:path.dirname(args.path)}));
}};
await mkdir('dist/assets', {recursive:true});
await build({plugins:[localFiles],absWorkingDir:process.cwd(),tsconfigRaw:{compilerOptions:{jsx:'react-jsx'}},entryPoints:['./frontend/src/main.jsx'],bundle:true,splitting:true,format:'esm',outdir:'dist/assets',entryNames:'app',chunkNames:'[name]-[hash]',minify:true,jsx:'automatic',define:{'process.env.NODE_ENV':'"production"'},metafile:true}).then(async result=>{
  await (await import('node:fs/promises')).writeFile('dist/build-meta.json',JSON.stringify(result.metafile,null,2));
});
await copyFile('frontend/index.html','dist/index.html');
await copyFile('frontend/public/robot.svg','dist/assets/robot.svg');
console.log('React production build ready: dist/');
