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
const workspaceVersion=JSON.parse(await readFile('package.json','utf8')).version;
const output=process.env.WORKSPACE_BUILD_DIR||'dist';
await mkdir(path.join(output,'assets'), {recursive:true});
await build({plugins:[localFiles],absWorkingDir:process.cwd(),tsconfigRaw:{compilerOptions:{jsx:'react-jsx'}},entryPoints:['./frontend/src/main.jsx'],bundle:true,splitting:true,format:'esm',outdir:path.join(output,'assets'),entryNames:'app',chunkNames:'[name]-[hash]',minify:true,jsx:'automatic',define:{'process.env.NODE_ENV':'"production"','__WORKSPACE_VERSION__':JSON.stringify(workspaceVersion)},metafile:true}).then(async result=>{
  await (await import('node:fs/promises')).writeFile(path.join(output,'build-meta.json'),JSON.stringify(result.metafile,null,2));
});
await copyFile('frontend/index.html',path.join(output,'index.html'));
await copyFile('frontend/public/robot.svg',path.join(output,'assets/robot.svg'));
await copyFile('frontend/public/report-notification.svg',path.join(output,'assets/report-notification.svg'));
console.log('React production build ready: dist/');
