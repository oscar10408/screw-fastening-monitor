/* Zoom into a machine: NG per screw position.
 * Loaded after scene.js and dashboard.js (uses esc, n0, dayLabel, localDate,
 * FIXED_TIME from dashboard.js and SCENE_CENTERS from scene.js).
 *
 * Tap a machine (or its card) on the Line Status scene -> openInside(pc_key).
 * The surrounding panels move into the inside layout while the scene flies
 * into the machine; then the board with every screw position fades in.
 * Data: /api/screw_map?pc=PC1 (same production-day window as the cards).
 * Board positions come from SCREW_MAP in app.py; the board is drawn here so
 * every machine looks the same. No external libraries.
 */
const INSIDE_MINUTES=5;                 // back to the line view by itself after this long without a tap
const ZOOM_MS=820;                      // fly-in time before the inside view fades in
const BAND_COLORS=['#34f5c5','#a6e36b','#ffd84d','#ff9a3d','#ff4d6d'];
const NO_DATA_COLOR='#5d7487';
const IN={open:false,busy:false,key:null,data:null,sel:null,metric:'rate',saved:null,idle:null,req:0};

function _el(id){return document.getElementById(id)}
function _px(v){return `${Math.round(v)}px`}
function _rect(node){return {l:node.offsetLeft,t:node.offsetTop,w:node.offsetWidth,h:node.offsetHeight}}
function _setRect(node,r){node.style.left=_px(r.l);node.style.top=_px(r.t);node.style.width=_px(r.w);node.style.height=_px(r.h)}
function _clearRect(node){['left','top','width','height'].forEach(k=>node.style[k]='');node.classList.remove('morph')}
function _reduced(){return window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches}

function bandColor(v,bands){
  if(v==null)return NO_DATA_COLOR;
  const i=bands.findIndex(b=>v<b);
  return BAND_COLORS[i<0?bands.length:i]||BAND_COLORS[BAND_COLORS.length-1];
}
function bandLabels(bands){
  const f=v=>String(+v);
  return bands.map((b,i)=>i===0?`<${f(b)}%`:`${f(bands[i-1])}–${f(b)}%`).concat(`≥${f(bands[bands.length-1])}%`);
}
function fmtRate(v){return v==null?'—':`${Number(v).toFixed(1)}%`}

/* ---------------- open / close (the choreography) ---------------- */
function openInside(key){
  if(IN.open||IN.busy)return;
  const tv=_el('tv'), scene=tv.querySelector('.scene'), right=tv.querySelector('.right'), stage=_el('stage');
  IN.key=key;IN.data=null;IN.sel=null;IN.busy=true;
  fetchInside();
  renderInside();                               // header + "loading" while flying in

  const r0={scene:_rect(scene),right:_rect(right),stageLeft:parseFloat(getComputedStyle(stage).left)||0};
  IN.saved=r0;
  const padL=r0.scene.l-(_el('tv').querySelector('.left').offsetWidth+18);   // = tv padding
  const padR=tv.offsetWidth-(r0.right.l+r0.right.w);
  const sideW=440, gap=18;
  const T={
    right:{l:tv.offsetWidth-padR-sideW,t:r0.right.t,w:sideW,h:r0.right.h},
    scene:{l:padL,t:r0.scene.t,w:tv.offsetWidth-padR-sideW-gap-padL,h:r0.right.t+r0.right.h-r0.scene.t},
  };
  const c=(window.SCENE_CENTERS||{})[key]||[530,300];

  if(_reduced()){showInside();IN.busy=false;return}

  // freeze the two panels where they are, then move them
  scene.classList.add('morph');right.classList.add('morph');
  _setRect(scene,r0.scene);_setRect(right,r0.right);
  stage.classList.add('zoomer');
  stage.style.transformOrigin=`${c[0]}px ${c[1]}px`;
  void tv.offsetWidth;                          // commit the start positions
  tv.classList.add('zoom');
  _setRect(scene,T.scene);_setRect(right,T.right);
  stage.style.left=_px(r0.stageLeft+(r0.scene.l-T.scene.l));   // the scene stays put while its panel grows
  stage.style.transform='scale(7)';
  setTimeout(()=>{stage.style.opacity='0';showInside();IN.busy=false},ZOOM_MS);
}

