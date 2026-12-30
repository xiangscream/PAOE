(function(){
function keyboardCat(id) {
 const variant=Number(id.replace(/\D/g,''))%3;
 const base='#171717', paper='#fdfdfd', silver='#b4b4b4', shadow='#747474';
 let svg='<svg viewBox="0 0 48 48" shape-rendering="crispEdges" aria-hidden="true">';
 const path=(d,c=paper)=>svg+='<path fill="'+c+'" d="'+d+'"/>';
 const rect=(x,y,w,h,c=paper)=>svg+='<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" fill="'+c+'"/>';
 const mirror=fn=>{fn();svg+='<g transform="translate(48 0) scale(-1 1)">';fn();svg+='</g>'};
 // 左右耳与面颊
 mirror(()=>{
   path('M24 12H18V11H16V9H14V7H12V6H9V8H8V17H7V20H6V26H8V28H11V30H15V31H24Z');
   path('M10 10H11V11H13V13H14V14H10Z',silver);
   path('M6 23H8V25H10V27H14V28H18V29H24V31H15V30H11V28H8V26H6Z','#d4d4d4');
   path('M2 21H5V22H2ZM1 26H3V25H6V26H4V27H1Z',silver);
   rect(10,23,4,1,silver);
 });
 if(variant===0){
   rect(18,12,2,3,silver);rect(22,12,3,4,silver);rect(27,12,2,3,silver);
   mirror(()=>{
     path('M9 18H11V17H21V18H22V19H24V21H22V23H21V24H12V23H11V20H9Z',base);
     rect(13,19,7,4);rect(16,19,2,3,base);
   });
 }else{
   if(variant===2){
     path('M19 12H17V11H16V9H14V7H12V6H9V8H8V16H12V17H16V16H19V14H21V12Z',shadow);
     path('M10 9H11V11H13V13H10Z',paper);
     mirror(()=>{
       path('M24 2H17V3H14V4H12V6H16V5H18V4H24Z',silver);
       path('M9 9H6V11H5V14H4V17H3V23H4V24H7V16H6V14H7V12H9Z',base);
       path('M8 9H6V11H5V16H3V17H2V23H3V24H7V16H6V12H8Z',silver);
       rect(4,17,2,6);rect(3,18,1,4,shadow);
     });
   }else{
     path('M23 12V8H20V7H18V5H16V3H21V4H23V6H25V4H27V3H32V5H31V7H29V8H25V12Z');
     path('M23 8H21V7H19V6H22V7H23ZM25 8H28V7H30V6H27V7H25Z',silver);
     mirror(()=>{rect(9,16,4,1,silver);rect(8,18,3,1,silver)});
   }
   mirror(()=>{rect(15,18,3,4,base);rect(15,18,1,1)});
 }
 path('M22 22H26V23H25V25H27V24H28V26H25V25H23V26H20V24H21V25H23V23H22Z',base);
 // 身体和分行的键帽
 path('M13 30H35V32H38V37H10V32H13Z',silver);
 path('M16 29H32V31H29V33H19V31H16Z');
 path('M4 34H44V37H45V41H46V45H44V46H4V45H2V41H3V37H4Z',silver);
 path('M5 35H43V38H44V42H45V44H3V42H4V38H5Z',base);
 rect(4,44,40,1,shadow);
 for(let n=0;n<9;n++)rect(6+n*4,36,3,1);
 for(let n=0;n<10;n++)rect(5+n*4,38,2,2,'#dedede');
 for(const x of [4,9,14,30,35,40])rect(x,41,4,2);
 rect(19,41,10,2,silver);
 for(const [side,x] of [['l',11],['r',28]]){
   svg+='<g class="paw '+side+'" transform-origin="center"><g transform="translate('+x+' 31)">';
   path('M0 2H2V0H7V1H9V6H0Z',base);
   path('M1 2H2V0H7V1H8V5H1Z');
   rect(3,3,1,2,silver);rect(6,3,1,2,silver);
   svg+='</g></g>';
 }
 return svg+'</svg>';
}
if(typeof module==='object')module.exports=keyboardCat
else window.Paoe.cat=keyboardCat
})()
