/* Line 3 monitor front-end (Screw1, Screw2, Cobot1-3).
 * Loaded by templates/line_display.html after static/scene.js.
 * No external libraries: charts are SVG or <canvas>, fonts are in static/fonts,
 * so the page works on the offline line network.
 *
 * URL options (review a past day or a replay):
 *   ?date=2026-11-03              that production day (07:00 -> 07:00 next day)
 *   ?date=2026-11-03&time=14:32   as the TV looked at 14:32
 *   &shift=2                      open on that shift
 */
const el={
  clockTime:document.getElementById('clockTime'),clockTime2:document.getElementById('clockTime2'),clockDate:document.getElementById('clockDate'),
  overallStatus:document.getElementById('overallStatus'),bitGrid:document.getElementById('bitGrid'),
  snapshotBanner:document.getElementById('snapshotBanner'),lastUpdated:document.getElementById('lastUpdated'),
  machinePicker:document.getElementById('machinePicker'),driverPicker:document.getElementById('driverPicker'),methodSelection:document.getElementById('methodSelection'),methodKpis:document.getElementById('methodKpis'),
  thresholdTable:document.getElementById('thresholdTable'),regressionNote:document.getElementById('regressionNote')
};
let latestData=null;
let selectedBitPc=null;
let selectedDriverId=null;

function esc(v){return String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')}
const _q=new URLSearchParams(location.search);
let FIXED_DATE=(()=>{const q=_q.get('date')||'';return /^\d{4}-\d{2}-\d{2}$/.test(q)?q:null})();
let FIXED_TIME=(()=>{const q=_q.get('time')||'';return FIXED_DATE&&/^\d{1,2}:\d{2}$/.test(q)?q:null})();
// Shift shown on the TV: the current one, unless a pill was clicked (or ?shift=).
// A past day without ?time= opens on Shift 1.
// A clicked shift is also kept in this browser for SHIFT_PICK_MINUTES, so it
// survives a page reload (e.g. a kiosk / AutoHotkey that reopens the page and
// does not allow ?shift= in the address). After that the TV returns to the
// current shift by itself.
const SHIFT_PICK_MINUTES=10;
const SHIFT_PICK_KEY='lineMonitor.shiftPick';
function savedShift(){
  try{
    const v=JSON.parse(localStorage.getItem(SHIFT_PICK_KEY)||'null');
    if(v&&v.no&&v.until>Date.now())return Number(v.no);
    localStorage.removeItem(SHIFT_PICK_KEY);
  }catch(_){}
  return null;
}
function saveShift(no){
  try{
    if(no)localStorage.setItem(SHIFT_PICK_KEY,JSON.stringify({no,until:Date.now()+SHIFT_PICK_MINUTES*60000}));
    else localStorage.removeItem(SHIFT_PICK_KEY);
  }catch(_){}
}
let chosenShift=(()=>{const q=_q.get('shift');if(/^[1-9]$/.test(q||''))return Number(q);if(FIXED_DATE)return FIXED_TIME?null:1;return savedShift()})();
function localDate(){if(FIXED_DATE)return FIXED_DATE;const n=new Date();return `${n.getFullYear()}-${String(n.getMonth()+1).padStart(2,'0')}-${String(n.getDate()).padStart(2,'0')}`}
function clamp(v){return Math.max(0,Math.min(100,Number(v||0)))}
function clock(){
  const n=new Date();
  const p=latestData&&latestData.production;
  // Review / replay: the TV clock shows the moment being viewed.
  const t=FIXED_DATE&&p?p.now.slice(11,16):n.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hour12:false});
  el.clockTime.textContent=t;
  el.clockTime2.textContent=n.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit'});
  el.clockDate.textContent=n.toLocaleDateString([],{weekday:'long',year:'numeric',month:'short',day:'numeric'});
}
function label(l){
  if(l==='normal')return 'Normal';
  if(l==='watch')return 'Watch';
  if(l==='attention')return 'Check';
  if(l==='critical')return 'Action';
  if(l==='idle')return 'Idle';
  return 'Offline';
}

/* ---------------- Line status (TV) ---------------- */
const LV={normal:'#34f5c5',watch:'#8f7dff',attention:'#ffb547',critical:'#ff4d6d',idle:'#5d7487',offline:'#5d7487'};
const TAG_STATUS={normal:'Normal',watch:'Watch',attention:'Check bit',critical:'Replace bit',idle:'No data today',offline:'Offline'};
const n0=v=>v==null?'—':Number(v).toLocaleString();
function mins(v){v=Math.round(Number(v||0));const h=Math.floor(v/60),m=v%60;return h?`${h} h ${String(m).padStart(2,'0')} min`:`${m} min`}
function dayLabel(iso){
  const p=String(iso).split('-');const d=new Date(+p[0],+p[1]-1,+p[2]);
  const ref=latestData&&latestData.production?new Date(latestData.production.now.slice(0,10)):new Date();
  // add the year when the date is more than ~10 months away
  const far=Math.abs(d-ref)>300*864e5;
  return d.toLocaleDateString('en-US',far?{month:'short',year:'numeric'}:{month:'short',day:'numeric'});
}
const OVERALL_TEXT={
  'ACTION REQUIRED':'Action required at a red station',
  'ENGINEERING CHECK REQUIRED':'Engineering check needed at an amber station',
  'ALL ACTIVE MACHINES NORMAL':'All running stations normal',
  'NO PRODUCTION DATA TODAY — SHOWING RECENT HISTORY':'No production yet today',
  'NO RECENT PRODUCTION DATA — WAITING FOR THE NEXT VALID JSON':'Waiting for production data',
  'LIVE DATA UNAVAILABLE — SHOWING LATEST SAVED DATA':'Live data unavailable, showing saved data'
};

function renderHeader(d,p){
  document.getElementById('pdLabel').textContent=p
    ?`Production day ${dayLabel(p.production_day)}, 07:00 to 07:00${FIXED_DATE?' · review':''}`
    :'Production day —';
  const sh=document.getElementById('shiftPills');
  const shownNo=p&&p.shift?p.shift.no:null;
  sh.innerHTML=p?p.shifts.map(s=>`<button class="${s.no===shownNo?'on':''} ${s.state}" onclick="pickShift(${s.no})" title="${s.state==='now'?'Current shift':s.state==='done'?'Finished':'Not started'}">${esc(s.name)} · ${esc(s.label)}</button>`).join(''):'';
  const machines=d.machines||[];
  const live=machines.filter(m=>m.live_connection_available!==false&&!m.is_snapshot).length;
  const sync=document.getElementById('sync');
  const t=(d.last_updated||'').slice(11,19);
  if(d.is_snapshot){sync.className='sync bad';sync.innerHTML=`<i></i><span>Live data unavailable · saved ${esc((d.snapshot_saved_at||'').slice(5,16))}</span>`}
  else{sync.className='sync'+(live<machines.length?' part':'');sync.innerHTML=`<i></i><span>${live} of ${machines.length} stations ${FIXED_DATE?'with data':'live'} · ${FIXED_DATE?'data as of '+esc(p?p.now.slice(11,16):''):esc(t)}</span>`}
  el.overallStatus.textContent=OVERALL_TEXT[d.overall_status]||d.overall_status||'';
  el.overallStatus.className=Number(d.action_required_count||0)>0?'alert':'';
}

function stationModels(d,p){
  const byPc={};(d.machines||[]).forEach(m=>byPc[m.pc_key]=m);
  const list=p?p.stations:(d.machines||[]).map(m=>({pc_key:m.pc_key,machine:m.machine,kind:'screw',source_state:'no_data'}));
  return list.map(s=>{
    const m=byPc[s.pc_key]||{};
    const off=s.source_state==='connection_error'||m.live_connection_available===false;
    const hasData=!off&&s.tightens>0;
    let level=off?'offline':(hasData?(m.level||'normal'):'idle');
    if(level==='idle'&&!off&&m.level&&m.level!=='idle')level=m.level;
    const tag={status:TAG_STATUS[level]||label(level),value:'—',sub:''};
    if(off){tag.sub='No connection to the machine'}
    else if(!hasData){tag.sub='No tightening this production day'}
    else{
      tag.value=`${Number(s.pass_rate).toFixed(1)}%`;
      tag.sub=`${n0(s.ng)} NG · ${n0(s.uph_60)} UPH${s.idle_minutes>=10&&p.shift&&p.shift.started&&!p.shift.done?` · idle ${s.idle_minutes} min`:''}`;
    }
    return {key:s.pc_key,name:s.machine,kind:s.kind,level,color:LV[level]||LV.idle,hasData,tag,ng_rate:s.ng_rate,zoomable:Boolean(s.screw_map)};
  });
}