function showInside(){
  IN.open=true;
  const box=_el('inside');
  box.classList.add('on');box.setAttribute('aria-hidden','false');
  renderInside();
  touchInside();
}

function closeInside(instant){
  if(!IN.open&&!IN.busy)return;
  clearTimeout(IN.idle);
  const tv=_el('tv'), scene=tv.querySelector('.scene'), right=tv.querySelector('.right'), stage=_el('stage'), box=_el('inside');
  box.classList.remove('on');box.setAttribute('aria-hidden','true');
  IN.open=false;
  const reset=()=>{
    tv.classList.remove('zoom');
    _clearRect(scene);_clearRect(right);
    stage.classList.remove('zoomer');
    ['left','transform','transformOrigin','opacity'].forEach(k=>stage.style[k]='');
    IN.busy=false;IN.key=null;
  };
  if(instant||_reduced()||!IN.saved){
    tv.classList.add('noanim');reset();void tv.offsetWidth;tv.classList.remove('noanim');return;
  }
  IN.busy=true;
  const r0=IN.saved;
  setTimeout(()=>{                               // inside fades out first, then everything flies back
    stage.style.opacity='1';
    tv.classList.remove('zoom');
    _setRect(scene,r0.scene);_setRect(right,r0.right);
    stage.style.left=_px(r0.stageLeft);
    stage.style.transform='scale(1)';
    setTimeout(reset,880);
  },280);
}

function touchInside(){
  clearTimeout(IN.idle);
  if(IN.open)IN.idle=setTimeout(()=>closeInside(),INSIDE_MINUTES*60000);
}
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&IN.open)closeInside()});
document.addEventListener('pointerdown',e=>{if(IN.open&&e.target.closest&&e.target.closest('#inside'))touchInside()});
window.addEventListener('resize',()=>{if(IN.open)renderInside()});

/* ---------------- data ---------------- */
async function fetchInside(){
  const key=IN.key;if(!key)return;
  const req=++IN.req;
  let q=`pc=${encodeURIComponent(key)}&date=${encodeURIComponent(localDate())}`;
  if(typeof FIXED_TIME!=='undefined'&&FIXED_TIME)q+=`&time=${encodeURIComponent(FIXED_TIME)}`;
  try{
    const r=await fetch(`/api/screw_map?${q}`,{cache:'no-store'});
    const d=await r.json();
    if(req!==IN.req||key!==IN.key)return;       // a newer request or another machine
    if(!r.ok||d.error)throw new Error(d.error||'Load failed');
    IN.data=d;IN.err=null;
  }catch(e){
    if(req!==IN.req)return;
    console.error(e);IN.err=String(e.message||e);
  }
  if(IN.open||IN.busy)renderInside();
}
// called by dashboard.js after every Line Status refresh (every 30 s)
function refreshInside(){if(IN.open)fetchInside()}
function setInsideMetric(m){IN.metric=m;_el('inRate').classList.toggle('on',m==='rate');_el('inCount').classList.toggle('on',m==='count');renderInside()}
function pickScrew(i){IN.sel=Number(i);renderInside()}

