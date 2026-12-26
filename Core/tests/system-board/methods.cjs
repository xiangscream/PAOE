// Exercise the same module as the desktop view in a disposable home.
const assert=require('node:assert/strict')
const fs=require('node:fs'),os=require('node:os'),path=require('node:path')
const {spawnSync}=require('node:child_process')

function write(name,body){
  const file=path.resolve(name)
  fs.mkdirSync(path.dirname(file),{recursive:true})
  fs.writeFileSync(file,body)
}

async function exercise(){
  assert.equal(os.homedir(),process.cwd())
  const plugin=process.env.BOARD_PLUGIN||path.join(__dirname,'../../obsidian/system-board')
  const {methods,registeredTools}=require(path.resolve(plugin,'methods.mjs'))
  const installation=path.resolve('乙 库/installation.json')
  write('.paos/installation.json',JSON.stringify({library_roots_config:path.resolve('other.json')}))
  write('other.json',JSON.stringify({tool_catalog:path.resolve('other.md')}))
  write('other.md','甲库登记')
  write(installation,JSON.stringify({library_roots_config:path.resolve('roots.json')}))
  write('roots.json',JSON.stringify({
    skill_root:path.resolve('skill'),workflow_root:path.resolve('workflow'),tool_catalog:path.resolve('local.md')
  }))
  write('workflow/Workflow流程库.md','| 任务场景 | 首选入口与关键阶段直达 |\n| **WF-01** | [走查](Workflows/wf-check.md) |')
  write('workflow/Workflows/wf-check.md','---\nid: wf-check\nstatus: active\n---\n走查步骤')
  write('skill/Skill技能库.md','## 现行 active Skill\n- [校对](proof/校对.md)')
  write('skill/proof/校对.md','[打开](SKILL.md)')
  write('skill/proof/SKILL.md','---\nid: proof\nstatus: active\n---\n校对步骤')
  write('tool/Tool工具库.md','| 当前想做什么 | 工具说明页 |\n| 看原件 | [查看](view.md) |')
  write('tool/view.md','工具用法')
  write('local.md','本机登记')
  for(const [kind,expected] of [['workflow','走查步骤'],['skill','校对步骤'],['tool','工具用法']]){
    const rows=await methods(kind,installation)
    assert.equal(rows.length,1)
    assert.equal(await rows[0].original(),expected)
  }
  assert.equal((await registeredTools(installation)).body,'本机登记')
  assert.equal((await registeredTools(path.resolve('.paos/installation.json'))).body,'甲库登记')
  // First use: the generated index is enough. The files can be in independent
  // directories. An empty catalog is a valid state, a damaged menu is not.
  write('new.json',JSON.stringify({library_roots_config:path.resolve('new-roots.json')}))
  const newRoots={skill_root:path.resolve('新 技能'),workflow_root:path.resolve('文档/工作流')}
  write('new-roots.json',JSON.stringify(newRoots))
  write('文档/工作流/.paos/catalog.json',JSON.stringify({kind:'workflow',items:[]}))
  write('新 技能/proof/SKILL.md','---\nid: "proof"\ntitle: 校对\n---\n检查原件')
  assert.deepEqual(await methods('workflow','new.json'),[])
  assert.deepEqual(await methods('skill','new.json'),[])
  assert.deepEqual(await methods('tool','new.json'),[])
  assert.equal(await registeredTools('new.json'),null)
  write('new-roots.json',JSON.stringify({...newRoots,tool_catalog:path.resolve('local.md')}))
  assert.equal(await (await methods('tool','new.json'))[0].original(),'本机登记')
  write('新 技能/.paos/catalog.json',JSON.stringify({kind:'skill',items:[
   {id:'proof',title:'校对',status:'active',relative_path:'proof\\SKILL.md'},
   {id:'retired',title:'旧件',status:'retired',relative_path:'retired/SKILL.md'}]}))
  const entries=await methods('skill','new.json')
  assert.deepEqual(entries.map(r=>r.title),['校对'])
  assert.equal(await entries[0].original(),'检查原件')
  write('新 技能/proof/SKILL.md','---\nid: other\n---\n已换稿')
  await assert.rejects(entries[0].original(),/身份/)
  write('新 技能/Skill技能库.md','有意选用，格式损坏')
  await assert.rejects(methods('skill','new.json'),/没有读到现行分类/)
  write('skill/.paos/catalog.json','{}')
  assert.equal((await methods('skill',installation))[0].id,'proof')
  write('skill/proof/SKILL.md','---\nid: proof\nstatus: retired\n---\n旧稿')
  await assert.rejects((await methods('skill',installation))[0].original(),/已归档/)
  if(process.platform==='win32'){
    // Preserve the short path supplied by runner TEMP. The other catalog can
    // use the long path to the same library in a different letter case.
    write('alias.json',JSON.stringify({
      skill_root:path.resolve('SKILL'),workflow_root:fs.realpathSync.native('workflow')
    }))
    write('profile.json',JSON.stringify({library_roots_config:path.resolve('ALIAS.JSON')}))
    const known=await methods('workflow',path.resolve('PROFILE.JSON'))
    assert.equal(await known[0].original(),'走查步骤')
  }
  // The selected catalog can change after the list opened. A junction to
  // another category must not make its content part of this one.
  const previouslyListed=(await methods('workflow',installation))[0]
  fs.renameSync('workflow/Workflows','outside')
  fs.symlinkSync(path.resolve('outside'),'workflow/Workflows',process.platform==='win32'?'junction':'dir')
  await assert.rejects(previouslyListed.original(),/当前分类之外/)
  console.log('PASS plugin-local workflow, skill, tool, local catalog and retirement')
}

if(process.argv[2]==='--fixture'){
  exercise().catch(error=>{console.error(error);process.exitCode=1})
}else{
  const tmp=fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()),'board-methods-'))
  try{
    const result=spawnSync(process.execPath,[__filename,'--fixture'],{
      cwd:tmp,stdio:'inherit',env:{...process.env,HOME:tmp,USERPROFILE:tmp}
    })
    if(result.error)throw result.error
    assert.equal(result.status,0)
  }finally{fs.rmSync(tmp,{recursive:true})}
}
