// Compact view uses its own layout. Never interpret the full board's absolute positions here.
const size = n => n.agent?[234,108]:[226,104]
const overlap = (a,b) => Math.abs(a.x-b.x)<(size(a)[0]+size(b)[0])/2+14 &&
 Math.abs(a.y-b.y)<(size(a)[1]+size(b)[1])/2+16
const side = [[-309,0],[309,0]], pair = [[-160,196],[160,196]]
const around = [...side,...pair,[0,-196],[-160,-196],[160,-196],[0,196]]
const small = [[-122,-189],[122,-189],[-122,189],[122,189]]
export function plan(people,docs,positions,focus){
 const placed=[],out={}
 function add(n,x,y){
  out[n.id]={x,y};placed.push({...n,x,y})
 }
 // Reserve every user position before placing a new publisher or document.
 for(const n of [...people,...docs]){
  const p=positions[n.id]
  if(p){out[n.id]=p;placed.push({...n,...p})}
 }
 function free(n,ox,oy,preferred){
  // Search outward in rectangular rings. Each step is larger than a card plus its gutter.
  const test=([dx,dy])=>{
   const x=ox+dx,y=oy+dy
   if(placed.some(p=>overlap(p,{...n,x,y})))return false
   add(n,x,y);return true
  }
  if(preferred.some(test))return
  for(let k=1;;k++)for(let i=-k;i<=k;i++){
   if([[k,i],[-k,i],[i,k],[i,-k]].some(([x,y])=>test([x*270,y*162])))return
  }
 }
 for(const [i,a] of people.entries()){
  if(out[a.id])continue
  const [x,y]=focus?[0,0]:[[575,86],[149,298],[753,298]][i]||[149+604*((i-1)%2),298+606*Math.floor((i-1)/2)]
  free(a,x,y,[[0,0]])
 }
 for(const [i,a] of people.entries()){
  const group=docs.filter(d=>d.ownerId===a.id)
  const {x,y}=out[a.id]
  const preferred=focus?(group.length>2?small:group.length===2?[[0,-185],[0,185]]:[[0,185]]):
   i===0?[[-340,0],[340,0],[-160,-196],[160,-196]]:
   group.length===1?[[0,196]]:around
  for(const d of group)if(!out[d.id])free(d,x,y,[...preferred,...around])
 }
 // Orphaned pieces have no inferred publisher or connection.
 for(const d of docs)if(!out[d.id])free(d,0,300,[[0,0]])
 return out
}

// Prefer a two-bend connector. When another card blocks it, search the obstacle
// boundaries for the shortest clear channel. Endpoints are always on card edges.
export function route(a,b,others,team){
 const dx=b.x-a.x,dy=b.y-a.y
 const vertical=Math.abs(dy)>132
 const hits=(p,q)=>others.some(n=>{
  if(n.id===a.id||n.id===b.id)return false
  const [w,h]=size(n)
  return Math.max(p[0],q[0])>n.x-w/2-4&&Math.min(p[0],q[0])<n.x+w/2+4&&
         Math.max(p[1],q[1])>n.y-h/2-4&&Math.min(p[1],q[1])<n.y+h/2+4
 })
 const options=[]
 for(const v of [vertical,!vertical]){
  const sign=Math.sign(v?dy:dx)||1
  const [w,h]=size(b)
  const s=v?[a.x+(team?0:Math.max(-66,Math.min(dx,66))),a.y+sign*54]:[a.x+sign*117,a.y]
  const t=v?[b.x,b.y-sign*h/2]:[b.x-sign*w/2,b.y]
  const j=v?1:0
  if((t[j]-s[j])*sign<0)continue
  const mid=(s[j]+t[j])/2
  const channels=[mid,...others.flatMap(n=>v?[n.y-64,n.y+64]:[n.x-127,n.x+127])]
  for(const c of channels){
   if((c-s[j])*sign<0||(t[j]-c)*sign<0)continue
   const p=s.slice(),q=t.slice();p[j]=q[j]=c
   const line=[s,p,q,t]
   if(!hits(s,p)&&!hits(p,q)&&!hits(q,t))return line
   options.push(line)
  }
 }
 return options[0]||[[a.x,a.y],[b.x,b.y]]
}