function renderKpis(p){
  const L=p?p.line:null;
  const kPass=document.getElementById('kPass');
  if(!L||L.pass_rate==null){
    kPass.innerHTML=`<h3>Line pass rate</h3><div class="v">—</div><p>No tightening yet this production day.</p>`;
  }else{
    const dlt=L.delta_vs_prev;
    const dtx=dlt==null?'':`<b class="${dlt>=0?'up':'down'}">${dlt>=0?'▲':'▼'} ${Math.abs(dlt).toFixed(2)} vs yesterday</b>`;
    const pct=clamp(L.pass_rate), C=2*Math.PI*44;
    kPass.innerHTML=`<h3>Line pass rate${dtx}</h3>
      <div class="donut"><svg width="110" height="110" viewBox="0 0 110 110"><defs><linearGradient id="dg"><stop offset="0" stop-color="#4fd8ff"/><stop offset="1" stop-color="#34f5c5"/></linearGradient></defs>
      <circle cx="55" cy="55" r="44" fill="none" stroke="rgba(127,152,173,.18)" stroke-width="10"/>
      <circle cx="55" cy="55" r="44" fill="none" stroke="url(#dg)" stroke-width="10" stroke-linecap="round" stroke-dasharray="${(C*pct/100).toFixed(1)} ${C.toFixed(1)}" transform="rotate(-90 55 55)"/></svg>
      <div><div class="v">${Number(L.pass_rate).toFixed(1)}<small>%</small></div><p>${n0(L.ng)} NG of ${n0(L.tightens)} tightens</p></div></div>`;
  }
  const s=p?p.shift:null, kU=document.getElementById('kUph'), kR=document.getElementById('kRun');
  if(!s||!s.started){
    kU.innerHTML=`<h3>Throughput<b class="muted">target ${p?p.settings.uph_target:'—'} UPH</b></h3><div class="v">—</div><p>${s?esc(s.name)+' has not started.':''}</p>`;
    kR.innerHTML=`<h3>Running time</h3><div class="v">—</div>`;
    return;
  }
  const tgt=s.target_uph, a=s.actual_uph, r=s.run_rate;
  const aCol=a==null?'':(a>=tgt*.9?'var(--ok)':'var(--check)');
  let note='';
  if(a!=null&&r!=null){
    if(a>=tgt*.9)note='On target for this shift.';
    else if(r>=tgt*.9)note='Machines run close to target. The gap is time lost to stops.';
    else note=`Even while running the line makes ${Math.round(r)} an hour, below the target of ${tgt}.`;
  }
  kU.innerHTML=`<h3>Throughput ${s.done?'':'this shift'}<b class="muted">target ${tgt} UPH</b></h3>
    <div class="uph"><div><span>Actual</span><b style="color:${aCol}">${a==null?'—':Math.round(a)}</b><i>${a==null?'':Math.round(a/tgt*100)+'% of target'}</i></div>
    <div><span>Run rate</span><b style="color:var(--cyan)">${r==null?'—':Math.round(r)}</b><i>while running</i></div></div><p>${esc(note)}</p>`;
  const rp=s.running_pct;
  kR.innerHTML=`<h3>Running time<b class="muted">${esc(s.name)}${s.done?'':' so far'}</b></h3><div class="v">${rp==null?'—':Math.round(rp)}<small>%</small></div>
    <div class="runbar"><i style="width:${clamp(rp)}%"></i></div><p>${mins(s.running_minutes)} running of ${mins(s.planned_minutes)} planned, breaks excluded</p>`;
}

/* Bits: one list of every driver, most urgent first. */
function bitItems(d){
  const items=[];
  (d.machines||[]).forEach(m=>driverList(m.bit_health).forEach(b=>{
    if(m.live_connection_available===false)return;
    const sig=b.failure_signal||{};
    const lv=b.risk_level||'normal';
    const minConf=Number((b.alert_thresholds||{}).prediction_min_confidence||0);
    const trusted=Number(b.prediction_confidence||0)>=minConf;
    const sched=b.prediction_mode==='scheduled';
    const date=(sched||trusted)?b.predicted_replacement_date:null;
    let rank=9,tagTxt='',kind='ok';
    if(sig.failed){rank=0;tagTxt='Failed';kind='act'}
    else if(lv==='critical'){rank=1;tagTxt='Replace now';kind='act'}
    else if(lv==='attention'){rank=2;tagTxt='Check now';kind='check'}
    else if(lv==='watch'){rank=3;tagTxt=date?`${sched?'Planned':'Predicted'} ${dayLabel(date)}`:'Watch';kind='watch'}
    else if(date){rank=4;tagTxt=`${sched?'Planned':'Predicted'} ${dayLabel(date)}`;kind='ok'}
    const short=String(b.driver_label||('Driver '+b.driver_id)).replace(/\s*\(.*\)/,'');
    items.push({m,b,sig,lv,rank,tagTxt,kind,date,sched,trusted,name:`${m.machine} · ${short}`,positions:(String(b.driver_label).match(/\((.*)\)/)||[])[1]||''});
  }));
  items.sort((x,y)=>x.rank-y.rank||String(x.date||'9999').localeCompare(String(y.date||'9999')));
  return items;
}
const KC={act:'var(--act)',check:'var(--check)',watch:'var(--watch)',ok:'var(--ok)'};
function pmCard(it){
  const b=it.b,sig=it.sig;
  let text='',meter='';
  if(sig.failed){
    text=`${(sig.reasons||[]).join('/')} is ${sig.recent_rate}% over the last ${sig.recent_window} screws, against a normal ${sig.baseline_rate}%. Replace the bit now.`;
    meter=`<div class="meter" style="--w:${clamp(sig.recent_rate/sig.fail_limit*100)}%">${sig.recent_rate}%<i></i>limit ${sig.fail_limit}%</div>`;
  }else if(sig.short_term_alarm){
    text=`NG is ${sig.short_term_rate}% over the last ${sig.short_term_window} screws, at or above the ${sig.short_term_limit}% limit. Inspect the bit.`;
    meter=`<div class="meter" style="--w:100%">${sig.short_term_rate}%<i></i>limit ${sig.short_term_limit}%</div>`;
  }else if(it.sched&&b.replace_at_screws){
    const used=Number(b.running_count||0),tot=Number(b.replace_at_screws),left=Math.max(0,tot-used);
    text=left>0?`Replace at ${n0(tot)} screws. ${n0(used)} done${b.days_to_replacement!=null?`, about ${b.days_to_replacement} day${b.days_to_replacement==1?'':'s'} left at the current pace`:''}.`
               :`Past its planned life of ${n0(tot)} screws (${n0(used)} done). Replace at the next stop.`;
    meter=`<div class="meter" style="--w:${clamp(used/tot*100)}%">${Math.round(used/tot*100)}%<i></i>${left>0?n0(left)+' left':'due'}</div>`;
  }else if((b.alert_reasons||[]).length){
    text=b.alert_reasons[0];
    meter=b.estimated_bit_life!=null?`<div class="meter" style="--w:${clamp(b.prediction_confidence)}%">Confidence ${Number(b.prediction_confidence||0)}%<i></i></div>`:'';
  }else{
    text=`NG trend ${b.latest_smoothed_ng_rate==null?'—':Number(b.latest_smoothed_ng_rate).toFixed(2)+'%'}, replacement level ${b.prediction_threshold_ng_rate}%.`;
    meter=`<div class="meter" style="--w:${clamp(b.prediction_confidence)}%">Confidence ${Number(b.prediction_confidence||0)}%<i></i></div>`;
  }
  return `<div class="pm" style="--c:${KC[it.kind]}" onclick="openDriverMethod('${esc(it.m.pc_key)}','${esc(b.driver_id)}')"><div class="h"><b>${esc(it.name)}</b><span>${esc(it.tagTxt||'Normal')}</span></div>
    ${it.positions?`<div class="pos">${esc(it.positions)}</div>`:''}<p>${esc(text)}</p>${meter}</div>`;
}
function renderBits(d){
  const items=bitItems(d);
  const urgent=items.filter(x=>x.rank<=4);
  const shown=urgent.slice(0,4);
  document.getElementById('pmList').innerHTML=shown.length?shown.map(pmCard).join('')
    :`<div class="pm-empty">No bit needs attention. Every driver is below its watch level.</div>`;
  const rest=items.length-shown.length;
  document.getElementById('pmNote').innerHTML=`${rest>0?`${rest} other driver${rest>1?'s':''} <b>need${rest>1?'':'s'} nothing now</b>. `:''}After a bit change, tell the Automation Team so the prediction restarts from that moment.`;
  // left column: the next replacements by date
  const due=items.filter(x=>x.rank<=2||x.date).slice(0,4);
  const chip=x=>x.rank<=2?`<b style="background:${KC[x.kind]};color:${x.kind==='check'?'#1b1200':'#fff'}">Now</b>`
    :`<b class="${x.kind}">${dayLabel(x.date)}</b>`;
  document.getElementById('kBits').innerHTML=`<h3>Screw bits due</h3><div class="due">${due.length?due.map(x=>`<div>${chip(x)}<span>${esc(x.name)}${x.sched&&x.rank>2?' <em>planned</em>':''}</span></div>`).join(''):'<div><span class="muted">No replacement date yet</span></div>'}</div>`;
}

function renderProgress(p){
  const box=document.getElementById('progress');
  const s=p&&p.shift;
  if(!s){box.innerHTML='<h3>Shift progress</h3>';return}
  const pct=s.elapsed_ratio*100;
  const brk=s.breaks.map(b=>`<u style="left:${b.from*100}%;width:${(b.to-b.from)*100}%"></u>`).join('');
  const brl=s.breaks.map(b=>`<span class="mid" style="left:${(b.from+b.to)*50}%">break</span>`).join('');
  const end=s.label.split('–')[1];
  const diff=s.vs_target;
  const now=s.started&&!s.done?`<b style="left:${pct}%"></b>`:'';
  let foot='';
  if(!s.started)foot=`Starts at ${esc(s.label.split('–')[0])}. Target ${n0(s.target_shift)} boards.`;
  else if(s.done)foot=`Finished: ${n0(s.boards)} boards against a target of ${n0(s.target_shift)}.`;
  else if(s.actual_uph!=null)foot=`At this shift's pace (${Math.round(s.actual_uph)} UPH): about ${n0(s.projected_boards)} boards by ${esc(end)}, target ${n0(s.target_shift)}.`;
  box.innerHTML=`<h3>${esc(s.name)} progress<small>${esc(s.label.replace('–',' → '))}</small></h3>
    <div class="prog"><div class="track"><i style="width:${pct}%"></i>${brk}${now}</div>
    <div class="pl"><span>${esc(s.label.split('–')[0])}</span>${brl}<span style="right:0">${esc(end)}</span></div></div>
    <div class="pg"><div><b>${n0(s.boards)}</b><i>boards ${s.done?'':'so far'}</i></div><div><b>${n0(s.done?s.target_shift:s.target_by_now)}</b><i>target${s.done?'':' by now'}</i></div>
    <div><b style="color:${diff>=0?'var(--ok)':'var(--check)'}">${diff>=0?'+':'−'}${n0(Math.abs(s.done?s.boards-s.target_shift:diff))}</b><i>${(s.done?s.boards-s.target_shift:diff)>=0?'ahead':'behind'}</i></div></div>
    <div class="pfoot">${foot}</div>`;
}

