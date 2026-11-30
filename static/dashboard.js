/* Line 4 Pass Rate Monitor front-end (3 machines: Screw1, Screw2, Six Screws).
 * Loaded by templates/line_display.html. No external libraries:
 * every chart is drawn on <canvas>, so the page works on the offline line network.
 */
const el={
  torqueDetailSub:document.getElementById('torqueDetailSub'),torqueDetailContent:document.getElementById('torqueDetailContent'),
  clockTime:document.getElementById('clockTime'),clockDate:document.getElementById('clockDate'),
  overallStatus:document.getElementById('overallStatus'),machineGrid:document.getElementById('machineGrid'),
  bitGrid:document.getElementById('bitGrid'),latestProduction:document.getElementById('latestProduction'),
  snapshotBanner:document.getElementById('snapshotBanner'),lastUpdated:document.getElementById('lastUpdated'),
  machinePicker:document.getElementById('machinePicker'),driverPicker:document.getElementById('driverPicker'),methodSelection:document.getElementById('methodSelection'),methodKpis:document.getElementById('methodKpis'),
  thresholdTable:document.getElementById('thresholdTable'),regressionNote:document.getElementById('regressionNote')
};
let latestData=null;
let selectedBitPc=null;
let selectedDriverId=null;

function esc(v){return String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')}
// Optional fixed production day from the URL, e.g. /?date=2026-06-17
// (review a past day, or replay old CSVs). Without it the page follows today.
const FIXED_DATE=(()=>{const q=new URLSearchParams(location.search).get('date')||'';return /^\d{4}-\d{2}-\d{2}$/.test(q)?q:null})();
function localDate(){if(FIXED_DATE)return FIXED_DATE;const n=new Date();return `${n.getFullYear()}-${String(n.getMonth()+1).padStart(2,'0')}-${String(n.getDate()).padStart(2,'0')}`}
if(FIXED_DATE){const sub=document.querySelector('.subtitle');if(sub)sub.textContent=`Viewing production day ${FIXED_DATE} (fixed by URL) · remove ?date= to return to today`;}
function clamp(v){return Math.max(0,Math.min(100,Number(v||0)))}
function clock(){const n=new Date();el.clockTime.textContent=n.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit'});el.clockDate.textContent=n.toLocaleDateString([],{weekday:'long',year:'numeric',month:'short',day:'numeric'})}
function label(l){
  if(l==='normal')return 'Normal';
  if(l==='watch')return 'Watch';
  if(l==='attention')return 'Check';
  if(l==='critical')return 'Action';
  if(l==='idle')return 'Idle';
  return 'Offline';
}

/* ---------------- Machine cards ---------------- */
function machineCard(m){const p=clamp(m.fasten_pass_rate);const hist=m.is_historical?`<div class="history-banner">No production data today. Showing data from ${esc(m.display_date)}.</div>`:'';const reasons=(m.alert_reasons||[]).length?`<div class="reason-box"><div class="reason-title">Why this alert appears</div><ul class="reason-list">${m.alert_reasons.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></div>`:'';const note=m.show_action_note?`<div class="action-note">If corrective action is taken (for example, changing the screw bit), please contact the Automation Team.</div>`:'';const torqueKpi=`<div class="kpi"><div class="kpi-label">Avg Torque</div><div class="kpi-value">${m.avg_torque_today==null?'—':Number(m.avg_torque_today).toFixed(2)}</div></div>`;const kpiClass='kpi-strip four';return `<article class="machine-card ${esc(m.level)}"><div class="card-inner"><div class="card-head"><div><div class="machine-name">${esc(m.machine)}</div><div class="data-window">Data date: ${esc(m.display_date)}<br/>Status: ${esc(m.status)}</div></div><div class="status-chip ${esc(m.level)}">${label(m.level)}</div></div><div class="card-body"><div><div class="pass-label">Production Summary</div><div class="pass-caption">${Number(m.ng_screws_today||0).toLocaleString()} NG screws out of ${Number(m.tighten_total_today||0).toLocaleString()} tightens</div><div class="progress-track"><div class="progress-fill" style="width:${p}%"></div></div><div class="${kpiClass}"><div class="kpi"><div class="kpi-label">Boards</div><div class="kpi-value">${Number(m.board_total_today||0).toLocaleString()}</div></div><div class="kpi"><div class="kpi-label">Tightens</div><div class="kpi-value">${Number(m.tighten_total_today||0).toLocaleString()}</div></div><div class="kpi"><div class="kpi-label">NG Screws</div><div class="kpi-value">${Number(m.ng_screws_today||0).toLocaleString()}</div></div>${torqueKpi}</div></div><div class="gauge-panel"><div class="gauge-shell"><div class="gauge-arc" style="--pct:${p}"><div class="gauge-value">${p.toFixed(1)}%</div></div></div><div class="gauge-label">Fasten Pass Rate</div></div></div>${hist}${reasons}${note}</div></article>`}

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

/* ---------------- Latest production ---------------- */
function latestCard(s){if(!s||!s.exists)return `<article class="latest-card"><div class="latest-inner"><div class="latest-title">LATEST PRODUCTION</div><div class="data-window">No completed production summary is available yet.</div></div></article>`;const p=clamp(s.fasten_pass_rate);return `<article class="latest-card"><div class="latest-inner"><div class="latest-head"><div><div class="latest-title">LATEST PRODUCTION</div><div class="data-window">Line Summary · Data date: ${esc(s.data_date)} · ${Number(s.days_old||0)===1?"Yesterday's completed production":"Latest completed production run"}</div></div><div class="latest-pill">Line Summary</div></div><div class="latest-layout"><div class="latest-gauge"><div class="gauge-shell"><div class="gauge-arc" style="--pct:${p}"><div class="gauge-value">${p.toFixed(1)}%</div></div></div><div><div class="pass-label">Line Fasten Pass Rate</div><div class="pass-caption">Latest completed line-level production summary</div></div></div><div class="latest-metrics"><div class="latest-metric"><span>Boards</span><strong>${Number(s.board_total||0).toLocaleString()}</strong></div><div class="latest-metric"><span>Total Tightens</span><strong>${Number(s.tighten_total||0).toLocaleString()}</strong></div><div class="latest-metric"><span>NG Screws</span><strong>${Number(s.ng||0).toLocaleString()}</strong></div><div class="latest-metric"><span>Machines Included</span><strong>${Number(s.machine_count||0)}</strong></div></div></div></div></article>`}

/* ---------------- Tabs ---------------- */
function switchView(viewId,btn){
  document.querySelectorAll('.view-panel').forEach(x=>x.classList.toggle('active',x.id===viewId));
  document.querySelectorAll('.tabbtn[data-view]').forEach(x=>x.classList.toggle('active',x===btn));
  if(viewId==='methodView')requestAnimationFrame(renderMethod);
  if(viewId==='torqueView')loadTorqueDetail();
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
    <div class="explanation-note">Thresholds are set per driver from its own normal Line 4 NG level (watch ≈ 2.5×, replacement ≈ 4× its baseline; Screw1 Driver 1 set manually from its bit-wear history). NG-rate rules work from the first production day; life-left and replacement-date rules apply only once the prediction confidence reaches ${Number(t.prediction_min_confidence||0)}%. Single-day NG-rate alerts require more than ${Number(t.minimum_sample||80).toLocaleString()} valid tightening records to avoid reacting to very small samples.</div>`;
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
/* ---------------- Six-screw torque tab ---------------- */
function torquePointCard(p){
  const avg=p.avg_torque==null?'—':Number(p.avg_torque).toFixed(2);
  const min=p.min_torque==null?'—':Number(p.min_torque).toFixed(2);
  const max=p.max_torque==null?'—':Number(p.max_torque).toFixed(2);
  // NG rate per position; 3%+ is shown in red so a weak driver stands out.
  const ngRate=p.ng_rate==null?null:Number(p.ng_rate);
  const ngText=ngRate==null?'NG: —':`NG: ${Number(p.ng||0).toLocaleString()} / ${Number(p.tighten_total||0).toLocaleString()} (${ngRate.toFixed(2)}%)`;
  const ngStyle=ngRate!=null&&ngRate>=3?' style="color:#f87171;font-weight:600"':'';
  const name=p.name||`Position ${p.position}`;
  return `<div class="point-card" title="${esc(p.label)}"><div class="point-name">${esc(name)}</div><div class="point-value">${avg}</div><div class="point-meta">OK samples: ${Number(p.sample_count||0).toLocaleString()}<br/>Min: ${min} · Max: ${max}<br/><span${ngStyle}>${ngText}</span></div></div>`;
}
function renderTorqueDetail(d){
  el.torqueDetailSub.textContent=d.exists
    ? `Data date: ${d.display_date} · ${d.is_historical?'Historical fallback':'Current production data'}`
    : `No valid Six-Screw torque data available for ${d.requested_date||'the selected date'}.`;
  if(!d.exists){
    el.torqueDetailContent.innerHTML=`<div class="torque-empty">${esc(d.message||'No valid torque values found.')}</div>`;
    return;
  }
  const byGroup={};
  (d.points||[]).forEach(p=>{if(!byGroup[p.group])byGroup[p.group]=[];byGroup[p.group].push(p)});
  const groups=[
    ['Left HS','L1–L6: six left heat-sink screws, one per driver (fastened together)'],
    ['Right HS','R1–R6: six right heat-sink screws, one per driver (fastened together)'],
    ['Upper 4','U1–U4: the four upper screws (U1/U3 by driver 6, U2/U4 by driver 4)']
  ];
  el.torqueDetailContent.innerHTML=
    `<div class="torque-groups">${groups.map(([name,desc])=>`<section class="torque-group"><h3>${name}</h3><div class="torque-detail-sub">${desc}</div><div class="point-grid">${(byGroup[name]||[]).map(torquePointCard).join('')}</div></section>`).join('')}</div>`+
    `<div class="torque-note">Each card is one physical screw position. Average, min and max torque use the OK tightening records for that position on the displayed production date; NG counts every tightening record (NG rate of 3% or more is shown in red). Hover a card for its driver and CSV position.</div>`;
}
async function loadTorqueDetail(){
  try{
    // Local date (not UTC), so the page does not jump to "tomorrow" in the evening.
    const d=localDate();
    const r=await fetch(`/api/six_screw_torque_detail?date=${encodeURIComponent(d)}&_=${Date.now()}`,{cache:'no-store'});
    const j=await r.json();
    if(!r.ok||j.error)throw new Error(j.error||`HTTP ${r.status}`);
    renderTorqueDetail(j);
  }catch(e){
    el.torqueDetailSub.textContent='Unable to load Six-Screw torque detail.';
    el.torqueDetailContent.innerHTML=`<div class="torque-empty">${esc(e.message||e)}</div>`;
  }
}

/* ---------------- Engineering Analysis tab ----------------
 * Uses /api/dashboard_data (daily analysis), /api/torque_detail (one
 * position's torque by board) and /api/board_search (one board SN).
 * Loaded only when the tab is opened or "Load" is pressed.
 */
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

/* ---------------- Main render/load ---------------- */
function render(d){
  latestData=d;
  const machines=d.machines||[];
  el.machineGrid.innerHTML=machines.map(machineCard).join('');
  el.bitGrid.innerHTML=machines.map(bitCard).join('');
  el.latestProduction.innerHTML=latestCard(d.latest_production_summary||{});
  el.overallStatus.textContent=d.overall_status||'STATUS UNAVAILABLE';
  el.overallStatus.classList.toggle('overall-alert',Number(d.action_required_count||0)>0);
  el.overallStatus.classList.toggle('overall-history',String(d.overall_status||'').startsWith('NO ')||Boolean(d.is_snapshot));
  if(d.is_snapshot){el.snapshotBanner.style.display='block';el.snapshotBanner.textContent=`Live APIs are unavailable. Showing latest saved data from ${d.snapshot_saved_at||'the last successful update'}.`}else{el.snapshotBanner.style.display='none'}
  el.lastUpdated.textContent=d.is_snapshot?`Last live update: ${d.snapshot_saved_at||'—'}`:`Last updated: ${d.last_updated||'—'}`;
  if(document.getElementById('methodView').classList.contains('active'))requestAnimationFrame(renderMethod);
}
async function load(){
  try{
    const controller=new AbortController();
    const timeoutId=setTimeout(()=>controller.abort(),120000);
    const r=await fetch(`/api/public_line_status?date=${encodeURIComponent(localDate())}`,{cache:'no-store',signal:controller.signal});
    clearTimeout(timeoutId);
    const d=await r.json();
    if(!r.ok||d.error)throw new Error(d.error||'Load failed');
    render(d);
  }catch(e){
    console.error(e);
    try{
      const fallback=await fetch('/api/public_last_snapshot',{cache:'no-store'});
      if(fallback.ok){render(await fallback.json())}else{el.overallStatus.textContent='LATEST SAVED DATA UNAVAILABLE'}
    }catch(_){el.overallStatus.textContent='LATEST SAVED DATA UNAVAILABLE'}
  }
}
window.addEventListener('resize',()=>{
  if(document.getElementById('methodView').classList.contains('active'))renderMethod();
  if(document.getElementById('engView').classList.contains('active'))drawEngHourly();
});
clock();load();setInterval(clock,1000);setInterval(load,30000);
