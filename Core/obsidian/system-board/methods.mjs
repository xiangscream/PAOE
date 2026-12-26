// Read only the selected catalog under the registered library roots.
import fs from 'fs'
import path from 'path'

const menus={workflow:'Workflow流程库.md',skill:'Skill技能库.md',tool:'Tool工具库.md'}

// A registered path is an address, not an identity string. On Windows an
// 8.3 alias and its long spelling refer to the same file. For links from a
// menu, check the current destination against the selected category instead.
async function text(file,category){
 const actual=await fs.promises.realpath(file)
 if(category){
  const relative=path.relative(category,actual)
  if(path.isAbsolute(relative)||relative.split(path.sep)[0]==='..')
   throw Error('参考原件在当前分类之外 · '+file)
 }
 return (await fs.promises.readFile(actual,'utf8')).replace(/^\uFEFF/,'')
}

async function roots(installation){
 const install=JSON.parse(await text(installation))
 if(!install.library_roots_config)throw Error('未登记方法库')
 return JSON.parse(await text(path.resolve(install.library_roots_config)))
}

export async function registeredTools(installation){
 const {tool_catalog}=await roots(installation)
 if(!tool_catalog)return null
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
  async function readOriginal(){
   if(kind==='skill'&&!/\((?:\.\/)?SKILL\.md[)#]/.test(await text(base+target,base)))
    throw Error('具名页未指向当前技能正文 · '+title)
   return original(kind,{id,title},file,base)
  }
  result.push({kind,id,title,description,path:file,original:readOriginal})
 }
 if(!result.length)throw Error('没有读到现行分类 · '+kind)
 return result
}

// A curated page controls both order and wording. If none was written, read
// the index the CLI already generates. A broken curated menu stays visible as
// an error; silently switching to a different list would hide the broken link.
async function optionalText(file,base){
 try{return await text(file,base)}
 catch(error){if(error.code==='ENOENT')return null;throw error}
}

// Match the catalog's flat id and status values, including quoted names.
function field(header,name){
 const value=header.split(/\r?\n/).find(line=>line.startsWith(name+':'))?.slice(name.length+1).trim()
 return value?.replace(/^(['"])(.*)\1$/,'$2')
}

async function original(kind,item,file,base){
 const body=await text(file,base)
 const head=/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/.exec(body)
 const meta=head?.[1]||''
 const status=field(meta,'status')||'active'
 if(!body.trim()||status==='retired'||status==='archived')
  throw Error('原件为空或已归档 · '+item.title)
 if(kind==='tool')return body
 if(status!=='active'||field(meta,'id')!==item.id)
  throw Error('原件身份或状态已变化 · '+item.title)
 return body.slice(head[0].length)
}

async function generated(kind,base){
 const source=await optionalText(base+'.paos/catalog.json',base)
 if(source===null)return []
 const {items,kind:category}=JSON.parse(source)
 if(category!==kind||!Array.isArray(items))throw Error('目录分类不符 · '+kind)
 return items.filter(item=>item.status==='active').map(item=>{
  const file=path.resolve(base,item.relative_path.replace(/\\/g,'/')).replace(/\\/g,'/')
  return {kind,id:item.id,title:item.title,description:item.description,path:file,
   original:()=>original(kind,item,file,base)}
 })
}

// An optional tools menu is a sibling of the standard skill/ and workflow/
// roots. A local tools note, in contrast, has its own registered address.
async function tools({skill_root,workflow_root,tool_catalog}){
 const local=tool_catalog?[{kind:'tool',id:'local',title:'本机工具目录',
  path:tool_catalog,original:()=>text(tool_catalog)}]:[]
 if(!skill_root||!workflow_root)return local
 const [skill,workflow]=await Promise.all([skill_root,workflow_root].map(p=>fs.promises.realpath(p)))
 const library=path.dirname(skill)
 if(path.relative(path.join(library,'workflow'),workflow)||path.relative(path.join(library,'skill'),skill))
  return local
 const base=path.join(library,'tool').replace(/\\/g,'/')+'/'
 const source=await optionalText(base+menus.tool,base)
 return source===null?local:rows('tool',source,base)
}

export async function methods(kind,installation){
 if(!Object.hasOwn(menus,kind))throw Error('未知分类')
 const config=await roots(installation)
 if(kind==='tool')return tools(config)
 const root=config[kind+'_root']
 if(!root)throw Error('方法库未登记 · '+kind)
 const base=(await fs.promises.realpath(root)).replace(/\\/g,'/')+'/'
 const source=await optionalText(base+menus[kind],base)
 return source===null?generated(kind,base):rows(kind,source,base)
}