function renderHourly(p,stations){
  const box=document.getElementById('hourly');
  const s=p&&p.shift;
  if(!s){box.innerHTML='<h3>Boards per hour</h3>';return}
  const H=s.hours, n=H.length, W=660, Y0=150, HMAX=118;
  const tgt=s.target_uph;
  const vmax=Math.max(tgt*1.12,...H.map(h=>h.boards||0))*1.1;
  const yv=v=>Y0-v/vmax*HMAX;
  const step=(W-150)/n, bw=Math.min(40,step*.62), x0=34;
  let g='';
  H.forEach((h,i)=>{
    const x=x0+i*step;
    const lab=`${h.hour}${h.break_minutes>=15?' break':''}`;
    if(h.boards!=null){
      g+=`<rect x="${x}" y="${yv(h.boards).toFixed(0)}" width="${bw}" height="${(Y0-yv(h.boards)).toFixed(0)}" rx="3" fill="url(#bar)" opacity="${h.state==='now'?.55:1}"/>`;
      g+=`<text x="${x+bw/2}" y="${(yv(h.boards)-6).toFixed(0)}" text-anchor="middle" class="bv">${h.boards}</text>`;
    }
    g+=`<text x="${x+bw/2}" y="${Y0+18}" text-anchor="middle" class="bl ${h.state==='now'?'now':''}">${h.state==='now'?h.hour+' now':lab}</text>`;
  });
  g+=`<line x1="${x0-6}" y1="${yv(tgt).toFixed(0)}" x2="${x0+n*step-step+bw+6}" y2="${yv(tgt).toFixed(0)}" stroke="rgba(230,246,255,.55)" stroke-width="1.4" stroke-dasharray="7 5"/>`;
  g+=`<text x="0" y="${(yv(tgt)+4).toFixed(0)}" class="bt">${tgt}</text>`;
  // NG % lines, one per station: grey when the station is normal, its status colour otherwise
  const byKey={};stations.forEach(st=>byKey[st.key]=st);
  const series=stations.map(st=>({st,vals:H.map(h=>h.ng&&h.ng[st.key]?h.ng[st.key].ng_rate:null)}));
  const allv=series.flatMap(x=>x.vals).filter(v=>v!=null);
  const nmax=Math.max(5,Math.ceil(Math.max(0,...allv)*1.15));
  const ny=v=>Y0-Math.min(v,nmax)/nmax*HMAX;
  const hot=st=>['watch','attention','critical'].includes(st.level);
  const lab=[];
  [...series.filter(x=>!hot(x.st)),...series.filter(x=>hot(x.st))].forEach(({st,vals})=>{
    const on=hot(st), c=on?st.color:'rgba(160,180,195,.45)';
    let seg=[],segs=[];
    vals.forEach((v,i)=>{if(v==null){if(seg.length)segs.push(seg);seg=[]}else seg.push([x0+i*step+bw/2,ny(v)])});
    if(seg.length)segs.push(seg);
    segs.forEach(sg=>{g+=sg.length>1?`<polyline points="${sg.map(p=>p.map(v=>v.toFixed(0)).join(',')).join(' ')}" fill="none" stroke="${c}" stroke-width="${on?2.6:1.4}" ${on?`style="filter:drop-shadow(0 0 4px ${c})"`:''}/>`:`<circle cx="${sg[0][0].toFixed(0)}" cy="${sg[0][1].toFixed(0)}" r="2" fill="${c}"/>`});
    if(on){
      vals.forEach((v,i)=>{if(v!=null)g+=`<circle cx="${(x0+i*step+bw/2).toFixed(0)}" cy="${ny(v).toFixed(0)}" r="3" fill="${c}"/>`});
      const li=vals.map((v,i)=>v==null?-1:i).filter(i=>i>=0).pop();
      if(li!=null&&li>=0)lab.push({x:x0+li*step+bw/2+10,y:ny(vals[li])+4,c,t:`${st.name} NG ${vals[li].toFixed(1)}%`});
    }
  });
  // labels: keep above the hour axis and 15 px apart, pushing upwards from the bottom
  lab.sort((a,b)=>b.y-a.y);
  let floor=Y0-4;
  lab.forEach(l=>{l.y=Math.min(l.y,floor);floor=l.y-15});
  lab.forEach(l=>{g+=`<text x="${Math.min(l.x,W-120).toFixed(0)}" y="${Math.max(12,l.y).toFixed(0)}" fill="${l.c}" class="nl">${esc(l.t)}</text>`});
  g+=`<text x="${W}" y="12" text-anchor="end" class="bt dim">NG scale 0–${nmax}%</text>`;
  box.innerHTML=`<h3>Boards per hour<small>dashed = target ${tgt} · lines = NG % per station, grey when normal</small></h3>
    <svg width="100%" height="172" viewBox="0 0 ${W} 172" preserveAspectRatio="xMinYMid meet"><defs><linearGradient id="bar" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#4fd8ff"/><stop offset="1" stop-color="rgba(79,216,255,.15)"/></linearGradient></defs>${g}</svg>`;
}

function renderLine(d){
  const p=d.production;
  renderHeader(d,p);
  const stations=stationModels(d,p);
  const out=p&&p.stations.find(s=>s.is_output);
  const running=Boolean(out&&out.idle_minutes!=null&&out.idle_minutes<(p.settings.stop_gap_min||10)&&p.shift&&p.shift.started&&!p.shift.done);
  renderScene(document.getElementById('stage'),stations,running);
  renderKpis(p);
  renderBits(d);
  renderProgress(p);
  renderHourly(p,stations);
  if(typeof refreshInside==='function')refreshInside();   // screwmap.js: keep an open machine view live
}
function pickShift(no){
  chosenShift=(latestData&&latestData.production&&latestData.production.current_shift_no===no&&!FIXED_DATE)?null:no;
  if(!FIXED_DATE)saveShift(chosenShift);
  load();
}


/* Review another moment without changing the address (kiosk / AutoHotkey).
 * Click the clock -> pick date and time -> Show. The TV then behaves as if
 * opened with ?date=...&time=..., and goes back to live after REVIEW_MINUTES. */
const REVIEW_MINUTES=10;
let reviewTimer=null;
function toggleTimePicker(){
  const p=document.getElementById('timePicker');
  p.hidden=!p.hidden;
  if(p.hidden)return;
  const now=latestData&&latestData.production?latestData.production.now:'';
  document.getElementById('tpDate').value=FIXED_DATE||localDate();
  document.getElementById('tpTime').value=FIXED_TIME||(now?now.slice(11,16):'');
}
function setReview(d,t){
  FIXED_DATE=d||null;
  FIXED_TIME=d&&t?t:null;
  chosenShift=FIXED_DATE&&!FIXED_TIME?1:null;   // whole day -> open on Shift 1
  document.querySelector('.tv-head').classList.toggle('review',!!FIXED_DATE);
  clearTimeout(reviewTimer);
  if(FIXED_DATE)reviewTimer=setTimeout(()=>setReview(null,null),REVIEW_MINUTES*60000);
  document.getElementById('timePicker').hidden=true;
  load();
}
function applyTimePicker(){
  const d=document.getElementById('tpDate').value, t=document.getElementById('tpTime').value;
  if(!/^\d{4}-\d{2}-\d{2}$/.test(d))return;
  setReview(d,/^\d{2}:\d{2}$/.test(t)?t:null);
}


/* Fit the 1920x1080 TV layout to any screen. */
function fitTv(){
  const tv=document.getElementById('tv');
  const k=Math.min(window.innerWidth/1920,window.innerHeight/1080);
  tv.style.transform=`scale(${k})`;
  tv.style.left=`${Math.max(0,(window.innerWidth-1920*k)/2)}px`;
  tv.style.top=`${Math.max(0,(window.innerHeight-1080*k)/2)}px`;
}

