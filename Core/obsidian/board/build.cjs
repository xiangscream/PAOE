const fs=require('fs'),path=require('path')
process.chdir(__dirname)
const core=path.resolve('../..'),ui=core+'/front/ui',nm=ui+'/node_modules'
const out=path.resolve('../paoe-board-readonly')
fs.mkdirSync(out,{recursive:true})
const {build}=require(nm+'/vite')
const vue=require(nm+'/@vitejs/plugin-vue')
const file=path.join(out,'main.js')
async function bundle(){
 for(const name of ['board_scope.py','read.py','action.py','review.py','manifest.json']){
  fs.writeFileSync(path.join(out,name),fs.readFileSync(name,'utf8').replace(/\r\n/g,'\n'))
 }
 const result=await build({
  configFile:false,root:process.cwd(),plugins:[vue()],
  resolve:{alias:[{find:'tool-markdown',replacement:core+'/front/vendor/markdown-it-15.0.3.mjs'},{find:/^vue$/,replacement:nm+'/vue/dist/vue.esm-bundler.js'},
    {find:'@vue-flow/core',replacement:nm+'/@vue-flow/core'},
    {find:'workspace-host',replacement:core+'/obsidian/shared/host.ts'},
    {find:'desk',replacement:core+'/obsidian'},{find:'ui',replacement:ui+'/src'}]},
  define:{'process.env.NODE_ENV':'"production"'},
  build:{write:false,cssCodeSplit:false,minify:'esbuild',lib:{fileName:'main',cssFileName:'workspace',entry:path.resolve('plugin.js'),formats:['cjs']},
   rollupOptions:{external:['obsidian','electron','fs','path','url','child_process','os','http','https',/^node:/],output:{inlineDynamicImports:true}}}
 })
 const items=result[0].output
 const css=items.find(f=>f.fileName.endsWith('.css')).source
 fs.writeFileSync(file,items.find(f=>f.type==='chunk').code.replace('"WIRE_CSS"',()=>JSON.stringify(css)))
 if(!fs.readFileSync(file,'utf8').includes('wire-node'))throw Error('Missing styles')
}
bundle().catch(e=>{console.error(e);process.exitCode=1})
