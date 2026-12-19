// Read only the selected catalog under the registered library roots.
import fs from 'fs'
import os from 'os'
import path from 'path'

const menus={workflow:'Workflow流程库.md',skill:'Skill技能库.md',tool:'Tool工具库.md'}

async function text(file){
 const real=await fs.promises.realpath(file)
 if(path.resolve(real)!==path.resolve(file))throw Error('参考原件发生重定向 · '+file)
 return (await fs.promises.readFile(real,'utf8')).replace(/^\uFEFF/,'')
}

async function roots(){
 const install=JSON.parse(await text(path.join(os.homedir(),'.paos','installation.json')))
 if(!install.library_roots_config)throw Error('未登记方法库')
 return JSON.parse(await text(path.resolve(install.library_roots_config)))
}

export async function registeredTools(){
 const {tool_catalog}=await roots()
 if(!tool_catalog)throw Error('本机工具目录未登记')
 return {path:tool_catalog,body:await text(tool_catalog)}
}

// Only the first link of each workflow row identifies a method. The rest
// point to sections. Skill titles lead to a named page and its sibling SKILL.md.
function rows(kind,source,base){
 const result=[]
 const starts={workflow:'| 任务场景 | 首选入口与关键阶段直达 |',
  skill:'## 现行 active Skill',tool:'| 当前想做什么 | 工具说明页 |'}
 let active=false
 for(const line of source.split(/\r?\n/)){
  if(!active){
   if(line.startsWith(starts[kind]))active=true
   continue
  }
  if(line.startsWith('## ')||(kind!=='skill'&&!line.startsWith('|')))break
  const match=kind==='skill'
   ? /^- \[([^\]]+)\]\(([^)]+)\)/.exec(line)
   : /^\| ([^|]+) \| \[([^\]]+)\]\(([^)]+)\)/.exec(line)
  if(!match)continue
  if(kind==='workflow'&&!match[1].startsWith('**WF-'))continue
  const title=match.at(-2), target=decodeURIComponent(match.at(-1))
  const pattern=kind==='skill'?/^([a-z0-9-]+)\/[\p{L}\d-]+\.md$/u
   :kind==='workflow'?/^Workflows\/(wf-[a-z0-9-]+)\.md$/:/^([a-z0-9-]+)\.md$/
  const id=pattern.exec(target)?.[1]
  if(!id||result.some(item=>item.id===id))throw Error('分类入口无效或重复 · '+title)
  const description=kind==='skill'?id:match[1].replace(/[*`]/g,'')
  const file=base+(kind==='skill'?id+'/SKILL.md':target)
  async function original(){
   if(kind==='skill'&&!/\((?:\.\/)?SKILL\.md[)#]/.test(await text(base+target)))
    throw Error('具名页未指向当前技能正文 · '+title)
   const body=await text(file)
   const header=/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/.exec(body)?.[1]||''
   if(!body.trim()||/^status:\s*(retired|archived)\s*$/m.test(header))
    throw Error('原件为空或已归档 · '+title)
   if(kind!=='tool'){
    if(!/^status: active\s*$/m.test(header)||!header.split(/\r?\n/).includes('id: '+id))
     throw Error('原件身份或状态已变化 · '+title)
    return body.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/,'')
   }
   return body
  }
  result.push({kind,id,title,description,path:file,original})
 }
 if(!result.length)throw Error('没有读到现行分类 · '+kind)
 return result
}

export async function methods(kind){
 if(!Object.hasOwn(menus,kind))throw Error('未知分类')
 const config=await roots()
 const {skill_root,workflow_root}=config
 if(!skill_root||!workflow_root)throw Error('方法库未登记')
 const library=path.dirname(path.resolve(skill_root))
 if(path.join(library,'workflow')!==path.resolve(workflow_root)||path.basename(skill_root)!=='skill')
  throw Error('登记位置不符合三类目录结构')
 const base=path.join(library,kind).replace(/\\/g,'/')+'/'
 return rows(kind,await text(base+menus[kind]),base)
}
