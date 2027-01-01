// Fixed vector glyphs, with text labels on all non-obvious actions.
(function(){
  const paths={
    library:'M3 4h4v16H3zm6 0h4v16H9zm6 1 4-1 3 15-4 1z',
    archive:'M3 4h18v5H3zM5 9v11h14V9M10 13h4',
    imageOff:'M3 3l18 18M7 4h13v13M4 7v13h13M4 17l5-5 3 3m2-6a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0',
    mark:'M3 3h13v4H3zm13 4h5v8h-5zM3 11h13v4H7v6H3z',
    board:'M3 4h7v6H3zM14 14h7v6h-7zM10 7h7v7M6 10v7h8',
    list:'M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1',
    cat:'M3 4h18v13H9l-6 4V4zm5 6h1m3 0h1m3 0h1',
    mint:'M18 10a6 6 0 0 0-12 0v4l-2 3h16l-2-3v-4M10 20h4M12 2v2',
    memory:'M3 5c4-2 6-2 9 0 3-2 5-2 9 0v15c-3-2-6-2-9 0-3-2-6-2-9 0zM12 5v15',
    search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6',
    panel:'M3 4h18v16H3zM9 4v16',
    folder:'M2 5h8l2 2h10v12H2zM2 10h20',
    grid:'M4 4h6v6H4zm10 0h6v6h-6zM4 14h6v6H4zm10 0h6v6h-6z',
    new:'M12 5v14M5 12h14',
    close:'M6 6l12 12M18 6 6 18',
    next:'M4 12h16m-7-7 7 7-7 7',
    arrow:'M6 18 18 6M7 6h11v11',
    down:'M6 9l6 6 6-6',
    up:'M6 15l6-6 6 6',
    copy:'M8 8h12v13H8zM4 16H3V3h12v1',
    back:'M20 12H4l7-7m-7 7 7 7',
    more:'M4 12h1m6 0h1m6 0h1',
    ok:'M4 12l5 5L20 6',
    person:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0zM4 20a8 6 0 0 1 16 0',
    people:'M13 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0zM2 20v-1a6 5 0 0 1 6-5h2a6 5 0 0 1 6 5v1M16 4a4 4 0 0 1 0 8m1 2a6 5 0 0 1 5 5v1',
    refresh:'M20 11a8 8 0 1 0-2 6M20 4v7h-7',
    fit:'M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5',
    skin:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 3v18M15 5v14M18 8v8',
    settings:'M3 7h10m4 0h4M3 17h4m4 0h10M13 4h4v6h-4zM7 14h4v6H7z',
    services:'M2 12h5l3-8 4 16 3-8h5',
    file:'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6m-6 4h5',
    edit:'M4 16 16 4l4 4L8 20H4zM13 7l4 4',
    comment:'M3 4h18v13H9l-6 4zM7 9h10m-10 4h6',
    review:'M4 4h16v16H4zM12 4v16',
    active:'M14 2 5 13h6l-1 9 9-12h-6z',
    waiting:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
    stop:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0zm3-6 12 12',
    power:'M12 2v10m5-7a9 9 0 1 1-10 0',
    flag:'M5 21V4h14l-3 5 3 5H5',
    minus:'M5 12h14',
  }
  function icons(doc,name){
    const ns='http://www.w3.org/2000/svg',svg=doc.createElementNS(ns,'svg')
    const path=doc.createElementNS(ns,'path')
    path.setAttribute('d',paths[name]||paths.grid)
    svg.setAttribute('viewBox','0 0 24 24')
    svg.setAttribute('fill',name==='mark'?'currentColor':'none')
    svg.setAttribute('stroke',name==='mark'?'none':'currentColor')
    svg.setAttribute('stroke-width','1.7')
    svg.setAttribute('stroke-linejoin','round')
    svg.setAttribute('stroke-linecap','round')
    svg.classList.add('icon')
    svg.setAttribute('aria-hidden','true')
    svg.append(path)
    return svg
  }
  if(typeof module==='object') module.exports=icons
  else window.Paoe.icons=icons
})()