/* ---------------- Bit-life cards ---------------- */
function formatPredictionCount(v){
  if(v===null||v===undefined||Number.isNaN(Number(v)))return 'Collecting Data';
  return `${Number(v).toLocaleString()} Screws`;
}
function formatReplacementDate(v){
  if(!v)return 'Collecting Data';
  const parts=String(v).split('-');
  if(parts.length!==3)return esc(v);
  const d=new Date(Number(parts[0]),Number(parts[1])-1,Number(parts[2]));
  return d.toLocaleDateString([],{month:'short',day:'numeric',year:'numeric'});
}
// Install date + time of day when the bit change was recorded with one.
function installedText(d,full){
  const t=d.installed_time?` ${esc(d.installed_time)}`:'';
  return (full?formatReplacementDate(d.installed_date):shortDate(d.installed_date))+t;
}
function driverList(bundle){
  if(!bundle)return [];
  if(Array.isArray(bundle.drivers))return bundle.drivers;
  return bundle.running_count!==undefined?[bundle]:[];  // older saved snapshots
}
function shortDate(v){
  if(!v)return '—';
  const p=String(v).split('-');
  if(p.length!==3)return esc(v);
  return new Date(+p[0],+p[1]-1,+p[2]).toLocaleDateString([],{month:'short',day:'numeric'});
}
function fmtCount(v){return v==null?'—':Number(v).toLocaleString()}
function fmtPct(v){return v==null?'—':Number(v).toFixed(2)+'%'}
function bitCard(m){
  const bundle=m.bit_health;
  const drivers=driverList(bundle);
  const level=(bundle&&bundle.risk_level)||m.level||'normal';
  const status=(bundle&&bundle.synced_status)||label(level);
  if(!drivers.length){
    const msg=bundle&&bundle.history_complete===false
      ?'Machine data is unavailable, so driver history cannot be read right now.'
      :'Collecting screwdriver data…';
    return `<article class="machine-card bit-health-card ${esc(level)}"><div class="card-inner"><div class="card-head"><div><div class="machine-name">${esc(m.machine)} Bits</div></div><div class="status-chip ${esc(level)}">${esc(status)}</div></div><div class="data-window" style="margin-top:14px">${msg}</div></div></article>`;
  }
  // Each driver has its own replacement threshold (NG_THRESHOLDS in app.py).
  const limits=drivers.map(d=>Number(d.prediction_threshold_ng_rate)).filter(Number.isFinite);
  const lo=limits.length?Math.min(...limits):null,hi=limits.length?Math.max(...limits):null;
  const threshold=lo==null?'—':(lo===hi?`${lo.toFixed(1)}%`:`${lo.toFixed(1)}–${hi.toFixed(1)}% (per driver)`);
  const installed=[...new Set(drivers.map(d=>`${d.installed_date} ${d.installed_time||''}`))];
  const installedLine=installed.length===1
    ?`All bits installed ${installedText(drivers[0],true)}`
    :'Bit installed: '+drivers.map(d=>`${esc(d.driver_label)} ${installedText(d,false)}`).join(' · ');
  const rows=drivers.map(d=>{
    const lv=d.risk_level||'normal';
    // Life left / Replace are shown dimmed when the prediction is not yet
    // trusted enough to raise alerts (see BIT_PREDICTION_ALERT_MIN_CONFIDENCE).
    const minConf=Number((d.alert_thresholds||{}).prediction_min_confidence||0);
    const lowConf=d.estimated_bit_life!=null&&Number(d.prediction_confidence||0)<minConf;
    const pred=v=>lowConf?`<span style="opacity:.45" title="Low confidence: shown for reference, no alert">${v}</span>`:v;
    return `<tr class="driver-row ${esc(lv)}" data-pc="${esc(m.pc_key)}" data-drv="${esc(d.driver_id)}" onclick="openDriverMethod(this.dataset.pc,this.dataset.drv)">
      <td title="Watch ${esc(d.alert_thresholds?.watch_ng_rate??'—')}% · Replace ${esc(d.prediction_threshold_ng_rate??'—')}%"><span class="status-dot ${esc(lv)}"></span>${esc(d.driver_label||('Driver '+d.driver_id))}</td>
      <td>${fmtCount(d.running_count)}</td>
      <td>${d.current_sample_count?fmtPct(d.today_ng_rate):'—'}</td>
      <td>${fmtPct(d.latest_smoothed_ng_rate)}</td>
      <td>${pred(fmtCount(d.remaining_life))}</td>
      <td>${pred(shortDate(d.predicted_replacement_date))}</td>
      <td>${d.prediction_mode==='scheduled'?'<span title="Planned replacement at '+fmtCount(d.replace_at_screws)+' screws">Plan</span>':(d.estimated_bit_life==null?'—':Number(d.prediction_confidence||0)+'%')}</td>
    </tr>`;
  }).join('');
  const reasons=(bundle.alert_reasons||[]).length?`<div class="reason-box"><div class="reason-title">Why this status appears</div><ul class="reason-list">${bundle.alert_reasons.map(r=>`<li>${esc(r)}</li>`).join('')}</ul></div>`:'';
  return `<article class="machine-card bit-health-card ${esc(level)}"><div class="card-inner">
    <div class="card-head"><div><div class="machine-name">${esc(m.machine)} Bits</div>
      <div class="data-window">${drivers.length} screwdriver${drivers.length>1?'s':''} · Replacement threshold: ${threshold}</div></div>
      <div class="status-chip ${esc(level)}">${esc(status)}</div></div>
    <div class="driver-table-wrap"><table class="driver-table">
      <thead><tr><th>Driver</th><th>Count</th><th>${m.is_historical?'Day NG':'Today NG'}</th><th>Trend NG</th><th>Life left</th><th>Replace</th><th>Conf.</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    <div class="bit-meta">${installedLine} · Count = screws since bit install · Trend NG = 3-day smoothed · Plan = replace at a fixed screw count (Life left / Replace = until that count) · Dimmed life/replace = low-confidence prediction (no alert) · Tap a driver for details</div>
    <div class="bit-health-recommendation">Recommendation: ${esc(bundle.recommendation||'—')}</div>
    ${reasons}
  </div></article>`;
}

/* ---------------- Tabs ---------------- */
function switchView(viewId,btn){
  if(viewId!=='lineView'&&typeof closeInside==='function')closeInside(true);
  document.querySelectorAll('.view-panel').forEach(x=>x.classList.toggle('active',x.id===viewId));
  // every tab bar (TV header and page header) shows the same active tab
  document.querySelectorAll('.tabbtn[data-view]').forEach(x=>x.classList.toggle('active',x.dataset.view===viewId));
  document.body.classList.toggle('tv-mode',viewId==='lineView');
  if(viewId==='lineView')fitTv();
  window.scrollTo({top:0});
  if(viewId==='methodView')requestAnimationFrame(renderMethod);
  if(viewId==='engView')openEngineering();
}
function selectBitMachine(pcKey){
  selectedBitPc=pcKey;
  selectedDriverId=null;
  renderMethod();
}
function selectBitDriver(driverId){
  selectedDriverId=driverId;
  renderMethod();
}
function openDriverMethod(pcKey,driverId){
  selectedBitPc=pcKey;
  selectedDriverId=driverId;
  switchView('methodView',document.querySelector('.tabbtn[data-view="methodView"]'));
  window.scrollTo({top:0});
}
function renderMethod(){
  const machines=(latestData&&latestData.machines)||[];
  if(!machines.length){
    el.machinePicker.innerHTML='';
    el.driverPicker.innerHTML='';
    el.methodSelection.textContent='';
    el.methodKpis.innerHTML='<div class="data-window">Waiting for dashboard data…</div>';
    return;
  }
  if(!selectedBitPc||!machines.some(m=>m.pc_key===selectedBitPc))selectedBitPc=machines[0].pc_key;
  el.machinePicker.innerHTML=machines.map(m=>`<button class="machine-pick ${m.pc_key===selectedBitPc?'active':''}" data-pc="${esc(m.pc_key)}" onclick="selectBitMachine(this.dataset.pc)">${esc(m.machine)}</button>`).join('');

  const m=machines.find(x=>x.pc_key===selectedBitPc);
  const drivers=driverList(m.bit_health);
  if(!drivers.some(d=>String(d.driver_id)===String(selectedDriverId))){
    selectedDriverId=drivers.length?drivers[0].driver_id:null;
  }
  el.driverPicker.innerHTML=drivers.length
    ?drivers.map(d=>`<button class="machine-pick ${String(d.driver_id)===String(selectedDriverId)?'active':''}" data-drv="${esc(d.driver_id)}" onclick="selectBitDriver(this.dataset.drv)"><span class="status-dot ${esc(d.risk_level||'normal')}"></span>${esc(d.driver_label||('Driver '+d.driver_id))}</button>`).join('')
    :'<span class="data-window">No screwdriver data for this machine yet.</span>';

  const bit=drivers.find(d=>String(d.driver_id)===String(selectedDriverId))||{};
  const fs=bit.failure_signal;
  const planText=bit.prediction_mode==='scheduled'
    ?` · Planned replacement at ${fmtCount(bit.replace_at_screws)} screws`+(bit.predicted_replacement_date?` (around ${formatReplacementDate(bit.predicted_replacement_date)})`:'')
    :'';
  const stText=fs&&fs.short_term_limit
    ?` · NG last ${fs.short_term_window}: ${fs.short_term_rate==null?'—':fs.short_term_rate+'%'} (limit ${fs.short_term_limit}%)`
    :'';
  const fsText=(fs&&fs.reasons&&fs.recent_rate!=null
    ?` · ${fs.reasons.join('/')} NG last ${fs.recent_window}: ${fs.recent_rate}% (normal ${fs.baseline_rate}%, failed at ${fs.fail_limit}%)`
    :'')+stText;
  el.methodSelection.textContent=drivers.length
    ?`${m.machine} · ${bit.driver_label||''} · Bit installed ${installedText(bit,true)} · ${bit.synced_status||''}${planText}${fsText}`
    :'';
  renderExplanation(bit);
}