/* ---------------- drawing ---------------- */
// The server board, 765 x 634 units, the same for every station.
// stage "socket": bare CPU sockets (Screw1/2); "heatsink": heat sinks on (Cobots).
function boardSvg(stageKind){
  const ln='rgba(79,216,255,.38)', dim='rgba(79,216,255,.16)', fill='rgba(79,216,255,.05)';
  const ns='vector-effect="non-scaling-stroke"';
  const R=(x,y,w,h,rx,f,s,sw)=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}" fill="${f}" stroke="${s}" stroke-width="${sw||1}" ${ns}/>`;
  const C=(x,y,r,f,s)=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${f}" stroke="${s}" stroke-width="1" ${ns}/>`;
  let g='';
  g+=R(0,0,765,634,14,'url(#pcbGrid)','rgba(79,216,255,.5)',1.5);
  [[14,14],[751,14],[14,620],[751,620]].forEach(([x,y])=>g+=C(x,y,6,'#08141f',ln));
  // memory slots: left, middle, right banks
  const slots=(x0,n)=>{for(let i=0;i<n;i++)g+=R(x0+i*12,170,7,250,2,fill,dim)};
  slots(20,5);slots(300,14);slots(688,5);
  // connectors above each socket (with the centre tab) and below
  [80,463].forEach(x=>{
    g+=R(x,138,219,16,3,'#0d2434',ln);
    for(let k=6;k<214;k+=7)g+=`<line x1="${x+k}" y1="141" x2="${x+k}" y2="151" stroke="${dim}" ${ns}/>`;
    g+=R(x+104,118,12,20,2,'#0d2434',ln);
  });
  [151,537].forEach(x=>{g+=R(x,426,77,16,3,'#0d2434',ln);for(let k=6;k<74;k+=7)g+=`<line x1="${x+k}" y1="429" x2="${x+k}" y2="439" stroke="${dim}" ${ns}/>`});
  // rear connector block (top right) and expansion slots along the bottom
  g+=R(575,8,98,39,4,'#0d2434',ln);
  for(let k=8;k<94;k+=8)g+=`<line x1="${575+k}" y1="12" x2="${575+k}" y2="43" stroke="${dim}" ${ns}/>`;
  [40,72,104,628,660,692].forEach(x=>g+=R(x,470,14,120,3,fill,dim));
  g+=R(300,470,70,44,4,'rgba(79,216,255,.08)',dim);
  g+=R(410,480,46,46,4,'rgba(79,216,255,.08)',dim);
  g+=C(318,563,15,'#08141f',ln);                 // board standoff (S1-13)
  if(stageKind==='heatsink'){
    // fin bar across the back, heat pipes, two heat sinks with their label plates
    g+=R(16,92,733,52,6,'#0f2536','rgba(159,183,201,.45)');
    for(let k=10;k<728;k+=9)g+=`<line x1="${16+k}" y1="96" x2="${16+k}" y2="140" stroke="rgba(159,183,201,.18)" ${ns}/>`;
    [0,386].forEach(dx=>{
      for(let p=0;p<4;p++){const x=dx+158+p*16;g+=`<path d="M${x} 186 C ${x} 160, ${x+6} 150, ${x+6} 140" fill="none" stroke="rgba(159,183,201,.5)" stroke-width="3" ${ns}/>`}
      g+=R(dx+88,180,203,222,12,'#13293c','rgba(159,183,201,.6)',1.5);
      g+=R(dx+122,232,135,150,6,'rgba(230,246,255,.06)','rgba(230,246,255,.22)');
      [[108,248],[108,338],[271,248],[271,338]].forEach(([x,y])=>g+=C(dx+x,y,4,'#08141f','rgba(159,183,201,.5)'));
    });
  }else{
    [0,386].forEach(dx=>{
      g+=R(dx+93,188,193,206,8,fill,'rgba(79,216,255,.6)',1.5);
      g+=R(dx+113,212,153,160,6,'#08141f',ln);
      g+=R(dx+128,226,123,132,4,'none',dim);
      [[103,291],[276,291]].forEach(([x,y])=>g+=C(dx+x,y,4,'#08141f',ln));
    });
  }
  return `<defs><pattern id="pcbGrid" width="20" height="20" patternUnits="userSpaceOnUse"><rect width="20" height="20" fill="#0b1f2e"/><path d="M20 0H0V20" fill="none" stroke="rgba(79,216,255,.05)"/></pattern></defs>${g}`;
}

