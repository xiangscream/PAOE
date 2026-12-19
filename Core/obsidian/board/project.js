// Each mapping has its own owner/task pair, even for identical task numbers.
// Preserve existing Vue Flow keys so upgrading never repacks a saved board.
export function project({team,report,observed_at},verifyUri,projectId){
 if(!report.ok||report.project!==projectId)throw Error('主线不属于当前库')
 const people=team.map(a=>({who:a.staff,home:a.agent_id,role:a.role_summary||'项目成员',
   membership:a.member_status,paused:/^(暂停|备用)/.test(a.member_status)}))
 const allowed=new Set(people.map(p=>p.home))
 const rows=[],unlinked=[],waits=[]
 for(const line of report.lines){
  const {owner,task,staff,links,locator}=line
  if(!line.ok||line.project!==projectId)throw Error('主线登记异常')
  const main=staff+'/'+task.id
  function add(home,who,t,lead){
   if(home!=='rooter-001'&&!allowed.has(home))throw Error('主线成员不属于本项目')
   const title=t.title.replace(/^claim: /,'')
   rows.push({id:[projectId,owner,task.id,home,t.id].join('/'),who,home,main,locator,key:t.id,
    role:people.find(p=>p.who===who)?.role||title,title,state:t.state,
    delivery:t.delivery_state,lead,verified:true,plan:t.plan,focused:t.focused,objective:t.focused?t.objective:"",doing:t.focused?t.doing:"",
    result:t.result,waiting:t.waiting,proof:{artifact:verifyUri(t.artifact),present:verifyUri(t.present),missing:t.missing}})
  }
  add(owner,staff,task,true)
  for(const e of links){
   if(e.kinds.includes('wait'))waits.push({main,who:e.staff,key:e.task,conditions:e.conditions,state:e.state})
   if(!e.kinds.includes('assign'))continue
   if(!['linked','needs_review'].includes(e.state)||e.member?.id!==e.task){
    unlinked.push({main,staff:e.staff,task:e.task,state:e.state})
    continue
   }
   add(e.home,e.staff,e.member,false)
  }
 }
 return {project:report.project,people,rows,sources:{empty:!rows.length,unlinked,waits,issues:report.issues},
  time:observed_at.slice(5,19).replace('T',' ')}
}