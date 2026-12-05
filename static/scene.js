/* Line view: an oblique 3D drawing of the line, built as one SVG.
 * Stations come from the API (production.stations, in line order), so adding
 * or removing a machine in app.py needs no change here.
 * No external libraries (the line network is offline).
 */
const SCENE={W:1060,H:600,S:7.7,OX:150,OY:362,AX:9*Math.PI/180,AY:52*Math.PI/180,YK:0.55};

function iso(x,y,z=0){
  const s=SCENE;
  return [s.OX+(x*Math.cos(s.AX)-y*s.YK*Math.cos(s.AY))*s.S,
          s.OY+(x*Math.sin(s.AX)+y*s.YK*Math.sin(s.AY))*s.S-z*s.S];
}
function _pts(p){return p.map(([a,b])=>`${a.toFixed(1)},${b.toFixed(1)}`).join(' ')}
function _poly(p,fill,stroke='none',sw=1){return `<polygon points="${_pts(p)}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`}
function _box(x,y,z,dx,dy,dz,top,left,right,edge='rgba(79,216,255,.55)',sw=1){
  const p=(a,b,c)=>iso(a,b,c);
  const t=[p(x,y,z+dz),p(x+dx,y,z+dz),p(x+dx,y+dy,z+dz),p(x,y+dy,z+dz)];
  const l=[p(x,y+dy,z),p(x+dx,y+dy,z),p(x+dx,y+dy,z+dz),p(x,y+dy,z+dz)];
  const r=[p(x+dx,y,z),p(x+dx,y+dy,z),p(x+dx,y+dy,z+dz),p(x+dx,y,z+dz)];
  return _poly(l,left,edge,sw)+_poly(r,right,edge,sw)+_poly(t,top,edge,sw);
}
function _line(a,b,stroke,w,extra=''){return `<line x1="${a[0].toFixed(1)}" y1="${a[1].toFixed(1)}" x2="${b[0].toFixed(1)}" y2="${b[1].toFixed(1)}" stroke="${stroke}" stroke-width="${w}" ${extra}/>`}

/* stations: [{key,name,kind:'screw'|'cobot'|'six',color,level,hasData,tag:{status,value,sub}}]
 * running: true when the output station tightened a screw in the last few minutes
 * (the belt only moves while the line runs). */
