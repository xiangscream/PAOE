// Orthogonal routes on the visible card rectangles. Coordinates stay in
// canvas space. No route, hover or display choice changes the stored layout.
(function(){
  'use strict'
  const clearance=8, pitch=8, radius=6
  // Round outward, never into a card. Slightly offset rows share the
  // same set of parallel lanes instead of multiplying the search grid.
  const lane=(v,dir)=>dir*Math.ceil((dir*v+clearance)/pitch)*pitch
  const distance=(a,b)=>Math.abs(a[0]-b[0])+Math.abs(a[1]-b[1])
  const side=(box,dir)=>dir>0?box.right:box.left

  // One physical line per shared interval. Each interval knows which
  // works still need it, so focusing a leaf lights only its path home.
  function stem(owner,works,boxes,trunks,add){
    const sign=works[0].top>=owner.bottom?1:-1
    works.sort((a,b)=>sign*(a.pin-b.pin))
    const last=works.at(-1),bottom=sign>0?owner.bottom:owner.top
    const x=(owner.left+owner.right)/2
    if(works.length===1){
      const y=sign>0?last.top:last.bottom
      if(!boxes.some(b=>b!==owner&&b!==last&&b.left<x&&b.right>x&&
          b.top<Math.max(y,bottom)&&b.bottom>Math.min(y,bottom))){
        add(owner.id,[last.id],[[x,bottom],[x,y]],true)
        return true
      }
    }
    // A work is in this column when it spans the owner's centre line.
    // Lay a trunk outside the whole stack, even after small manual drags.
    const y=bottom-sign*24
    const choices=[-1,1].map(dir=>{
      const edge=dir*Math.max(...[owner,...works].map(b=>dir*side(b,dir)))
      const rail=lane(edge,dir)+dir*pitch
      const outlets=[{box:owner,pin:y},...works.map(box=>({box,pin:box.pin}))]
      const length=outlets.reduce((sum,p)=>sum+Math.abs(side(p.box,dir)-rail),0)
      return {dir,rail,outlets,length}
    })
    for(const {dir,rail,outlets} of choices.sort((a,b)=>a.length-b.length)){
      const top=Math.min(y,last.pin),bottom=Math.max(y,last.pin)
      // Stacked authors of the same work must never share a physical
      // trunk: the two paths would look like one assignment.
      if(trunks.some(t=>t.rail===rail&&t.top<bottom&&t.bottom>top))continue
      const blocked=boxes.some(b=>{
        if(b.top>=bottom||b.bottom<=top)return false
        if(b.left<=rail&&rail<=b.right)return true
        return outlets.some(({box,pin})=>box!==b&&b.top<pin&&b.bottom>pin&&
          b.left<Math.max(rail,side(box,dir))&&b.right>Math.min(rail,side(box,dir)))
      })
      if(blocked)continue
      trunks.push({rail,top,bottom})
      let previous=y
      works.forEach((w,i)=>{
        const segment=i?[[rail,previous],[rail,w.pin]]:[[side(owner,dir),y],[rail,y],[rail,w.pin]]
        add(owner.id,works.slice(i).map(item=>item.id),segment,true,false,!i,false)
        add(owner.id,[w.id],[[rail,w.pin],[side(w,dir),w.pin]],true,false,false,true)
        previous=w.pin
      })
      return true
    }
    return false
  }

  // Compress the plane to port positions and tracks just outside cards.
  // Cost depends on the number of cards, never on the distance of a drag.
  function planner(boxes,ends,stems){
    const X=new Set(),Y=new Set()
    const limits=boxes.map(b=>({
      left:lane(b.left,-1),right:lane(b.right,1),top:lane(b.top,-1),bottom:lane(b.bottom,1)
    }))
    for(const b of limits){
      for(const d of [0,pitch,2*pitch]){
        X.add(b.left-d);X.add(b.right+d)
        Y.add(b.top-d);Y.add(b.bottom+d)
      }
    }
    for(const p of ends)Y.add(p.y)
    const xs=[...X].sort((a,b)=>a-b),ys=[...Y].sort((a,b)=>a-b)
    const col=new Map(xs.map((v,i)=>[v,i])),row=new Map(ys.map((v,i)=>[v,i]))
    const w=xs.length,size=w*ys.length
    const walls=new Uint8Array(size),used=new Uint8Array(size)
    // At a grid vertex bit 1 is the edge to its right, bit 2 the edge below.
    for(const b of limits){
      const l=col.get(b.left),r=col.get(b.right)
      const t=row.get(b.top),u=row.get(b.bottom)
      for(let y=t;y<=u;y++)for(let x=l;x<=r;x++){
        const n=y*w+x
        if(x<r&&y>t&&y<u)walls[n]|=1
        if(y<u&&x>l&&x<r)walls[n]|=2
      }
    }
    for(const {points} of stems){
      for(let k=1;k<points.length;k++){
        const [x,a]=points[k-1],[X,b]=points[k]
        if(x!==X||!col.has(x))continue
        for(let j=0;j<ys.length-1;j++)
          if(ys[j]<Math.max(a,b)&&ys[j+1]>Math.min(a,b))used[j*w+col.get(x)]|=2
      }
    }
    const cost=new Float64Array(size*2),parent=new Int32Array(size*2)
    // A* tracks arrival direction: entering a turn costs two corner radii.
    // Crossing a wire is cheap, following an occupied track costs its length.
    // Overlapping cards can enclose a port, so minimize the buried portion
    // before shortening any exposed detour, without moving the cards.
    const span=xs.at(-1)-xs[0]+ys.at(-1)-ys[0]
    const entry=p=>row.get(p.y)*w+col.get(lane(p.x,p.dir))
    return (a,b)=>{
      const start=entry(a),goal=entry(b),queue=[]
      const gx=xs[goal%w],gy=ys[Math.floor(goal/w)]
      cost.fill(Infinity)
      cost[start*2]=0
      parent[start*2]=-1
      push(queue,[0,start*2,0])
      while(queue.length){
        const [,state,d]=pop(queue)
        if(cost[state]!==d)continue
        const n=state>>1,axis=state&1,i=n%w,j=Math.floor(n/w)
        if(n===goal){
          const result=[[b.x,b.y]]
          let k=state
          while(k!==-1){
            const v=k>>1
            result.push([xs[v%w],ys[Math.floor(v/w)]])
            const prev=parent[k]
            if(prev!==-1)used[Math.min(prev>>1,v)]|=1<<(k&1)
            k=prev
          }
          result.push([a.x,a.y])
          return result.reverse()
        }
        function visit(v,dir,x,y,length){
          const code=v*2+dir,edge=Math.min(n,v),bit=1<<dir
          let next=d+length+(axis!==dir?2*radius:0)
          if(walls[edge]&bit)next+=length*span
          if(used[edge]&bit)next+=length*4
          if(v===goal&&dir)next+=2*radius
          if(next>=cost[code])return
          cost[code]=next;parent[code]=state
          push(queue,[next+Math.abs(gx-x)+Math.abs(gy-y),code,next])
        }
        if(i+1<w)visit(n+1,0,xs[i+1],ys[j],xs[i+1]-xs[i])
        if(i)visit(n-1,0,xs[i-1],ys[j],xs[i]-xs[i-1])
        if(n+w<size)visit(n+w,1,xs[i],ys[j+1],ys[j+1]-ys[j])
        if(j)visit(n-w,1,xs[i],ys[j-1],ys[j]-ys[j-1])
      }
      throw Error('画板两端之间没有可用轨道')
    }
  }

  // Binary min-heap for the open set, ordered by cost plus Manhattan distance.
  function push(q,item){
    let i=q.length
    while(i){
      const p=(i-1)>>1
      if(q[p][0]<=item[0])break
      q[i]=q[p];i=p
    }
    q[i]=item
  }
  function pop(q){
    const top=q[0],last=q.pop()
    if(q.length){
      let i=0
      while(i*2+1<q.length){
        let child=i*2+1
        if(child+1<q.length&&q[child+1][0]<q[child][0])child++
        if(q[child][0]>=last[0])break
        q[i]=q[child];i=child
      }
      q[i]=last
    }
    return top
  }

  function simplify(points){
    const line=[]
    for(const p of points){
      const a=line.at(-2),b=line.at(-1)
      if(b&&distance(b,p)===0)continue
      if(a&&((a[0]===b[0]&&p[0]===b[0])||(a[1]===b[1]&&p[1]===b[1])))line.pop()
      line.push(p)
    }
    return line
  }
  function rounded(points){
    let d='M'+points[0].join(' ')
    for(let i=1;i<points.length-1;i++){
      const p=points[i],a=points[i-1],b=points[i+1]
      const r=Math.min(radius,distance(a,p)/2,distance(b,p)/2)
      const near=q=>p.map((x,j)=>x+Math.sign(q[j]-x)*r).join(' ')
      d+=' L'+near(a)+' Q'+p.join(' ')+' '+near(b)
    }
    return d+' L'+points.at(-1).join(' ')
  }

  // Links use the card's visible id, not its display label. Shared work
  // can have several authors, each with their own route into the same card.
  function route(boxes,graph){
    const nodes=new Map(boxes.map(box=>[box.id,box]))
    const lines=[],groups=new Map(),edges=[],ports=new Map(),trunks=[],branchPins=new Set()
    function add(source,targets,vertices,work,dashed=false,start=true,end=true){
      const points=simplify(vertices)
      // Two ports coincide when a work starts leaving its author's edge.
      // They still move independently, even before the first gap opens.
      if(points.length===1)points.push(vertices.at(-1))
      lines.push({source,targets,points,work,dashed,start,end,d:rounded(points)})
      if(!start&&end){
        const dir=points.at(-1)[0]===nodes.get(targets[0]).left?-1:1
        branchPins.add(dir+':'+targets[0])
      }
    }
    function port(box,dir,peer){
      const id=dir+':'+box.id
      if(!ports.has(id))ports.set(id,[])
      const point={x:side(box,dir),y:box.pin,dir,peer:peer.pin}
      ports.get(id).push(point)
      return point
    }
    function queue(a,b,dashed,work){
      const dir=b.right<=a.left?-1:1
      const face=a.right<=b.left?-1:1
      edges.push({a:port(a,dir,b),b:port(b,face,a),source:a.id,target:b.id,dashed,work})
    }
    for(const [source,target,dashed] of graph){
      const a=nodes.get(source),b=nodes.get(target)
      if(!a||!b||a===b)continue
      const work=target.startsWith('work:')
      const center=(a.left+a.right)/2
      if(work&&b.left+clearance<center&&center<b.right-clearance&&(b.top>=a.bottom||b.bottom<=a.top)){
        const id=(b.top>=a.bottom?'below:':'above:')+source
        if(!groups.has(id))groups.set(id,{owner:a,works:[]})
        groups.get(id).works.push(b)
      }else queue(a,b,dashed,work)
    }
    for(const {owner,works} of groups.values())
      if(!stem(owner,works,boxes,trunks,add))for(const w of works)queue(owner,w,false,true)
    if(!edges.length)return lines

    // Ports in the same order as the far ends avoid crossing at the plug.
    for(const [key,entries] of ports){
      entries.sort((a,b)=>a.peer-b.peer)
      const middle=branchPins.has(key)?Math.ceil(entries.length/2):(entries.length-1)/2
      const step=Math.min(pitch,28/Math.max(1,middle))
      entries.forEach((point,i)=>{
        // Reserve the centre pin when a local branch already ends here.
        const slot=i+(branchPins.has(key)&&i>=middle?1:0)
        point.y+=(slot-middle)*step
      })
    }
    const path=planner(boxes,Array.from(ports.values()).flat(),lines)
    edges.sort((a,b)=>Number(a.work)-Number(b.work))
    for(const e of edges)add(e.source,[e.target],path(e.a,e.b),e.work,e.dashed)
    return lines
  }
  // During a drag only the segment at the moving plug stretches. The
  // rest of the diagram stays still until the pointer is released.
  route.stretch=function(points,start,dx,dy){
    const path=start?points.slice():points.slice().reverse()
    const [[x,y],[u,v]]=path
    path[0]=[x+dx,y+dy]
    if(path.length===2){
      const mid=(x===u?y+dy+v:x+dx+u)/2
      if(x===u)path.splice(1,0,[x+dx,mid],[u,mid])
      else path.splice(1,0,[mid,y+dy],[mid,v])
    }else path[1]=x===u?[x+dx,v]:[u,y+dy]
    return rounded(simplify(start?path:path.reverse()))
  }
  if(typeof module==='object')module.exports=route
  else window.Paoe.paths=route
})()