/* ---------------- Canvas plots (ported from Line 3) ---------------- */
function prepareCanvas(canvas){
  if(!canvas)return null;
  const rect=canvas.getBoundingClientRect();
  const ratio=window.devicePixelRatio||1;
  canvas.width=Math.max(300,Math.round(rect.width*ratio));
  canvas.height=Math.max(220,Math.round(rect.height*ratio));
  const ctx=canvas.getContext('2d');
  ctx.setTransform(ratio,0,0,ratio,0,0);
  return {ctx,width:rect.width,height:rect.height};
}
function drawEmptyPlot(canvasId,message){
  const prepared=prepareCanvas(document.getElementById(canvasId));
  if(!prepared)return;
  const {ctx,width,height}=prepared;
  ctx.clearRect(0,0,width,height);
  ctx.fillStyle='#94a3b8';ctx.font='14px system-ui';ctx.textAlign='center';
  ctx.fillText(message,width/2,height/2);
}
function drawAxes(ctx,width,height,padding,xLabel,yLabel){
  ctx.strokeStyle='#475569';ctx.lineWidth=1;ctx.beginPath();
  ctx.moveTo(padding.left,padding.top);ctx.lineTo(padding.left,height-padding.bottom);ctx.lineTo(width-padding.right,height-padding.bottom);ctx.stroke();
  ctx.fillStyle='#94a3b8';ctx.font='11px system-ui';ctx.textAlign='center';
  if(xLabel)ctx.fillText(xLabel,(padding.left+width-padding.right)/2,height-8);
  if(yLabel){ctx.save();ctx.translate(12,(padding.top+height-padding.bottom)/2);ctx.rotate(-Math.PI/2);ctx.fillText(yLabel,0,0);ctx.restore();}
}
function numericExtent(values,includeZero=true){
  const clean=values.filter(v=>Number.isFinite(Number(v))).map(Number);
  if(!clean.length)return [0,1];
  let min=Math.min(...clean),max=Math.max(...clean);
  if(includeZero)min=Math.min(0,min);
  if(Math.abs(max-min)<1e-9)max=min+1;
  const pad=(max-min)*.10;
  // Values that start at zero (rates, counts) never get a negative axis.
  return [includeZero&&min===0?0:min-pad,max+pad];
}
// Y range that follows the bulk of the data: Tukey "far-out" fences
// (Q1 - 3*IQR, Q3 + 3*IQR). Points outside are drawn at the edge, not
// allowed to squash the whole chart.
function robustExtent(values){
  const v=values.filter(x=>Number.isFinite(Number(x))).map(Number).sort((a,b)=>a-b);
  if(!v.length)return [0,1];
  const q=p=>{const i=(v.length-1)*p,lo=Math.floor(i),hi=Math.ceil(i);return v[lo]+(v[hi]-v[lo])*(i-lo);};
  const q1=q(.25),q3=q(.75),med=q(.5);
  const iqr=Math.max(q3-q1,Math.abs(med)*0.002,1e-6);
  let lo=Math.max(v[0],q1-3*iqr),hi=Math.min(v[v.length-1],q3+3*iqr);
  if(hi-lo<1e-9){lo-=iqr;hi+=iqr;}
  const pad=(hi-lo)*.12;
  return [lo-pad,hi+pad];
}
function drawLinePlot(canvasId,series,options={}){
  const prepared=prepareCanvas(document.getElementById(canvasId));
  if(!prepared)return;
  const {ctx,width,height}=prepared;
  ctx.clearRect(0,0,width,height);
  const allPoints=series.flatMap(s=>s.points||[]);
  if(!allPoints.length){drawEmptyPlot(canvasId,'Not enough production data yet.');return;}
  const padding={left:58,right:22,top:22,bottom:46};
  const xs=allPoints.map(p=>Number(p.x)),ys=allPoints.map(p=>Number(p.y));
  const [xMin,xMax]=numericExtent(xs,false);
  const yValues=options.extraY?ys.concat(options.extraY):ys;
  const [yMin,yMax]=options.robustY?robustExtent(yValues):numericExtent(yValues,options.includeZero!==false);
  const sx=x=>padding.left+(Number(x)-xMin)/(xMax-xMin)*(width-padding.left-padding.right);
  const sy=y=>height-padding.bottom-(Number(y)-yMin)/(yMax-yMin)*(height-padding.top-padding.bottom);
  ctx.strokeStyle='#253247';ctx.lineWidth=1;
  ctx.fillStyle='#94a3b8';ctx.font='10px system-ui';ctx.textAlign='right';
  const yRange=yMax-yMin,yDigits=yRange>=20?0:yRange>=2?1:yRange>=0.2?2:3;
  for(let i=0;i<=4;i++){const y=padding.top+i*(height-padding.top-padding.bottom)/4;ctx.beginPath();ctx.moveTo(padding.left,y);ctx.lineTo(width-padding.right,y);ctx.stroke();
    ctx.fillText((yMax-i*yRange/4).toFixed(yDigits),padding.left-6,y+3);}
  drawAxes(ctx,width,height,padding,options.xLabel||'',options.yLabel||'');
  if(options.threshold!==undefined&&options.threshold!==null){
    const ty=sy(options.threshold);
    ctx.setLineDash([6,5]);ctx.strokeStyle='#ef4444';ctx.beginPath();ctx.moveTo(padding.left,ty);ctx.lineTo(width-padding.right,ty);ctx.stroke();ctx.setLineDash([]);
    ctx.fillStyle='#fecaca';ctx.font='11px system-ui';ctx.textAlign='right';
    ctx.fillText(`${Number(options.threshold).toFixed(1)}% threshold`,width-padding.right,Math.max(12,ty-5));
  }
  const palette=['#38bdf8','#22c55e','#f59e0b','#a78bfa','#f472b6'];
  const plotW=width-padding.left-padding.right,plotH=height-padding.top-padding.bottom;
  ctx.save();ctx.beginPath();ctx.rect(padding.left,padding.top,plotW,plotH);ctx.clip();
  series.forEach((item,index)=>{
    const points=(item.points||[]).filter(p=>Number.isFinite(Number(p.x))&&Number.isFinite(Number(p.y)));
    if(!points.length)return;
    ctx.strokeStyle=palette[index%palette.length];ctx.fillStyle=palette[index%palette.length];
    ctx.lineWidth=item.dashed?2:2.5;ctx.setLineDash(item.dashed?[7,5]:[]);ctx.beginPath();
    points.forEach((point,i)=>{const x=sx(point.x),y=sy(point.y);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});
    ctx.stroke();ctx.setLineDash([]);
    if(!item.hidePoints)points.forEach(point=>{ctx.beginPath();ctx.arc(sx(point.x),sy(point.y),3,0,Math.PI*2);ctx.fill();});
  });
  ctx.restore();
  // Out-of-range points: amber triangle on the edge + a note with their real values.
  const above=[],below=[];
  series.forEach(item=>(item.points||[]).forEach(pt=>{
    const y=Number(pt.y);if(!Number.isFinite(y))return;
    if(y>yMax)above.push(pt);else if(y<yMin)below.push(pt);
  }));
  if(above.length||below.length){
    ctx.fillStyle='#f59e0b';
    const tri=(x,y,up)=>{ctx.beginPath();ctx.moveTo(x,up?y-6:y+6);ctx.lineTo(x-5,up?y+3:y-3);ctx.lineTo(x+5,up?y+3:y-3);ctx.closePath();ctx.fill();};
    above.forEach(pt=>tri(sx(pt.x),padding.top+6,true));
    below.forEach(pt=>tri(sx(pt.x),height-padding.bottom-6,false));
    const fmt=list=>list.slice(0,3).map(pt=>Number(pt.y).toFixed(yDigits)).join(', ')+(list.length>3?', …':'');
    const note=[above.length?`▲ ${above.length} above range (${fmt(above)})`:'',below.length?`▼ ${below.length} below range (${fmt(below)})`:''].filter(Boolean).join('   ');
    ctx.font='11px system-ui';ctx.textAlign='right';ctx.fillStyle='#fcd34d';
    ctx.fillText(note,width-padding.right,padding.top-9);
  }
  ctx.font='11px system-ui';ctx.textAlign='left';
  const legendStep=Math.min(150,(width-padding.left-padding.right)/Math.max(1,series.length));
  series.forEach((item,index)=>{const x=padding.left+index*legendStep;ctx.fillStyle=palette[index%palette.length];ctx.fillRect(x,padding.top-14,12,3);ctx.fillStyle='#cbd5e1';ctx.fillText(item.label||`Series ${index+1}`,x+17,padding.top-9);});
  ctx.fillStyle='#94a3b8';ctx.font='10px system-ui';ctx.textAlign='center';
  const first=allPoints[0],last=allPoints[allPoints.length-1];
  if(first&&last){
    ctx.fillText(options.firstLabel||String(first.label??first.x),padding.left,height-padding.bottom+18);
    ctx.fillText(options.lastLabel||String(last.label??last.x),width-padding.right,height-padding.bottom+18);
  }
}
function drawGroupedBars(canvasId,rows,series,options={}){
  const prepared=prepareCanvas(document.getElementById(canvasId));
  if(!prepared)return;
  const {ctx,width,height}=prepared;
  ctx.clearRect(0,0,width,height);
  if(!rows.length){drawEmptyPlot(canvasId,'Not enough production data yet.');return;}
  const padding={left:58,right:20,top:24,bottom:46};
  const values=rows.flatMap(row=>series.map(s=>Number(row[s.key]||0)));
  const max=Math.max(1,...values)*1.12;
  const plotW=width-padding.left-padding.right,plotH=height-padding.top-padding.bottom;
  const groupW=plotW/rows.length,barW=Math.max(2,groupW/(series.length+1));
  const palette=['#38bdf8','#ef4444','#22c55e'];
  drawAxes(ctx,width,height,padding,options.xLabel||'',options.yLabel||'');
  rows.forEach((row,rowIndex)=>{series.forEach((s,seriesIndex)=>{
    const value=Number(row[s.key]||0),h=value/max*plotH;
    const x=padding.left+rowIndex*groupW+(groupW-series.length*barW)/2+seriesIndex*barW;
    ctx.fillStyle=palette[seriesIndex%palette.length];ctx.fillRect(x,height-padding.bottom-h,Math.max(1,barW-2),h);
  });});
  ctx.font='11px system-ui';ctx.textAlign='left';
  series.forEach((s,index)=>{const x=padding.left+index*130;ctx.fillStyle=palette[index%palette.length];ctx.fillRect(x,padding.top-15,12,8);ctx.fillStyle='#cbd5e1';ctx.fillText(s.label,x+17,padding.top-7);});
  ctx.fillStyle='#94a3b8';ctx.font='10px system-ui';ctx.textAlign='center';
  ctx.fillText(rows[0].date||'',padding.left,height-padding.bottom+18);
  ctx.fillText(rows[rows.length-1].date||'',width-padding.right,height-padding.bottom+18);
}
function drawLifeBar(canvasId,used,remaining){
  const prepared=prepareCanvas(document.getElementById(canvasId));
  if(!prepared)return;
  const {ctx,width,height}=prepared;
  ctx.clearRect(0,0,width,height);
  used=Math.max(0,Number(used||0));remaining=Math.max(0,Number(remaining||0));
  const total=used+remaining;
  if(total<=0||remaining<=0&&used<=0){drawEmptyPlot(canvasId,'Estimated life is not available yet.');return;}
  const x=50,y=height/2-28,w=width-100,h=56,usedW=w*used/total;
  ctx.fillStyle='#1e293b';ctx.fillRect(x,y,w,h);
  ctx.fillStyle='#f59e0b';ctx.fillRect(x,y,usedW,h);
  ctx.fillStyle='#22c55e';ctx.fillRect(x+usedW,y,w-usedW,h);
  ctx.fillStyle='#f8fafc';ctx.font='bold 14px system-ui';ctx.textAlign='center';
  ctx.fillText(`Used ${used.toLocaleString()}`,x+usedW/2,y+h/2+5);
  if(remaining>0)ctx.fillText(`Remaining ${remaining.toLocaleString()}`,x+usedW+(w-usedW)/2,y+h/2+5);
  ctx.fillStyle='#94a3b8';ctx.font='12px system-ui';
  ctx.fillText(`Estimated total life: ${total.toLocaleString()} screws`,width/2,y+h+28);
}
function drawConfidence(canvasId,bit){
  const days=Number(bit.prediction_production_days||0);
  const sample=Math.min(25,25*Math.min(1,days/15));
  const fit=55*Math.max(0,Math.min(1,Number(bit.prediction_r_squared||0)));
  const trend=Number(bit.prediction_slope_per_100k||0)>0?20:0;
  drawGroupedBars(canvasId,[{date:'History',value:sample},{date:'R² fit',value:fit},{date:'Upward trend',value:trend}],[{key:'value',label:'Confidence points'}],{xLabel:'Component',yLabel:'Points'});
}
function renderThresholdTable(bit){
  const t=bit.alert_thresholds||{};
  el.thresholdTable.innerHTML=`
    <table class="threshold-table"><thead><tr><th>Status</th><th>Direct trigger</th><th>Recommendation</th></tr></thead><tbody>
      <tr><td><span class="status-dot normal"></span>Running Normally</td><td>Today's NG below ${Number(t.watch_ng_rate||3).toFixed(1)}%, more than ${Number(t.watch_remaining_ratio||.35)*100}% life remains, and replacement is more than ${Number(t.watch_days||7)} days away.</td><td>Bit Condition Normal</td></tr>
      <tr><td><span class="status-dot watch"></span>Monitor Bit Trend</td><td>Today's NG ≥ ${Number(t.watch_ng_rate||3).toFixed(1)}%, or (prediction confidence ≥ ${Number(t.prediction_min_confidence||0)}%) remaining life ≤ ${Number(t.watch_remaining_ratio||.35)*100}% or replacement within ${Number(t.watch_days||7)} days.</td><td>Monitor NG Rate and Predicted Life</td></tr>
      <tr><td><span class="status-dot attention"></span>Engineering Check</td><td>Today's NG ≥ ${Number(t.replacement_ng_rate||4).toFixed(1)}% for one day, or (prediction confidence ≥ ${Number(t.prediction_min_confidence||0)}%) remaining life ≤ ${Number(t.attention_remaining_ratio||.20)*100}% or replacement within ${Number(t.attention_days||3)} days.</td><td>Inspect Bit and Prepare Replacement</td></tr>
      <tr><td><span class="status-dot critical"></span>Maintenance Required</td><td>3-day smoothed NG ≥ ${Number(t.replacement_ng_rate||4).toFixed(1)}% (sustained, not a single day), or (prediction confidence ≥ ${Number(t.prediction_min_confidence||0)}%) predicted life reaches zero while the smoothed NG is above ${Number(t.watch_ng_rate||3).toFixed(1)}%.</td><td>Replace Bit Soon</td></tr>
    </tbody></table>
    <div class="explanation-note">Thresholds are set per driver from its own normal NG level (watch ≈ 2.5×, replacement ≈ 4× its baseline). NG-rate rules work from the first production day; life-left and replacement-date rules apply only once the prediction confidence reaches ${Number(t.prediction_min_confidence||0)}%. Single-day NG-rate alerts require more than ${Number(t.minimum_sample||80).toLocaleString()} valid tightening records to avoid reacting to very small samples.</div>`;
}
function renderExplanation(bit){
  const points=bit.explanation_points||[];
  el.methodKpis.innerHTML=`
    <div class="method-kpi"><div class="method-kpi-label">Production Days</div><div class="method-kpi-value">${Number(bit.prediction_production_days||0)}</div></div>
    <div class="method-kpi"><div class="method-kpi-label">Running Count</div><div class="method-kpi-value">${Number(bit.running_count||0).toLocaleString()}</div></div>
    <div class="method-kpi"><div class="method-kpi-label">Estimated Life</div><div class="method-kpi-value">${bit.estimated_bit_life==null?'N/A':Number(bit.estimated_bit_life).toLocaleString()}</div></div>
    <div class="method-kpi"><div class="method-kpi-label">Confidence</div><div class="method-kpi-value">${Number(bit.prediction_confidence||0)}%</div></div>`;
  const displayed=points.slice(-30);
  const threshold=Number(bit.prediction_threshold_ng_rate||3);
  const firstDate=displayed[0]?.date||'',lastDate=displayed[displayed.length-1]?.date||'';

  drawGroupedBars('dailyCountPlot',displayed,[{key:'daily_count',label:'Tightens'},{key:'daily_ng',label:'NG screws'}],{xLabel:'Production date',yLabel:'Count'});

  // NG rate (~0-5%) and torque (~1.2 or ~1350 depending on the machine) have very
  // different scales, so each gets its own chart and its own Y axis.
  drawLinePlot('dailyNgRatePlot',[
    {label:'Daily NG rate (%)',points:displayed.map((p,i)=>({x:i,y:Number(p.daily_ng_rate||0),label:p.date}))}
  ],{xLabel:'Production day',yLabel:'NG rate (%)',threshold,extraY:[threshold],firstLabel:firstDate,lastLabel:lastDate});

  drawLinePlot('dailyTorquePlot',[
    {label:'Avg torque',points:displayed.map((p,i)=>p.daily_avg_torque===null?null:({x:i,y:Number(p.daily_avg_torque),label:p.date})).filter(Boolean)}
  ],{xLabel:'Production day',yLabel:'Torque',includeZero:false,robustY:true,firstLabel:firstDate,lastLabel:lastDate});

  drawLinePlot('smoothingPlot',[
    {label:'Raw daily NG',points:displayed.map((p,i)=>({x:i,y:Number(p.daily_ng_rate||0),label:p.date}))},
    {label:'3-day smoothed NG',points:displayed.map((p,i)=>p.smoothed_ng_rate===null?null:({x:i,y:Number(p.smoothed_ng_rate),label:p.date})).filter(Boolean)}
  ],{xLabel:'Production day',yLabel:'NG rate (%)',threshold,extraY:[threshold],firstLabel:firstDate,lastLabel:lastDate});

  drawLinePlot('regressionPlot',[
    {label:'Smoothed observations',points:displayed.filter(p=>p.smoothed_ng_rate!==null).map(p=>({x:Number(p.cumulative_count),y:Number(p.smoothed_ng_rate),label:p.date}))},
    {label:'Fitted trend',dashed:true,hidePoints:true,points:displayed.filter(p=>p.fitted_ng_rate!==null).map(p=>({x:Number(p.cumulative_count),y:Number(p.fitted_ng_rate),label:p.date}))}
  ],{xLabel:'Cumulative running count',yLabel:'NG rate (%)',threshold,extraY:[threshold],
     firstLabel:displayed[0]?Number(displayed[0].cumulative_count).toLocaleString():'',
     lastLabel:displayed.length?Number(displayed[displayed.length-1].cumulative_count).toLocaleString():''});

  el.regressionNote.textContent=
    `Slope: ${bit.prediction_slope_per_100k==null?'not available':Number(bit.prediction_slope_per_100k).toFixed(3)+' percentage points per 100,000 screws'}. `+
    `R²: ${bit.prediction_r_squared==null?'not available':Number(bit.prediction_r_squared).toFixed(3)}. `+
    `Prediction status: ${bit.prediction_status||'Collecting Data'}.`;

  drawLifeBar('remainingLifePlot',Number(bit.running_count||0),Number(bit.remaining_life||0));
  drawConfidence('confidencePlot',bit);
  renderThresholdTable(bit);
}