function renderInside(){
  const d=IN.data, box=_el('inside');
  if(!box)return;
  const name=d?d.machine:((latestData&&latestData.production&&(latestData.production.stations.find(s=>s.pc_key===IN.key)||{}).machine)||IN.key||'');
  _el('inTitle').innerHTML=`Inside ${esc(name)}<small id="inSub"></small>`;
  const stage=_el('inStage'), side=_el('inSide');
  if(!d){
    _el('inWindow').textContent='';_el('inLegend').innerHTML='';
    stage.innerHTML=`<div class="in-empty">${IN.err?`Could not load the screw map<br><small>${esc(IN.err)}</small>`:'Loading screw positions…'}</div>`;
    side.innerHTML='';
    return;
  }
  const bands=d.bands||[1,3,5,10];
  const screws=d.screws.map(s=>({...s,c:bandColor(s.ng_rate,bands)}));
  const T=d.totals||{};
  _el('inSub').textContent=T.tightens?`${screws.length} screw positions · ${n0(T.ng)} NG of ${n0(T.tightens)} tightens`:'No tightening yet this production day';
  _el('inWindow').textContent=`Production day ${dayLabel(d.window.production_day)} · ${d.window.label} · same as Line status`;
  _el('inLegend').innerHTML=`NG rate ${bandLabels(bands).map((t,i)=>`<div><i style="background:${BAND_COLORS[i]}"></i>${esc(t)}</div>`).join('')}`;

  if(IN.sel==null||!screws.some(s=>s.index===IN.sel)){
    const ranked=screws.filter(s=>s.ng_rate!=null).sort((a,b)=>b.ng_rate-a.ng_rate||b.ng-a.ng);
    IN.sel=(ranked[0]||screws[0]||{}).index;
  }
  const sel=screws.find(s=>s.index===IN.sel)||screws[0];

  // board area: below the gantry, the machine's part of the board fitted in
  const W=stage.clientWidth, H=stage.clientHeight, TOP=78, PAD=24;
  const [vx,vy,vw,vh]=d.view;
  const k=Math.min((W-2*PAD)/vw,(H-TOP-PAD)/vh);
  const ox=(W-vw*k)/2-vx*k, oy=TOP+(H-TOP-PAD-vh*k)/2-vy*k;
  const sx=x=>ox+x*k, sy=y=>oy+y*k;
  const svg=`<svg width="${W}" height="${H}" viewBox="${(-ox/k).toFixed(2)} ${(-oy/k).toFixed(2)} ${(W/k).toFixed(2)} ${(H/k).toFixed(2)}" aria-hidden="true">${boardSvg(d.stage)}</svg>`;

  // driver heads on the gantry, above the middle of the screws each driver tightens
  const byDrv={};
  screws.forEach(s=>{if(!s.driver)return;(byDrv[s.driver]=byDrv[s.driver]||[]).push(s)});
  // (a Cobot has one robot arm instead of a gantry with several drivers)
  const arm=d.kind==='cobot';
  const hs=Object.entries(byDrv).map(([id,list])=>({id,
    x:list.reduce((a,s)=>a+sx(s.x),0)/list.length,
    lab:arm?`${d.machine} arm`:(list[0].driver_label||`Driver ${id}`).replace(/\s*\(.*\)/,'')}))
    .sort((a,b)=>a.x-b.x);
  const GAP=110;                                 // keep the head labels apart
  hs.forEach((h,i)=>{h.x=Math.max(70,Math.min(W-70,h.x));if(i&&h.x-hs[i-1].x<GAP)h.x=hs[i-1].x+GAP});
  for(let i=hs.length-2;i>=0;i--)if(hs[i+1].x-hs[i].x<GAP)hs[i].x=hs[i+1].x-GAP;
  const heads=hs.map(h=>`<div class="dh ${sel&&sel.driver===h.id?'on':''}" style="left:${_px(h.x)}"><i></i><span>${esc(h.lab)}</span></div>`).join('');
  let zone='';
  if(sel&&sel.driver&&byDrv[sel.driver]&&Object.keys(byDrv).length>1){
    const L=byDrv[sel.driver];
    const xs=L.map(s=>sx(s.x)), ys=L.map(s=>sy(s.y));
    const l=Math.min(...xs)-44, t=Math.min(...ys)-44, r=Math.max(...xs)+44, b=Math.max(...ys)+44;
    zone=`<div class="dz" style="left:${_px(l)};top:${_px(t)};width:${_px(r-l)};height:${_px(b-t)}"></div>`;
  }
  const hotAt=bands[2]!=null?bands[2]:5;
  const marks=screws.map(s=>{
    const side=s.side||(s.x<(vx+vw/2)?'l':'r');
    const val=IN.metric==='rate'?fmtRate(s.ng_rate):`${n0(s.ng)} NG`;
    const sub=s.tightens?(IN.metric==='rate'?`${n0(s.ng)} / ${n0(s.tightens)}`:fmtRate(s.ng_rate)):'no tightening';
    const cls=['sm',side,s.index===IN.sel?'sel':'',s.ng_rate!=null&&s.ng_rate>=hotAt?'hot':''].join(' ');
    return `<button class="${cls}" style="left:${_px(sx(s.x))};top:${_px(sy(s.y))};--c:${s.c}" onclick="pickScrew(${s.index})" aria-label="${esc(s.label)}, NG rate ${fmtRate(s.ng_rate)}">
<span class="dot"></span><span class="lab"><b>${esc(s.label)}</b><span class="v">${val}</span><em>${sub}</em></span></button>`;
  }).join('');
  stage.innerHTML=svg+(arm?'':`<div class="gantry"></div>`)+heads+zone+marks
    +(T.tightens?'':`<div class="in-empty" style="top:auto;bottom:18px;transform:translateX(-50%)">No tightening at ${esc(d.machine)} yet this production day</div>`);

  side.innerHTML=sel?sidePanel(sel,screws,d,bands):'';
}

