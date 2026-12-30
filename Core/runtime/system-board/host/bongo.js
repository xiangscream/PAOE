// The two local paw states follow the Bongo Cat key map. Only a focused
// portrait receives keystrokes. Screen left corresponds to the right hand.
(function(){
  'use strict'
  const keys={
    KeyF:'left-keys/KeyF',KeyS:'left-keys/KeyS',
    ArrowLeft:'right-keys/LeftArrow',ArrowUp:'right-keys/UpArrow',
    ArrowRight:'right-keys/RightArrow',ArrowDown:'right-keys/DownArrow',
  }
  function keyboard(frame,portrait){
    const doc=frame.ownerDocument
    const art=doc.createElement('div')
    art.className='bongo'
    frame.replaceChildren(art)
    art.append(portrait)
    const hands={left:portrait.querySelector('.bongo-left'),right:portrait.querySelector('.bongo-right')}
    // Match keyboard mode. Multiple held keys on one side show the
    // newest; releasing it reveals the previous key on that hand.
    const held=new Map()
    function draw(){
      for(const side of ['left','right']){
        const image=hands[side]
        const key=[...held.values()].findLast(name=>name.startsWith(side))
        image.toggleAttribute('hidden',!key)
        if(key&&image.dataset.key!==key){
          image.dataset.key=key
        }
      }
    }
    function down(id,code){
      if(held.has(id))return
      held.set(id,keys[code])
      draw()
    }
    function up(id){if(held.delete(id))draw()}
    draw()
    art.tabIndex=0
    art.setAttribute('role','button')
    art.setAttribute('aria-label',frame.dataset.staff+' 键盘猫，按住试敲，拖动移卡')
    art.title='点左右两侧试敲，拖动移卡。聚焦后可按 S 或方向键。'
    art.onkeydown=e=>{
      if(e.ctrlKey||e.altKey||e.metaKey)return
      const code=e.code==='Enter'?'KeyF':e.code==='Space'?'ArrowUp':e.code
      if(!Object.hasOwn(keys,code))return
      e.preventDefault()
      if(e.code!=='KeyF')e.stopPropagation()
      if(!e.repeat)down(e.code,code)
    }
    art.onkeyup=e=>up(e.code)
    art.onblur=()=>{held.clear();draw()}
    art.onpointerdown=e=>{
      if(e.button!==0)return
      const r=art.getBoundingClientRect()
      down(e.pointerId,e.clientX<r.left+r.width/2?'ArrowUp':'KeyF')
      // The stage captures the drag. Release on that same stage even
      // if the pointer leaves the portrait before it comes up.
      const stage=art.closest('.stage')
      function release(end){
        if(end.pointerId!==e.pointerId)return
        up(e.pointerId)
        for(const event of events)stage.removeEventListener(event,release)
      }
      const events=['pointerup','pointercancel','lostpointercapture']
      for(const event of events)stage.addEventListener(event,release)
    }
    return {down,up}
  }
  if(typeof module==='object')module.exports=keyboard
  else window.Paoe.keyboard=keyboard
})()