/* ---------------- Engineering Analysis tab ----------------
 * Uses /api/dashboard_data (daily analysis), /api/torque_detail (one
 * position's torque by board) and /api/board_search (one board SN).
 * Loaded only when the tab is opened or "Load" is pressed.
 */
const eng={data:null,pc:null,screw:null};
const ENG_COLORS=['#38bdf8','#22c55e','#f59e0b','#a78bfa','#f472b6'];

function engEl(id){return document.getElementById(id)}
function engPct(v){return v==null?'—':Number(v).toFixed(2)+'%'}
function engNum(v){return v==null?'—':Number(v).toLocaleString()}
function engTorque(v){return v==null?'—':Number(v).toFixed(3)}
function engLabel(pc){return (eng.data&&eng.data.pc_label&&eng.data.pc_label[pc])||pc}
function engAllPcs(){return eng.data?eng.data.trend_all.pcs:[]}

function openEngineering(){
  if(!engEl('engDate').value)engEl('engDate').value=localDate();
  if(!eng.data)loadEngineering();
  else requestAnimationFrame(drawEngHourly);
}

async function loadEngineering(){
  const d=engEl('engDate').value||localDate();
  loadEngEvents(d);
  engEl('engSub').textContent=`Loading ${d}…`;
  try{
    const r=await fetch(`/api/dashboard_data?date=${encodeURIComponent(d)}`,{cache:'no-store'});
    const j=await r.json();
    if(!r.ok||j.error)throw new Error(j.error||`HTTP ${r.status}`);
    eng.data=j;
    if(!eng.pc||!engAllPcs().includes(eng.pc))eng.pc=engAllPcs()[0]||null;
    eng.screw=null;
    renderEngineering();
  }catch(e){
    engEl('engSub').textContent='Unable to load engineering analysis.';
    engEl('engWarning').style.display='block';
    engEl('engWarning').textContent=String(e.message||e);
  }
}

function renderEngineering(){
  const d=eng.data;
  engEl('engSub').textContent=`Production day ${d.date} · generated ${d.meta&&d.meta.generated_at||''}`;
  const warn=engEl('engWarning');
  warn.style.display=d.missing?'block':'none';
  warn.textContent=d.missing?`Missing data: ${d.missing}`:'';
  renderEngKpis();
  drawEngHourly();
  renderEngTopScrews();
  renderEngMachinePicker();
  renderEngMachine();
  renderEngNgBoards();
}

function renderEngKpis(){
  const k=eng.data.kpi||{},b=eng.data.board_kpi||{};
  const card=(name,x)=>`<div class="eng-kpi"><div class="eng-kpi-name">${esc(name)}</div>
    <div class="eng-kpi-main ${Number(x.ng_rate)>=3?'eng-bad':''}">${engPct(x.ng_rate)}</div>
    <div class="eng-kpi-meta">${engNum(x.ng)} NG / ${engNum(x.tighten_total)} tightens · ${engNum(x.board_total)} boards</div></div>`;
  engEl('engKpis').innerHTML=
    engAllPcs().map(pc=>card(engLabel(pc),k[pc]||{})).join('')+
    card('Whole line',k.ALL||{})+
    `<div class="eng-kpi"><div class="eng-kpi-name">Board NG rate</div>
      <div class="eng-kpi-main ${Number(b.board_ng_rate)>=3?'eng-bad':''}">${engPct(b.board_ng_rate)}</div>
      <div class="eng-kpi-meta">${engNum(b.ng_board)} NG boards / ${engNum(b.board_total)} boards</div></div>`;
}

