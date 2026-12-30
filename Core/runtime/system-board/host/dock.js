// Works keep their own ids, commands and saved positions. Docking is a view
// of the current author links; it never creates a group in the project files.
(function(){
  'use strict'
  const bottom=b=>b.y+b.height
  const right=b=>b.x+b.width
  const hits=(a,b)=>a.x<right(b)&&b.x<right(a)&&a.y<bottom(b)&&b.y<bottom(a)

  // A shared base needs a single, unbroken row. Leave a gap that could
  // accommodate a whole seat free, and never span a third person's seat.
  function contiguous(row,agents){
    const first=row[0],last=row.at(-1)
    for(let i=1;i<row.length;i++){
      const a=row[i-1],b=row[i],gap=b.x-right(a)
      if(a.y!==b.y||bottom(a)!==bottom(b)||gap<0||gap>=a.width)return false
    }
    const span={...first,width:right(last)-first.x}
    return !agents.some(a=>!row.includes(a)&&hits(a,span))
  }

  function dock(boxes,links){
    const agents=boxes.filter(b=>!b.id.startsWith('work:'))
    const byId=new Map(boxes.map(b=>[b.id,b]))
    const owners=new Map()
    for(const [from,to] of links){
      if(!to.startsWith('work:'))continue
      if(!owners.has(to))owners.set(to,new Set())
      owners.get(to).add(from)
    }
    const singles=new Map(),shared=new Map(),remote=new Set()
    for(const [id,ids] of owners){
      const work=byId.get(id)
      if(!work||work.fixed)continue
      const row=Array.from(ids,key=>byId.get(key))
      if(row.includes(undefined))continue
      row.sort((a,b)=>a.x-b.x)
      if(row.length===1){
        const agent=row[0]
        if(!singles.has(agent))singles.set(agent,[])
        singles.get(agent).push(work)
      }else if(contiguous(row,agents)){
        const key=JSON.stringify(row.map(a=>a.id))
        if(!shared.has(key))shared.set(key,{row,works:[]})
        shared.get(key).works.push(work)
      }else remote.add(id)
    }
    // A common shelf spans the authors first. Their individual shelves
    // continue directly below it. Any other coauthor set keeps plain links.
    const mounted=new Map(),seated=new Set(),loose=new Map()
    function attach(row,common){
      if(row.some(a=>seated.has(a)))return
      const plan=[]
      function stack(works,authors,y){
        const x=authors[0].x,width=right(authors.at(-1))-x
        const owners=authors.map(a=>a.id)
        for(const item of works){
          plan.push({...item,x,y,width,owners})
          y+=item.height
        }
        return y
      }
      const edge=stack(common,row,bottom(row[0]))
      for(const agent of row)stack(singles.get(agent)||[],[agent],edge)
      // An automatic cross-row work may occupy the first slot in this
      // author's column. It can use a vacated slot in the same column,
      // keeping its wires. A pinned work or another person's card stays.
      const moving=new Set(plan.map(p=>p.id))
      const parked=[]
      for(const box of byId.values()){
        if(moving.has(box.id)||!plan.some(p=>hits(p,box)))continue
        if(!remote.has(box.id)||!row.some(a=>a.x===box.x&&owners.get(box.id).has(a.id)))return
        const slots=plan.map(p=>byId.get(p.id)).filter(p=>p.x===box.x&&p.y>=bottom(box))
        const place=slots.findLast(p=>{
          const candidate={...box,y:p.y}
          return !plan.some(q=>hits(q,candidate))&&!parked.some(q=>hits(q,candidate))&&
            ![...byId.values()].some(q=>!moving.has(q.id)&&hits(q,candidate))
        })
        if(!place)return
        parked.push({...box,y:place.y})
      }
      for(const slot of parked){
        loose.set(slot.id,slot)
        byId.set(slot.id,slot)
      }
      for(const slot of plan){
        mounted.set(slot.id,slot)
        byId.set(slot.id,slot)
      }
      for(const a of row)seated.add(a)
    }
    for(const {row,works} of shared.values())attach(row,works)
    for(const a of singles.keys())attach([a],[])
    return {mounted,loose}
  }
  if(typeof module==='object')module.exports=dock
  else window.Paoe.dock=dock
})()
