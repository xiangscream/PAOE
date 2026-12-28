// Identity is derived from the stable workstation number, never roster order.
// The front view and keyboard use the same tilt in all four paw states.
(function(){
'use strict'
const coats=['#fffef9','#fff5da','#f1f3fe','#fff9ed','#f5f8ff','#fff0de','#fbe9ed','#e1f2ed','#faebcd','#eee5fb']
// Large and tiny grids for the chick, star, heart, antenna, crown and mushroom.
// The final flag moves a clip toward the right ear.
const badges=[
  [['..xxx..','.xhhhx.','xxhxhx.','xhhhhhx','.xhhxx.','..xx...'],['.xx.','xhxx','xhhx','.xx.'],false],
  [['...x...','..xhx..','xxhhhxx','.xhhhx.','.xhxhx.','.xx.xx.'],['..x..','xxhxx','.xhx.','.x.x.'],true],
  [['.xx.xx.','xhhxhhx','xwhhhhx','.xhhhx.','..xhx..','...x...'],['.x.x.','xhhhx','.xhx.','..x..'],false],
  [['..xxx..','..xhx..','..xxx..','...x...','...x...','...x...'],['xxx','xhx','xxx','.x.','.x.'],false],
  [['x..x..x','xxxxxax','xhhhhhx','xwhhhwx','.xxxxx.'],['x.x.x','xhhhx','.xxx.'],false],
  [['..xxx..','.xhhwx.','xwhhhhx','xxxxxxx','..xwx..','..xxx..'],['.xxx.','xhwhx','xxxxx','..w..'],true]
]
function pixelCat(number,detail='card'){
  const full=detail==='card',mini=detail==='tiny'
  const W=full?40:mini?16:24,H=full?48:W
  // Keep the art director's beret and the operator's headset by swapping
  // slots, without taking another member's combination.
  const index=({30:31,31:30,75:80,80:75}[number]||number)-1
  const id=index%12,row=Math.floor(index/12)
  // Each motif has 100 (palette, coat) pairs. First six are the approved set.
  const tint=(id+3*row)%10,coat=(id+row+Math.floor(row/10))%10
  const face=id===4?4:[0,1,2,3,0,5][(id+row)%6]
  const keys=(id+row)%6
  const [s1,s2,kc,dk,hi]=[
    ['#9acc89','#41886b','#d0eecc','#6d9e83','#ffb977'],
    ['#ffbb68','#d97e41','#fff1c4','#d69455','#fc9769'],
    ['#69677b','#403e51','#9fbed0','#6a8097','#75e2cc'],
    ['#f9b166','#716168','#fee4de','#bd7581','#ed8286'],
    ['#b4c7d8','#7c97b9','#dde1fd','#8491bc','#fbcf6f'],
    ['#e86854','#aa423a','#fff0cf','#d1a475','#ec6952'],
    ['#b9a1e9','#73609b','#f8edf9','#a88cc4','#c899ee'],
    ['#6db8cc','#3b7389','#d6f2f7','#61a4bc','#ffca62'],
    ['#e79caf','#a85874','#ffecdb','#d995a2','#ed7399'],
    ['#c9986a','#875541','#feebbe','#b78457','#87c7b8']
  ][tint]
  const ink='#2b2529',paper=number>6?coats[coat]:id===1?'#fff5da':id===4?'#f5f8ff':'#fffef9',shade=coat===1?'#f2d6a7':'#e5e1df',cheek='#fcaba3'

  // The individual grids have independent, integer feature placement. No filtered bitmap.
  let pixels=new Map(),out=''
  function put(x,y,c){if(x>=0&&y>=0&&x<W&&y<H)pixels.set(y*W+x,c)}
  function rect(x,y,w,h,c){for(let j=y;j<y+h;j++)for(let i=x;i<x+w;i++)put(i,j,c)}
  function stamp(x,y,lines,colors={}){
    const palette={x:ink,w:paper,g:shade,c:cheek,a:s1,b:s2,k:kc,t:dk,h:hi,...colors}
    lines.forEach((row,j)=>[...row].forEach((s,i)=>{if(palette[s])put(x+i,y+j,palette[s])}))
  }
  function layer(cls='',rim=false){
    const paths=new Map()
    if(rim){
      const around=new Set()
      for(const p of pixels.keys()){
        const x=p%W,y=Math.floor(p/W)
        for(const n of [x>0?p-1:p,x<W-1?p+1:p,y>0?p-W:p,y<H-1?p+W:p])if(!pixels.has(n))around.add(n)
      }
      for(const p of around)pixels.set(p,'var(--paoe-pixel-rim,none)')
    }
    for(let y=0;y<H;y++){
      let x=0
      while(x<W){
        const start=x,c=pixels.get(y*W+x++)
        if(!c)continue
        while(x<W&&pixels.get(y*W+x)===c)x++
        const w=x-start
        paths.set(c,(paths.get(c)||'')+'M'+start+' '+y+'h'+w+'v1h-'+w+'Z')
      }
    }
    out+='<g class="'+cls+'">'+[...paths.entries()].map(([c,d])=>'<path fill="'+c+'" d="'+d+'"/>').join('')+'</g>'
    pixels.clear()
  }
  function silhouette(start,rows,edge){
    const spans=new Set()
    rows.forEach((line,k)=>{
      let y=start+k
      for(let i=0;i<line.length;i+=2)for(let x=line[i];x<=line[i+1];x++)if(y<=edge(x))spans.add(y*W+x)
    })
    for(const n of spans){
      let x=n%W,y=Math.floor(n/W),a=Math.round(x*40/W),b=Math.round(y*40/W)
      const border= [1,-1,W,-W].some(d=>!spans.has(n+d))
      let fill=paper
      if(y===edge(x)-1||!spans.has(n+2))fill=shade
      if(coat===1 && b<=Math.min(17,12+Math.floor(a/6)+Math.floor(Math.abs(a-19)/3)))fill=s1
      if(coat===2 && ((a<15&&b<19-Math.floor(a/3))||(a>26&&b<Math.floor(a/3)+6)))fill=s1
      if(coat===3 && a<18 && b<20-Math.floor(a/3))fill=s1
      if(coat===3 && a>25 && b<Math.round(a*.4)+5)fill=s2
      if(coat===4 && (b<Math.min(19,13+Math.floor(Math.abs(a-20)/2))||a>34||a<6))fill=s1
      if(coat===5 && a>24 && b<Math.floor(a/3)+8)fill=number===6?'#c7a17b':s1
      if(coat===6 && a<12 && b<18)fill=s1
      if(coat===7 && (a<8||a>31))fill=s1
      if(coat===8 && b<12+Math.floor(a/6))fill=s1
      if(coat===9 && (a>24||a<15) && b<15)fill=s1
      // Ear tips are visible even when a hat covers the forehead.
      if(number>6 && coat===0 && a<14 && b<13)fill=s2
      put(x,y,border?ink:fill)
    }
  }
  // These motifs have their own tiny stamps. Their dark outline is a
  // single grid cell even on the smaller portraits.
  function badge(){
    if(id<6)return
    const [large,small,left]=badges[id-6]
    const glyph=mini?small:large
    const scale=full?2:1
    const x=Math.floor(W/2)-Math.floor(glyph[0].length*scale/2)+(left?Math.floor(W/5):0)
    const y=(full?12:mini?6:7)-scale*glyph.length
    const rows=full?glyph.flatMap(line=>{
      const wide=[...line].map(c=>c+c).join('')
      return [wide,wide]
    }):glyph
    stamp(x,y,rows)
  }
  if(full){
    const surface=x=>28+Math.floor((x+1)/6)
    silhouette(6,[
      [11,12],[10,13],[10,14],[9,15,31,32],[9,16,30,33],
      [8,22,29,33],[8,27,28,34],[8,34],[7,34],[6,34],[5,34],[5,35],[4,35],
      [4,36],[3,36],[3,36],[3,37],[2,37],[2,37],[2,37],[2,37],[2,37],[2,37],
      [2,37],[2,37],[2,37],[2,37],[2,37],[2,37]
    ],surface)
    if(id===0)stamp(15,1,['........xxx','xxx...xxaax','xaaxx.xaabx','xbaaxxabxx.','.xxbxbxx...','...xxx.....','....x......','....x......','....x......','....x......'])
    if(id===1)stamp(16,11,['x......','b..xx..','b..b..x','...b..b','......b'])
    if(id===2){
      stamp(5,2,['........xxxxxxx','.....xxxhhhhhhhxxx','....xhhhxxxxxxxhhhxx','...xhhxx.......xxxhhx','..xhxx............xhhx','.xhx...............xhx','.xhx................xhx','xhx..................xhx','xhx..................xhx','hx....................xhx'])
      stamp(2,11,['..xhx','..xhx','.xhx.','.xhx.','.xhx.','xhx..','xhx..'])
      stamp(32,11,['xhx..','xhx..','.xhx.','.xhx.','..xhx','..xhx','..xhx','...xhx','...xhx'])
      stamp(0,17,['..xxx.','.xhhxx','xhhhtx','xhhhtx','xhhhtx','xhhhtx','xhhttx','.xttx.','..xx..'])
      stamp(33,20,['.xxxx','xhhhtx','xhhhttx','xhhhttx','xhhhttx','xhhhttx','xhhhttx','.xtttx.','..xxx..'])
    }
    if(id===3)stamp(25,5,['.xxx...xx','xhhhxxxhhx','xchhhxhhhx','xhhxkkxhx.','.xhxkkxhx.','.xxhxxhx..','...x..x...'])
    if(id===5)stamp(4,1,['........x','.......xx','....xxxxxxx','..xxaaaaaaaxxx','.xaaaaaaaaaaaaxx','xaaaaaaaaaaaaaaax','xaaaaaaaaaaaaaaaax','xaaaaabbbbbbbbaaaax','.xxxxxaaaaaaaabbxxx','..xbbbbbbbbbbbaax','..xxxxxxxxxxxxbbx','..............xxx'])
    badge()
    if(id!==4){rect(8,22,4,1,cheek);rect(25,24,4,1,cheek)}
    if(face===1||face===5)stamp(9,18,['.xx.','x..x'])
    else rect(10,18,2,3,ink)
    if(face===1)stamp(24,20,['.xx.','x..x'])
    else if(face===3)stamp(24,19,['..xx','xx..','..xx'])
    else rect(25,20,2,3,ink)
    if(face===1)stamp(15,21,['xxxxxx','xccccx','.xccx.','..xx..'])
    else if(face===2)stamp(16,22,['x..x','.xx.'])
    else if(id===4){
      const lens=['..xxxx..','.x....x.','x......x','x......x','x......x','x......x','.x....x.','..xxxx..']
      stamp(7,15,lens);stamp(22,17,lens);stamp(14,19,['xxxx.....','....xxxxx'])
      stamp(16,22,['x..x','.xx.'])
    }else stamp(15,21,['x..x..x','.xx.xx.'])
    for(let x=0;x<W;x++)put(x,surface(x),ink)
    // Draw whole caps, one step down per column, with every row shifted
    // two pixels toward the foreground. This keeps diagonals out of the keys.
    // Fill complete vertical slices, including the front lip at both corners.
    for(let x=3;x<=39;x++){
      const top=x<9?30+Math.floor((8-x)*1.5):30+Math.floor((x-9)/5)
      const bottom=x>33?46-Math.ceil((x-33)*1.5):41+Math.floor((x-4)/5)
      rect(x,top,1,bottom-top+1,ink)
      if(x>3&&x<34)put(x,40+Math.floor((x-4)/5),dk)
    }
    const longKeys=[[1,3],[2,4],[1,2],[2,3],[1,4],[1,3]][keys]
    const keyLights=[[0,5],[3,11],[1,2,3],[4,6],[0,6],[0,5,7]][keys]
    for(let row=0;row<3;row++){
      for(let col=0;col<6;col++){
        let x=9+5*col-2*row,y=31+col+3*row
        const space=row===2&&col>=longKeys[0]&&col<=longKeys[1]
        rect(x,y,4,2,space||keyLights.includes(row*6+col)?hi:kc)
        if(space&&col>longKeys[0])rect(x-1,y-1,1,2,hi)
        if(row===2)rect(x,y+2,4,1,dk)
      }
    }
    if(keys===2||keys===5)rect(26,37,1,2,kc)
    if(keys===1||keys===3)rect(11,34,1,2,kc)
    layer('bongo-desk',true)
    for(const [side,x,y] of [['left',5,25],['right',26,28]]){
      stamp(x,y,['..xxxx..','.xwwwwx.','xwwwwwwx','xwwwwwwx','xwwwwwwx','xgwwwwgx','.xgxxgx.','..xxxx..'])
      layer('paw tap-'+side)
    }
    stamp(1,31,['xx','..x','...','xx.'],{x:'var(--paoe-pixel-impact,#4e4038)'})
    layer('bongo-right')
    stamp(35,34,['..xx','.x..','....','..xx'],{x:'var(--paoe-pixel-impact,#4e4038)'})
    layer('bongo-left')
  }else if(!mini){
    silhouette(3,[
      [6,6],[5,7],[5,8,19,19],[4,12,18,20],[4,20],[3,20],[3,20],[2,20],
      [2,21],[2,21],[1,21],[1,22],[1,22],[1,22],[1,22],[1,22],[1,22],[1,22],[1,22]
    ],x=>17+Math.floor(x/6))
    if(id===0)stamp(9,0,['.....xx','xx..xax','xaxxax.','.xxxx..','...x...','...x...'])
    if(id===1)stamp(10,6,['b.b.b','..b.b'])
    if(id===2){
      stamp(0,1,['.......xxxxxxxx','.....xxhhhhhhhhxx','...xxhxxxxxxxxxhhxx','..xhxx.........xxhhx','.xhx.............xxhx','.xx................xhx','.x..................xx','.x...................x'])
      stamp(0,9,['.x...................x','.x...................x','xxx..................x','xhx.................xxx','xhx.................xhx','xtx.................xhx','xxx.................xtx','....................xxx'])
    }
    if(id===3)stamp(14,2,['xxx..xx','xhhxxhhx','xhhxxhx.','.xx..xx.'])
    if(id===5)stamp(3,0,['.....xx','..xxxxxx','.xaaaaaaxx','xaaaaaaaaax','xaaaaaaaaax','.xbbbbbbbx.','..xxxxxxx..'])
    badge()
    if(face===1||face===5)stamp(5,10,['.x.','x.x'])
    else rect(6,10,2,2,ink)
    if(face===1)stamp(14,12,['.x.','x.x'])
    else if(face===3)stamp(15,11,['.xx','x..','.xx'])
    else rect(15,12,2,2,ink)
    if(id===4){
      stamp(3,8,['..xxx..','.x...x.','x.....x','x.....x','.x...x.','..xxx..'])
      stamp(12,10,['..xxx..','.x...x.','x.....x','x.....x','.x...x.','..xxx..'])
      stamp(10,11,['xx.','..x'])
    }else{rect(4,13,3,1,cheek);rect(15,15,3,1,cheek)}
    if(face===1)stamp(9,13,['xxxx','xccx','.xx.'])
    else if(face===2||face===4)stamp(9,14,['x..x','.xx.'])
    else stamp(8,13,['x.x.x','.x.x.'])
    const toes=['.xxx.','xwwwx','xgwgx','.xxx.']
    stamp(3,16,toes);stamp(15,18,toes)
    layer('face',true)
  }else{
    silhouette(3,[[4,4],[3,5,12,12],[3,13],[2,13],[2,13],[1,14],[1,14],[1,14],[1,14],[1,14],[1,14]],x=>11+Math.floor(x/7))
    if(id===0)stamp(5,0,['....xx','xx.xax','xaxbxx','.xxx..','..x...','..x...'])
    if(id===1)stamp(5,5,['b.b.b'])
    if(id===2)stamp(0,1,['....xxxxxxx','..xx.......xx','.x...........x','.x............x','x.............x','x..............x','ht............th','ht............th','xt............tx'])
    if(id===3)stamp(9,1,['xx.xx','xhxhx','xx.xx'])
    if(id===5)stamp(2,0,['...xxx','.xxaaaxx','xaaaaaaax','xbbbbbbbx','.xxxxxxx'])
    badge()
    if(face===1||face===5)stamp(3,6,['.x.','x.x'])
    else rect(4,7,1,2,ink)
    if(face===1)stamp(9,7,['.x.','x.x'])
    else if(face===3)stamp(10,7,['.xx','xx.'])
    else rect(10,8,1,2,ink)
    if(face===1)stamp(6,9,['xxx','.c.'])
    else stamp(6,9,['x.x','.x.'])
    if(id===4){stamp(2,5,['.bbb.','bwwwb','bwxwb','bwwwb','.bbb.']);stamp(9,6,['.bbb.','bwwwb','bwxwb','bwwwb','.bbb.']);stamp(7,7,['bb']);stamp(6,9,['xwx','.x.'])}
    stamp(2,10,['.xx.','xwwx','xwwx','.xx.']);stamp(9,11,['.xx.','xwwx','xwwx','.xx.'])
    layer('face',true)
  }
  return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 '+W+' '+H+
    '" shape-rendering="crispEdges" class="portrait pixel-'+detail+'">'+out+'</svg>'
}
if(typeof module==='object')module.exports=pixelCat
else window.Paoe.pixelCat=pixelCat
})()