function drawEngHourly(){
  if(!eng.data)return;
  const h=eng.data.trend_all.hourly_by_pc||{hours:[],series:{}};
  const series=engAllPcs().map(pc=>({
    label:engLabel(pc),
    points:(h.series[pc]||[]).map((v,i)=>v==null?null:{x:i,y:Number(v),label:h.hours[i]}).filter(Boolean)
  }));
  const hoursWithData=series.flatMap(x=>x.points.map(pt=>pt.x));
  const first=hoursWithData.length?Math.min(...hoursWithData):0,last=hoursWithData.length?Math.max(...hoursWithData):23;
  drawLinePlot('engHourlyPlot',series,{xLabel:'Hour of day',yLabel:'NG rate (%)',
    firstLabel:`${String(first).padStart(2,'0')}:00`,lastLabel:`${String(last).padStart(2,'0')}:00`,
    threshold:3,extraY:[3]});
}

function renderEngTopScrews(){
  const all=eng.data.top_ng_screws||[];
  if(!all.length){engEl('engTopScrews').innerHTML='<div class="eng-empty">No screw data for this day.</div>';return;}
  engEl('engTopScrews').innerHTML=`<div class="eng-table-wrap"><table class="eng-table">
    <thead><tr><th>#</th><th>Position</th><th>Machine</th><th class="num">NG rate</th><th class="num">NG / Tightens</th></tr></thead>
    <tbody>${all.map((x,i)=>`<tr class="clickable" data-pc="${esc(x.pc)}" data-screw="${esc(x.screw_id)}" onclick="engPickScrew(this.dataset.pc,this.dataset.screw)">
      <td>${i+1}</td><td><b>${esc(x.label)}</b></td><td>${esc(engLabel(x.pc))}</td>
      <td class="num ${x.ng_rate>=3?'eng-bad':''}">${engPct(x.ng_rate)}</td>
      <td class="num">${engNum(x.ng)} / ${engNum(x.tighten_total)}</td></tr>`).join('')}</tbody></table></div>`;
}

function renderEngMachinePicker(){
  engEl('engMachinePicker').innerHTML=engAllPcs().map(pc=>
    `<button class="machine-pick ${pc===eng.pc?'active':''}" data-pc="${esc(pc)}" onclick="engSelectMachine(this.dataset.pc)">${esc(engLabel(pc))}</button>`).join('');
}
function engSelectMachine(pc){eng.pc=pc;eng.screw=null;renderEngMachinePicker();renderEngMachine();}
function engPickScrew(pc,screwId){
  eng.pc=pc;eng.screw=screwId;
  renderEngMachinePicker();renderEngMachine();
  engEl('engTorque').scrollIntoView({behavior:'smooth',block:'nearest'});
}

function renderEngMachine(){
  const rows=(eng.data.per_screw||{})[eng.pc]||[];
  engEl('engPerScrew').innerHTML=rows.length?`<div class="eng-table-wrap"><table class="eng-table">
    <thead><tr><th>Position</th><th class="num">Tightens</th><th class="num">NG</th><th class="num">NG rate</th><th class="num">Avg torque</th><th>Top NG reason</th></tr></thead>
    <tbody>${rows.map(x=>`<tr class="clickable ${x.screw_id===eng.screw?'selected':''}" data-screw="${esc(x.screw_id)}" onclick="engPickScrew(eng.pc,this.dataset.screw)">
      <td><b>${esc(x.screw_label)}</b></td><td class="num">${engNum(x.tighten_total)}</td><td class="num">${engNum(x.ng)}</td>
      <td class="num ${x.ng_rate>=3?'eng-bad':''}">${engPct(x.ng_rate)}</td><td class="num">${engTorque(x.avg_torque)}</td>
      <td>${esc(x.top_reason)}</td></tr>`).join('')}</tbody></table></div>`
    :'<div class="eng-empty">No data for this machine on this day.</div>';
  engEl('engHeatTitle').textContent=`NG rate heatmap: ${engLabel(eng.pc)} · position × hour`;
  renderEngHeatmap((eng.data.heatmap||{})[eng.pc]);
  if(eng.screw)loadEngTorque(eng.screw);else engEl('engTorque').innerHTML='';
}

function renderEngHeatmap(hm){
  if(!hm||!(hm.screws||[]).length){engEl('engHeatmap').innerHTML='<div class="eng-empty">No hourly data for this machine.</div>';return;}
  // Colour scale: at least 5% so a few NG screws do not paint the whole map red.
  const scale=Math.max(5,Number(hm.max||0));
  const head=`<tr><th></th>${hm.hours.map(h=>`<th>${esc(h)}</th>`).join('')}</tr>`;
  const body=hm.screws.map((name,i)=>`<tr><th class="row-head">${esc(name)}</th>${hm.values[i].map((v,h)=>{
    const t=hm.totals[i][h],ng=hm.ngs[i][h];
    const when=`${hm.hours[h]}:00–${hm.hours[h]}:59`;
    if(!t)return `<td class="none" data-pos="${esc(name)}" data-when="${when}" data-t="0"></td>`;
    const a=ng?Math.max(.18,Math.min(1,v/scale)):0.06;
    return `<td style="background:rgba(239,68,68,${a.toFixed(2)})" data-pos="${esc(name)}" data-when="${when}" data-t="${t}" data-ng="${ng}" data-rate="${Number(v).toFixed(2)}">${ng?Number(v).toFixed(0):''}</td>`;
  }).join('')}</tr>`).join('');
  engEl('engHeatmap').innerHTML=`<div class="heatmap-wrap"><table class="heatmap">${head}${body}</table></div>
    <div class="heat-legend"><span>0%</span><span class="heat-legend-bar"></span><span>${scale.toFixed(1)}%+</span><span>· number in cell = NG rate %</span></div>`;
}

// Instant hover tooltip for heatmap cells (the browser's own title tooltip
// appears only after ~1 s and not at all on touch screens).
const engTip=document.createElement('div');
engTip.className='eng-tip';
document.body.appendChild(engTip);
function engTipShow(td,x,y){
  const t=Number(td.dataset.t||0);
  engTip.innerHTML=t
    ?`<b>${esc(td.dataset.pos)}</b> · ${esc(td.dataset.when)}<br>NG <b>${td.dataset.ng}</b> / ${t} tightens<br>NG rate <b>${td.dataset.rate}%</b>`
    :`<b>${esc(td.dataset.pos)}</b> · ${esc(td.dataset.when)}<br>No production`;
  engTip.style.display='block';
  const w=engTip.offsetWidth,h=engTip.offsetHeight;
  engTip.style.left=Math.min(x+14,window.innerWidth-w-8)+'px';
  engTip.style.top=(y+h+18>window.innerHeight?y-h-10:y+14)+'px';
}
engEl('engHeatmap').addEventListener('mousemove',e=>{
  const td=e.target.closest('td[data-pos]');
  if(td)engTipShow(td,e.clientX,e.clientY);else engTip.style.display='none';
});
engEl('engHeatmap').addEventListener('mouseleave',()=>{engTip.style.display='none';});
engEl('engHeatmap').addEventListener('click',e=>{  // tap support on touch screens
  const td=e.target.closest('td[data-pos]');
  if(td){const r=td.getBoundingClientRect();engTipShow(td,r.left+r.width/2,r.bottom);}
});

async function loadEngTorque(screwId){
  const box=engEl('engTorque');
  box.innerHTML='<div class="eng-torque-box">Loading torque…</div>';
  try{
    const d=eng.data.date;
    const r=await fetch(`/api/torque_detail?date=${encodeURIComponent(d)}&screw_id=${encodeURIComponent(screwId)}&mode=by_board`,{cache:'no-store'});
    const j=await r.json();
    if(!r.ok||j.error)throw new Error(j.error||`HTTP ${r.status}`);
    if(eng.screw!==screwId)return;  // user already clicked another position
    if(!j.exists){box.innerHTML=`<div class="eng-torque-box">${esc(j.screw_label)}: ${esc(j.message||'No torque values.')}</div>`;return;}
    const vals=j.avg_torque||[];
    const mean=vals.reduce((a,b)=>a+b,0)/Math.max(1,vals.length);
    box.innerHTML=`<div class="eng-torque-box">
      <div class="eng-card-title" style="font-size:17px">${esc(j.screw_label)} · average torque per board</div>
      <div class="eng-card-sub">${engNum(vals.length)} boards · overall average ${engTorque(mean)} · min ${engTorque(Math.min(...vals))} · max ${engTorque(Math.max(...vals))}</div>
      <canvas class="plot-canvas" id="engTorquePlot"></canvas></div>`;
    requestAnimationFrame(()=>drawLinePlot('engTorquePlot',
      [{label:'Avg torque per board',points:vals.map((v,i)=>({x:i,y:v,label:j.boards[i]}))}],
      {xLabel:'Boards (sorted by SN)',yLabel:'Torque',includeZero:false,robustY:true,
       firstLabel:j.boards[0]||'',lastLabel:j.boards[j.boards.length-1]||''}));
  }catch(e){box.innerHTML=`<div class="eng-torque-box">Unable to load torque: ${esc(e.message||e)}</div>`;}
}

function renderEngNgBoards(){
  const boards=((eng.data.board_kpi||{}).boards||[]).filter(b=>b.status==='NG');
  if(!boards.length){engEl('engNgBoards').innerHTML='<div class="eng-empty">No NG boards on this day.</div>';return;}
  const shown=boards.slice(0,100);
  engEl('engNgBoards').innerHTML=`<div class="eng-table-wrap" style="max-height:420px;overflow-y:auto"><table class="eng-table">
    <thead><tr><th>Board SN</th><th class="num">NG screws</th><th>Machines</th><th>Reasons</th></tr></thead>
    <tbody>${shown.map(b=>`<tr class="clickable" data-sn="${esc(b.board_sn)}" onclick="engLookupBoard(this.dataset.sn)">
      <td><b>${esc(b.board_sn)}</b></td><td class="num eng-bad">${engNum(b.ng_screws)}</td>
      <td>${(b.pcs||[]).map(engLabel).map(esc).join(', ')}</td>
      <td>${(b.top_reasons||[]).map(x=>`${esc(x.reason)} (${x.count})`).join(', ')||'—'}</td></tr>`).join('')}</tbody></table></div>
    ${boards.length>shown.length?`<div class="eng-card-sub">Showing the first ${shown.length} of ${boards.length} NG boards.</div>`:''}`;
}
function engLookupBoard(sn){
  engEl('engBoardInput').value=sn;
  engEl('engBoardDays').value='1';
  searchBoard();
  engEl('engBoardResult').scrollIntoView({behavior:'smooth',block:'nearest'});
}

