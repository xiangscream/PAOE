import {plan,route} from './placement'
import {caption} from './captions'
// Only a unique TEAM <-> mainline transition carries a position. Retain all
// other mappings by their own keys, including mappings absent on this refresh.
export function carryPositions(rows,layout,project){
 const {points,fold}=layout
 const next={}
 for(const r of rows)(next[r.who]??=[]).push(r.id)
 for(const [who,ids] of Object.entries(next)){
  if(ids.length!==1)continue
  const id=ids[0],teamId=project+'/team/'+who
  const last=layout.members?.[who]
  // Old layouts have no active index. An exact saved position wins on upgrade.
  if(!last&&points[id])continue
  const previous=last||Object.keys(points).filter(k=>k===teamId||
    (k.split('/').length===4&&!k.startsWith(project+'/work/')&&k.endsWith('/'+who)))
  if(previous.length!==1)continue
  const from=previous[0]
  if(from===id||!points[from]||(from!==teamId&&id!==teamId))continue
  points[id]={...points[from]}
  fold[id]=!!fold[from]
 }
 layout.members=next
}

// Preserve the approved publisher cluster, then place the rest of TEAM around it.
// Vue Flow uses top left coordinates. The former presentation used card centres.
export function compose(rows,entries,layout,project,legacy={}){
 const workId=e=>project+'/work/'+e.key
 const {points,fixed}=layout
 const names=new Set(entries.map(e=>e.home))
 const publishers=rows.filter(r=>names.has(r.who)).sort((a,b)=>Number(!!b.lead)-Number(!!a.lead)||a.who.localeCompare(b.who))
 const owners=publishers.map(r=>({id:r.id,agent:true}))
 const docs=entries.flatMap(entry=>{
   const matches=publishers.filter(r=>r.who===entry.home)
   const exact=matches.filter(r=>r.tasks.some(t=>t.key===entry.task))
   // Preserve unmatched items for inspection, without inventing a task edge.
   const source=exact.length===1?exact[0]:null
   return [{...caption(entry),entry,owner:entry.home,ownerId:source?.id,id:entry.key}]
 }).sort((a,b)=>Number(b.review)-Number(a.review))
 const occupied={}
 const prior=legacy.all||{}
 for(const row of rows){
  const point=points[row.id]
  if(point)occupied[row.id]={x:point.x+117,y:point.y+54}
  else if(prior[row.who]&&rows.filter(r=>r.who===row.who).length===1)occupied[row.id]=prior[row.who]
 }
 // A manually placed piece can occupy the previous space of a folded one.
 for(const d of [...docs].sort((a,b)=>Number(!!prior[b.id]?.fixed)-Number(!!prior[a.id]?.fixed))){
  const p=points[workId(d.entry)]
  if(p)occupied[d.id]={x:p.x+113,y:p.y+52}
  else if(prior[d.id]&&(prior[d.id].fixed||!Object.values(occupied).some(p=>Math.abs(p.x-prior[d.id].x)<244&&Math.abs(p.y-prior[d.id].y)<122))){
   occupied[d.id]=prior[d.id]
   if(prior[d.id].fixed)fixed[d.id]=true
  }
 }
 // Reserve existing TEAM cards as obstacles for future incremental publications.
 const others=rows.filter(r=>!names.has(r.who))
 const pinned=others.filter(r=>points[r.id]).map(r=>({agent:true,id:r.id}))
 const placement=plan([...owners,...pinned],docs,occupied,false)
 for(const row of publishers){
  const p=placement[row.id]
  points[row.id]??={x:p.x-117,y:p.y-54}
 }
 for(const d of docs){
  const p=placement[d.id]
  points[workId(d.entry)]??={x:p.x-113,y:p.y-52}
 }
 const used=Object.values(placement)
 const rest=others.filter(r=>!points[r.id])
 const old=legacy.order||{}
 rest.sort((a,b)=>(old[a.id]?.y||0)-(old[b.id]?.y||0)||(old[a.id]?.x||0)-(old[b.id]?.x||0))
 let slot=0
 for(const r of rest){
  let x,y
  do{
   const line=Math.floor(slot/5)
   x=72+Math.floor(slot++%5)*261
   y=line%2===0?-100-132*(line/2):680+132*((line-1)/2)
  }while(used.some(p=>Math.abs(x-p.x)<249&&Math.abs(y-p.y)<124))
  points[r.id]={x:x-117,y:y-54}
  used.push({x,y})
 }
 return docs.map(data=>({id:workId(data.entry),type:'work',position:{...points[workId(data.entry)]},
   selectable:false,connectable:false,draggable:true,focusable:false,data}))
}
export function elbow(edge,visible){
 function center(n){
  const agent=n.type==='person'
  return {agent,id:n.id,x:n.position.x+(agent?117:113),y:n.position.y+(agent?54:52)}
 }
 return 'M'+route(center(edge.sourceNode),center(edge.targetNode),visible.map(center),edge.type==='cable').map(p=>p.join(',')).join(' L')
}