function sidePanel(s,screws,d,bands){
  const T=d.totals||{};
  const reasons=s.reasons||[];
  const rmax=Math.max(1,...reasons.map(r=>r.count));
  const reasonHtml=reasons.length
    ?reasons.slice(0,5).map(r=>`<div class="ss-r"><span>${esc(r.reason)}</span><div><i style="width:${(r.count/rmax*100).toFixed(0)}%;background:${s.c}"></i></div><span>${n0(r.count)}</span></div>`).join('')
    :`<div class="ss-note">${s.tightens?'No NG at this position.':'No tightening at this position yet.'}</div>`;
  const hv=s.hourly.map(h=>h.ng_rate);
  const hmax=Math.max(bands[bands.length-1]||10,...hv.filter(v=>v!=null));
  const bars=s.hourly.map((h,i)=>{
    const v=h.ng_rate;
    const tip=`${d.hours[i]}  ${v==null?(h.tightens?`${h.ng} NG of ${h.tightens} (too few for a rate)`:'no tightening'):`${v.toFixed(1)}% (${h.ng} of ${h.tightens})`}`;
    return `<i title="${esc(tip)}" style="height:${v==null?2:Math.max(3,v/hmax*80).toFixed(0)}px;background:${v==null?'rgba(127,152,173,.3)':bandColor(v,bands)}"></i>`;
  }).join('');
  const hrs=d.hours||[];
  const ranked=screws.slice().sort((a,b)=>(b.ng_rate??-1)-(a.ng_rate??-1)||b.ng-a.ng);
  const top=Math.max(0.1,...screws.map(x=>x.ng_rate||0));
  const list=ranked.map(x=>`<button class="${x.index===s.index?'on':''}" onclick="pickScrew(${x.index})"><i style="background:${x.c}"></i><span>${esc(x.label)}</span><u><s style="width:${((x.ng_rate||0)/top*100).toFixed(0)}%;background:${x.c}"></s></u><b style="color:${x.c}">${fmtRate(x.ng_rate)}</b></button>`).join('');
  const um=(d.unmapped||[]).filter(u=>u.tightens>0);
  return `<div class="ss-h"><h2>${esc(s.label)}</h2><b style="color:${s.c}">${fmtRate(s.ng_rate)}</b></div>
<div class="ss-sub"><span>${n0(s.ng)} NG of ${n0(s.tightens)} tightens</span><span>${s.share_of_ng!=null&&T.ng?`${s.share_of_ng}% of ${esc(d.machine)} NG`:''}</span></div>
<div><h3>NG reasons</h3>${reasonHtml}</div>
<div><h3>NG rate by hour, this production day</h3><div class="ss-hours">${bars}</div>
<div class="ss-hl"><span>${esc(hrs[0]||'')}</span><span>${esc(hrs[Math.floor((hrs.length-1)/2)]||'')}</span><span>${esc(hrs[hrs.length-1]||'')}</span></div></div>
<div class="ss-meta"><span>Avg torque <b>${s.avg_torque==null?'—':s.avg_torque}</b></span><span>${s.driver_label?`Tightened by <b>${esc(s.driver_label.replace(/\s*\(.*\)/,''))}</b>`:''}</span></div>
<div class="ss-list"><h3>All screws, worst first</h3>${list}</div>
${um.length?`<div class="ss-note">Also tightened today but not on the drawing: ${um.map(u=>`${esc(u.label)} (${n0(u.tightens)})`).join(', ')}. Add it to SCREW_MAP in app.py.</div>`:''}`;
}