async function searchBoard(){
  const sn=engEl('engBoardInput').value.trim();
  const out=engEl('engBoardResult');
  if(!sn){out.innerHTML='<div class="eng-empty">Enter a Board SN.</div>';return;}
  const days=engEl('engBoardDays').value;
  const end=engEl('engDate').value||localDate();
  out.innerHTML='<div class="eng-empty">Searching…</div>';
  try{
    const r=await fetch(`/api/board_search?board_sn=${encodeURIComponent(sn)}&end_date=${encodeURIComponent(end)}&days=${encodeURIComponent(days)}`,{cache:'no-store'});
    const j=await r.json();
    if(!r.ok||j.error)throw new Error(j.error||`HTTP ${r.status}`);
    if(!j.exists){out.innerHTML=`<div class="eng-empty">${esc(j.message||'Not found.')}</div>`;return;}
    const st=x=>x==='NG'?'ng':x==='OK'?'ok':'nodata';
    const machines=Object.values(j.per_pc||{}).map(p=>`<div class="board-machine">
      <div class="board-machine-head"><span>${esc(p.label)}</span><span class="board-status ${st(p.status)}">${esc(p.status)}</span></div>
      ${p.exists?`<div class="eng-card-sub">${engNum(p.ok)} OK / ${engNum(p.ng)} NG · ${esc(p.first_time)} → ${esc(p.last_time)}</div>
      ${(p.ng_examples||[]).length?`<div class="eng-table-wrap"><table class="eng-table"><thead><tr><th>Position</th><th>Reason</th><th>Time</th><th class="num">Torque</th></tr></thead>
        <tbody>${p.ng_examples.map(x=>`<tr><td><b>${esc(x.screw)}</b></td><td>${esc(x.reason||'—')}</td><td>${esc(x.time)}</td><td class="num">${engTorque(x.torque)}</td></tr>`).join('')}</tbody></table></div>`:''}`
      :'<div class="eng-card-sub">This board has no records on this machine in the search window.</div>'}
    </div>`).join('');
    out.innerHTML=`<div class="board-machine" style="border-color:#475569">
        <div class="board-machine-head"><span>${esc(j.board_sn)}</span><span class="board-status ${st(j.overall.status)}">${esc(j.overall.status)}</span></div>
        <div class="eng-card-sub">${esc(j.overall.first_time)} → ${esc(j.overall.last_time)}${(j.overall.top_reasons||[]).length?' · '+j.overall.top_reasons.map(x=>`${esc(x.reason)} (${x.count})`).join(', '):''}</div>
      </div>${machines}${j.missing?`<div class="eng-card-sub" style="margin-top:8px">Some days had no data: ${esc(j.missing)}</div>`:''}`;
  }catch(e){out.innerHTML=`<div class="eng-empty">Search failed: ${esc(e.message||e)}</div>`;}
}


/* ---------------- Engineering: shifts and production events ---------------- */
const EV_TYPES={stop:'Stops',ng:'NG above watch',bit_change:'Bit changes',bit_failure:'Bit alarms',status:'Status changes',shift:'Shift starts'};
const engEv={data:null,filter:'all'};
async function loadEngEvents(d){
  engEl('engEvents').innerHTML='<div class="eng-empty">Loading…</div>';
  engEl('engShifts').innerHTML='';
  try{
    const q=`date=${encodeURIComponent(d)}`+(FIXED_TIME&&d===FIXED_DATE?`&time=${encodeURIComponent(FIXED_TIME)}`:'');
    const r=await fetch(`/api/line_events?${q}`,{cache:'no-store'});
    const j=await r.json();
    if(!r.ok||j.error)throw new Error(j.error||`HTTP ${r.status}`);
    engEv.data=j;
    renderEngShifts();renderEngEvents();
  }catch(e){engEl('engEvents').innerHTML=`<div class="eng-empty">Unable to load events: ${esc(e.message||e)}</div>`}
}
function renderEngShifts(){
  const j=engEv.data;
  engEl('engShiftSub').textContent=`Production day ${j.production_day}, 07:00 to 07:00 · output counted at ${j.output_machine||'—'} · target ${j.settings.uph_target} UPH · breaks ${j.settings.breaks.join(', ')} · stop = no tightening for ${j.settings.stop_gap_min} min or more`;
  if(!j.shifts.length){engEl('engShifts').innerHTML='<div class="eng-empty">No shift has started yet.</div>';return}
  const row=s=>`<tr><td>${esc(s.name)} <span class="muted">${esc(s.label)}${s.done?'':' · so far'}</span></td>
    <td class="num">${mins(s.planned_minutes)}</td><td class="num">${mins(s.stop_minutes)} <span class="muted">(${s.stop_count})</span></td>
    <td class="num">${s.running_pct==null?'—':s.running_pct.toFixed(0)+'%'}</td><td class="num">${n0(s.boards)}</td>
    <td class="num">${s.actual_uph==null?'—':s.actual_uph.toFixed(1)}</td><td class="num">${s.run_rate==null?'—':s.run_rate.toFixed(1)}</td>
    <td class="num ${s.vs_target<0?'eng-bad':''}">${s.vs_target>=0?'+':''}${n0(s.vs_target)}</td></tr>`;
  engEl('engShifts').innerHTML=`<div class="eng-table-wrap"><table class="eng-table"><thead><tr><th>Shift</th><th class="num">Planned</th><th class="num">Stops (count)</th><th class="num">Running</th><th class="num">Boards</th><th class="num">Actual UPH</th><th class="num">Run rate</th><th class="num">vs target</th></tr></thead><tbody>${j.shifts.map(row).join('')}</tbody></table></div>`;
}
function engEventFilter(f){engEv.filter=f;renderEngEvents()}
function renderEngEvents(){
  const j=engEv.data; if(!j)return;
  const counts={};j.events.forEach(e=>counts[e.type]=(counts[e.type]||0)+1);
  engEl('engEventFilter').innerHTML=[['all',`All (${j.events.length})`],...Object.keys(EV_TYPES).filter(k=>counts[k]).map(k=>[k,`${EV_TYPES[k]} (${counts[k]})`])]
    .map(([k,t])=>`<button class="machine-pick ${engEv.filter===k?'active':''}" onclick="engEventFilter('${k}')">${esc(t)}</button>`).join('');
  const list=j.events.filter(e=>engEv.filter==='all'||e.type===engEv.filter);
  engEl('engEvents').innerHTML=list.length?`<div class="eng-table-wrap"><table class="eng-table ev-table"><thead><tr><th>Time</th><th>Type</th><th>What happened</th></tr></thead><tbody>${
    list.map(e=>`<tr><td class="num">${esc(e.time.slice(5))}</td><td><span class="ev-chip ${esc(e.type)}">${esc(EV_TYPES[e.type]||e.type)}</span></td><td>${esc(e.text)}</td></tr>`).join('')
  }</tbody></table></div>`:'<div class="eng-empty">Nothing recorded.</div>';
}

/* ---------------- Main render/load ---------------- */
function render(d){
  latestData=d;
  const machines=d.machines||[];
  try{renderLine(d)}catch(e){console.error(e)}
  el.bitGrid.innerHTML=machines.map(bitCard).join('');
  if(d.is_snapshot){el.snapshotBanner.style.display='block';el.snapshotBanner.textContent=`Live data is unavailable. Showing the latest saved data from ${d.snapshot_saved_at||'the last successful update'}.`}else{el.snapshotBanner.style.display='none'}
  if(d.bit_changes&&d.bit_changes.error){console.warn(d.bit_changes.error);el.snapshotBanner.style.display='block';el.snapshotBanner.textContent=d.bit_changes.error}
  el.lastUpdated.textContent=d.is_snapshot?`Last live update: ${d.snapshot_saved_at||'—'}`:`Last updated: ${d.last_updated||'—'}`;
  clock();
  if(document.getElementById('methodView').classList.contains('active'))requestAnimationFrame(renderMethod);
}
let loading=false, loadAgain=false;
async function load(){
  // never stack requests: if the last one is still running, skip this round
  if(loading){loadAgain=true;return}
  loading=true;
  try{
    const controller=new AbortController();
    const timeoutId=setTimeout(()=>controller.abort(),120000);
    let q=`date=${encodeURIComponent(localDate())}`;
    if(FIXED_TIME)q+=`&time=${encodeURIComponent(FIXED_TIME)}`;
    // live TV: drop a picked shift once its time is up (back to the current shift)
    if(chosenShift&&!FIXED_DATE&&!_q.get('shift')&&savedShift()===null)chosenShift=null;
    if(chosenShift)q+=`&shift=${chosenShift}`;
    const r=await fetch(`/api/public_line_status?${q}`,{cache:'no-store',signal:controller.signal});
    clearTimeout(timeoutId);
    const d=await r.json();
    if(!r.ok||d.error)throw new Error(d.error||'Load failed');
    render(d);
  }catch(e){
    console.error(e);
    try{
      const fallback=await fetch('/api/public_last_snapshot',{cache:'no-store'});
      if(fallback.ok){render(await fallback.json())}else{el.overallStatus.textContent='Saved data unavailable'}
    }catch(_){el.overallStatus.textContent='Saved data unavailable'}
  }
  finally{loading=false;if(loadAgain){loadAgain=false;load()}}
}
window.addEventListener('resize',()=>{
  fitTv();
  if(document.getElementById('methodView').classList.contains('active'))renderMethod();
  if(document.getElementById('engView').classList.contains('active'))drawEngHourly();
});
fitTv();clock();load();setInterval(clock,1000);setInterval(load,30000);