function renderScene(stage,stations,running){
  const n=stations.length;
  // stations 22 units apart, centred on the conveyor (5 stations fill it)
  const step=n>1?Math.min(n<=3?27:22,88/(n-1)):0;
  const x0=50-step*(n-1)/2-7;
  const out=[];
  // floor grid and glow
  for(let i=-10;i<=120;i+=5)out.push(_line(iso(i,-20),iso(i,40),'rgba(79,216,255,.07)',1));
  for(let j=-20;j<=40;j+=5)out.push(_line(iso(-10,j),iso(120,j),'rgba(79,216,255,.07)',1));
  const c=iso(55,10);
  out.push(`<ellipse cx="${c[0].toFixed(0)}" cy="${c[1].toFixed(0)}" rx="520" ry="150" fill="url(#floorGlow)"/>`);
  // conveyor
  out.push(_box(-6,6,0,118,8,3.2,'#132a3c','#0d1f2e','#0b1926'));
  const belt=[iso(-6,6,3.2),iso(112,6,3.2),iso(112,14,3.2),iso(-6,14,3.2)];
  let chev='';
  for(let k=-8;k<116;k+=4){
    const a=iso(k,7.2,3.25),b=iso(k+1.6,10,3.25),d=iso(k,12.8,3.25);
    chev+=`<polyline points="${_pts([a,b,d])}" fill="none" stroke="rgba(79,216,255,.24)" stroke-width="1.4"/>`;
  }
  const o=iso(0,0,0),p4=iso(4,0,0);
  out.push(`<g clip-path="url(#beltClip)"><g class="belt ${running?'moving':''}" style="--bx:${(p4[0]-o[0]).toFixed(2)}px;--by:${(p4[1]-o[1]).toFixed(2)}px">${chev}</g></g>`);
  // boards between stations
  for(let i=0;i<n;i++){
    const bx=x0+i*step+12.5;
    if(bx>108)continue;
    out.push(_box(bx,7.6,3.2,5,4.8,0.5,'#1f8a5b','#156443','#12573a','rgba(52,245,197,.6)'));
    for(const [u,v] of [[1.2,8.6],[3.4,10.6]]){const a=iso(bx+u,v,3.75);out.push(`<circle cx="${a[0].toFixed(1)}" cy="${a[1].toFixed(1)}" r="1.8" fill="#c9fff0"/>`)}
  }
  const anchors=[], hits=[];
  stations.forEach((st,i)=>{
    // Six Screws is a wider and deeper machine than a screw gantry; keep it centred on the same spot
    const wide=st.kind==='six';
    // the wide machine also sits a little further right so it does not crowd its neighbour
    const dx=wide?26:14, dy=wide?22:20, x=x0+i*step-(dx-14)/2+(wide?6:0), y=wide?-1:0, col=st.color;
    const dim=st.hasData?1:.55;
    out.push(`<g opacity="${dim}">`);
    out.push(_box(x-1,y-1,0,dx+2,dy+2,0.8,'#0f2333','#0a1824','#0a1622','rgba(79,216,255,.25)'));
    let topZ;
    if(st.kind==='six'){
      // Six Screws: a wide, tall gantry enclosure (6 drivers in a row), fixture with
      // the left and right heat sinks visible through the front window
      const H=17.5;
      out.push(_box(x+2,y+9,0.8,dx-4,10,1.4,'#1d3a50','#152c3d','#122636'));
      out.push(_box(x+3.5,y+10.5,2.2,8,7,1.1,'#3a5d78','#2a465c','#243d50','rgba(255,255,255,.25)'));
      out.push(_box(x+dx-11.5,y+10.5,2.2,8,7,1.1,'#3a5d78','#2a465c','#243d50','rgba(255,255,255,.25)'));
      for(const [px,py] of [[x,y],[x+dx-2.4,y],[x,y+dy-2.4],[x+dx-2.4,y+dy-2.4],[x+dx/2-1.2,y],[x+dx/2-1.2,y+dy-2.4]])
        out.push(_box(px,py,0.8,2.4,2.4,H,'#24425a','#18303f','#142837'));
      out.push(_box(x,y,H+0.8,dx,dy,3.2,'#2b5272','#1c3a52','#183247'));
      for(let k=0;k<6;k++){
        const sx=x+3+k*(dx-7.6)/5;
        out.push(_box(sx,y+9.2,10.5,1.6,1.6,H+0.8-10.5,'#9fb7c9','#6f8799','#5f7686','rgba(255,255,255,.2)'));
      }
      out.push(_poly([iso(x,y+dy,3.4),iso(x+dx,y+dy,3.4),iso(x+dx,y+dy,H+0.8),iso(x,y+dy,H+0.8)],'rgba(79,216,255,.06)','rgba(79,216,255,.35)',1));
      topZ=H+4;
    }else if(st.kind==='cobot'){
      const bx0=x+4,by0=y+1.5;
      out.push(_box(bx0,by0,0.8,5,5,4,'#2b5272','#1c3a52','#183247'));
      const j0=iso(bx0+2.5,by0+2.5,4.8),j1=iso(bx0+4.5,by0+4.5,15),j2=iso(x+7,y+10,10),tip=iso(x+7,y+10,6.2);
      for(const [a,b,w] of [[j0,j1,9],[j1,j2,7],[j2,tip,4]]){
        out.push(_line(a,b,'#7f9bb0',w,'stroke-linecap="round"'));
        out.push(_line(a,b,'#c7dbe8',Math.max(1,w-6),'stroke-linecap="round" opacity=".6"'));
      }
      for(const j of [j0,j1,j2])out.push(`<circle cx="${j[0].toFixed(1)}" cy="${j[1].toFixed(1)}" r="5.5" fill="#1c3a52" stroke="#4fd8ff" stroke-width="1.5"/>`);
      out.push(`<circle cx="${tip[0].toFixed(1)}" cy="${tip[1].toFixed(1)}" r="3" fill="${col}"/>`);
      topZ=16;
    }else{
      for(const [px,py] of [[x,y],[x+dx-2.2,y],[x,y+dy-2.2],[x+dx-2.2,y+dy-2.2]])
        out.push(_box(px,py,0.8,2.2,2.2,15,'#24425a','#18303f','#142837'));
      out.push(_box(x,y,15.8,dx,dy,2.6,'#2b5272','#1c3a52','#183247'));
      for(const sx of [x+4,x+9])out.push(_box(sx,y+8.4,9.5,1.6,1.6,6.3,'#9fb7c9','#6f8799','#5f7686','rgba(255,255,255,.2)'));
      out.push(_poly([iso(x,y+dy,3.6),iso(x+dx,y+dy,3.6),iso(x+dx,y+dy,15.8),iso(x,y+dy,15.8)],'rgba(79,216,255,.06)','rgba(79,216,255,.35)',1));
      topZ=18.4;
    }
    out.push('</g>');
    const [cx,cy]=iso(x+dx/2,y+dy/2,0.85);
    out.push(`<ellipse cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" rx="${wide?118:74}" ry="${wide?48:34}" fill="none" stroke="${col}" stroke-width="2" opacity=".55" style="filter:drop-shadow(0 0 6px ${col})"/>`);
    const [bx,by]=iso(x+dx/2,y+dy/2,topZ);
    // Cards float on one plane (same height above the floor). With more than
    // three stations every other card is lifted so neighbouring cards do not overlap.
    const tagZ=n<=3?30:(i%2===0?27.4:42.4);
    const [tx,ty]=iso(x+dx/2,y+dy/2,tagZ);
    out.push(`<linearGradient id="beam${i}" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="${col}" stop-opacity="0"/><stop offset="1" stop-color="${col}" stop-opacity=".95"/></linearGradient>`);
    out.push(_line([bx,by],[tx,ty],`url(#beam${i})`,3));
    out.push(`<circle cx="${tx.toFixed(1)}" cy="${ty.toFixed(1)}" r="6" fill="${col}" style="filter:drop-shadow(0 0 8px ${col})"/>`);
    if(st.level==='critical'){
      out.push(`<circle class="ping" cx="${tx.toFixed(1)}" cy="${ty.toFixed(1)}" r="14" fill="none" stroke="${col}" stroke-width="2"/>`);
      out.push(`<circle cx="${tx.toFixed(1)}" cy="${ty.toFixed(1)}" r="24" fill="none" stroke="${col}" stroke-width="1" opacity=".3"/>`);
    }
    anchors.push([st,tx,ty]);
    // where the zoom-in (screwmap.js) flies to: the middle of the machine body
    const [mx,my]=iso(x+dx/2,y+dy/2,topZ*0.45);
    hits.push({st,mx,my,fx:cx,fy:cy,rx:wide?118:74,ry:wide?48:34,top:by});
  });
  const svg=`<svg viewBox="0 0 ${SCENE.W} ${SCENE.H}" width="${SCENE.W}" height="${SCENE.H}" class="scene-svg">
<defs><radialGradient id="floorGlow"><stop offset="0" stop-color="rgba(79,216,255,.16)"/><stop offset="1" stop-color="rgba(79,216,255,0)"/></radialGradient>
<clipPath id="beltClip"><polygon points="${_pts(belt)}"/></clipPath></defs>${out.join('')}</svg>`;
  const tags=anchors.map(([st,tx,ty])=>`<div class="tag ${st.hasData?'':'nodata'} ${st.zoomable?'zoomable':''}" style="left:${(tx-84).toFixed(0)}px;top:${(ty-112).toFixed(0)}px;--c:${st.color}"${st.zoomable?` onclick="openInside('${esc(st.key)}')"`:''}>
<div class="tn">${esc(st.name)}<span>${esc(st.tag.status)}</span></div><div class="tp">${st.tag.value}</div><div class="ts">${st.tag.sub}</div></div>`).join('');
  // Machines with a screw map (SCREW_MAP in app.py) can be tapped to zoom in.
  // The hit area covers the machine body; hovering shows a ring and a hint.
  window.SCENE_CENTERS={};
  const zoom=hits.filter(h=>h.st.zoomable).map(h=>{
    window.SCENE_CENTERS[h.st.key]=[h.mx,h.my];
    const L=Math.min(h.fx-h.rx,h.mx-80), R=Math.max(h.fx+h.rx,h.mx+80);
    const T=h.top-10, B=h.fy+h.ry+44;
    return `<button class="mhit" style="left:${L.toFixed(0)}px;top:${T.toFixed(0)}px;width:${(R-L).toFixed(0)}px;height:${(B-T).toFixed(0)}px" onclick="openInside('${esc(h.st.key)}')" aria-label="Look inside ${esc(h.st.name)}">
<span class="ring" style="left:${(h.fx-h.rx-L).toFixed(0)}px;top:${(h.fy-h.ry-T).toFixed(0)}px;width:${2*h.rx}px;height:${2*h.ry}px"></span>
<span class="hint" style="left:${(h.fx-L).toFixed(0)}px;top:${(h.fy+h.ry+8-T).toFixed(0)}px">Tap to look inside</span></button>`;
  }).join('');
  stage.innerHTML=svg+zoom+tags;
}
