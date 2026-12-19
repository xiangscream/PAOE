// Original monochrome pixel portraits. No user images are embedded in the plugin.
export function avatar(id){
 const mark=Array.from(id).reduce((n,c)=>n*31+c.charCodeAt(0),0)%4
 const accent=['M8 6V3h2v3M7 2h4v1H7','M5 6V4h7v2H5M8 3h3v1H8','M3 9h5v3H3M10 9h5v3h-5','M1 9h2v5H1M15 9h2v5h-2'][mark]
 const svg='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 18" shape-rendering="crispEdges"><path d="M2 13V9h1V5h1v1h2v1h6V6h2V5h1v4h1v4h-2v-1H4v1Z" stroke="black" stroke-width=".8" fill="white"/><path d="M5 9h1v2H5M12 9h1v2h-1M8 10h2v1H8M3 14h12v1H3M5 13h1v1H5M9 13h1v1H9M12 13h1v1h-1"/><path d="'+accent+'" stroke="black" fill="none" stroke-width=".8"/></svg>'
 return 'data:image/svg+xml,'+encodeURIComponent(svg)
}
