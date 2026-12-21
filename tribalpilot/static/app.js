// Copyright (C) 2026 TribalPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
// tribalpilot shared UI engine — map, auth, access gating, chat plumbing.
// Each page (ask/teach/knowledge/projects) loads this plus a small
// inline script; element lookups are guarded so missing page parts
// are simply skipped.
const $ = id => document.getElementById(id);
const COPY_SVG = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
const MIC_SVG = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><line x1="12" y1="19" x2="12" y2="22"/></svg>';
const STOP_SVG = '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>';

let sessionId = sessionStorage.getItem('tribalpilot_sid');
if(!sessionId){ sessionId = crypto.randomUUID(); sessionStorage.setItem('tribalpilot_sid', sessionId); }
sessionStorage.removeItem('tribalpilot_chat');   // start blank every load
sessionStorage.removeItem('tribalpilot_teach');
let chat = [];
let teachLog = [];

// ---- app node rail ----
// a bad 'undefined'/'null' string can land in sessionStorage — never honor it
let focusApp = sessionStorage.getItem('tribalpilot_app') || '';
if(focusApp==='undefined' || focusApp==='null'){ focusApp=''; sessionStorage.removeItem('tribalpilot_app'); }
let newAppMode = false;
// mapCenter = node pinned at the middle of the map (search/context focus);
// mapPos = world coords per app — draggable layout, persisted per tab
let mapCenter = '';
let mapPos = {};
// apps the user dragged by hand — the layout engine never moves them
// again until the map is reset
const pinned = new Set();
try{ mapPos = JSON.parse(sessionStorage.getItem('tribalpilot_mappos')||'{}'); }
catch(e){ mapPos = {}; }
function saveMapPos(){ sessionStorage.setItem('tribalpilot_mappos', JSON.stringify(mapPos)); }
// deterministic identity: name → color + abbreviation
function appHue(name){
  let h = 0;
  for(const c of name) h = (h*31 + c.charCodeAt(0)) % 360;
  return h;
}
function appAbbr(name){
  const m = name.match(/^([a-z]*?)(\d+)$/i);          // app1 → A1
  if(m && m[1]) return (m[1][0] + m[2]).toUpperCase();
  // split on separators AND camel humps: order-api → O·A, orderApi → O·A
  const parts = name.replace(/([a-z0-9])([A-Z])/g,'$1 $2')
    .split(/[^a-zA-Z0-9]+|\s+/).filter(Boolean);
  return (parts.length > 1
    ? parts.map(p=>p[0]).join('').slice(0,3)          // payment-svc → PS
    : name.slice(0,2)).toUpperCase();
}
// project identity — same-project apps share a color, so the map
// reads as neighborhoods; memberless/legacy '' project renders muted
const projOf = a => (lastGraph.projects||{})[a] || '';
const projColor = p => p
  ? `hsl(${appHue('P:'+p)},65%,55%)`
  : 'hsl(215,12%,45%)';
// project dropdown filter — '' = all projects; hidden until a second
// project exists so a small registry keeps the toolbar minimal.
// Unprojected apps bucket under OPEN_KEY — a control char no real
// project name can equal, so 'open' can't collide with 'all projects'
const OPEN_KEY = '\u0001';
const projKey = a => projOf(a) || OPEN_KEY;
let projFilter = '';
function setProj(p){ projFilter = p; renderMaps(); }
function renderProjSelect(){
  const projs = [...new Set(Object.values(lastGraph.projects||{})
    .map(v=>v||OPEN_KEY))]
    .sort((a,b)=>(a===OPEN_KEY?'~':a).localeCompare(b===OPEN_KEY?'~':b));
  const html = `<option value="">all projects</option>` +
    projs.map(p=>
      `<option value="${esc(p)}" ${projFilter===p?'selected':''}>` +
      `${esc(p===OPEN_KEY?'open':p)}</option>`).join('');
  ['psel-ask','psel-feed'].forEach(id=>{
    const e = $(id); if(!e) return;
    e.innerHTML = html;
    e.classList.toggle('hidden', projs.length<2);
  });
}
// map search — one query shared by both tabs; the best match gets
// pinned to the stage center, non-matches dim
let appQuery = '';
function setQuery(v){
  appQuery = v;
  ['asearch-ask','asearch-feed'].forEach(i=>{
    const e = $(i); if(e && e.value!==v) e.value = v;
  });
  const q = v.trim().toLowerCase();
  if(q){
    const m = lastGraph.apps.filter(appMatch);
    mapCenter = m.find(a=>a.toLowerCase().startsWith(q)) || m[0] || '';
  } else mapCenter = '';
  resetViews();                  // drop pan/zoom so the match lands centered
  renderMaps();
}
// fuzzy match — substring, then abbreviation, then subsequence so
// typos and skipped chars still find the app: 'ordr' → order-api,
// 'pyu' → pay-ui, 'oa' → order-api via the OA badge
function appMatch(name){
  if(projFilter!=='' && projKey(name)!==projFilter) return false;
  const q = appQuery.trim().toLowerCase();
  if(!q) return true;
  const n = name.toLowerCase();
  if(n.includes(q) || appAbbr(name).toLowerCase().includes(q)) return true;
  let i = 0;
  for(const c of n){ if(c===q[i]) i++; }
  return i >= q.length;
}
let lastGraph = {apps:[], links:{}};
async function loadAppNodes(){
  const g = await fetch('/api/graph').then(r=>r.json())
    .catch(()=>({apps:[],links:{},projects:{}}));
  lastGraph = {apps:g.apps||[], links:g.links||{},
               projects:g.projects||{}};
  renderProjSelect();
  renderMaps();
}
// pinned context bar — which app this pane's session is on; sits
// outside the scrollable chat so it never scrolls away
function renderCtx(){
  ['ctx-ask','ctx-feed'].forEach(id=>{
    const e = $(id); if(!e) return;
    if(newAppMode)
      e.innerHTML = 'session ▸ <b>new app</b> — teaching will register it';
    else if(focusApp){
      const hue = projColor(projOf(focusApp));
      e.innerHTML = `session ▸ <span class="cdot" style="color:${hue}"></span> <b>${esc(focusApp)}</b>`;
    } else
      e.innerHTML = 'session ▸ <b>none</b> — click an app node on the map';
  });
}
// tiny force layout — spiral-seed positions, pairwise repulsion, link
// springs, center gravity; a pinned node stays put while others settle
function layoutApps(iters, pin){
  const apps = lastGraph.apps, links = lastGraph.links || {};
  const nProjects = new Set(apps.map(projOf)).size;
  const fixed = a => a===pin || pinned.has(a);
  apps.forEach((a,i)=>{
    if(!mapPos[a]){
      const t = i*2.399963, r = 46*Math.sqrt(i+1);
      mapPos[a] = {x:r*Math.cos(t), y:r*Math.sin(t)};
    }
  });
  for(let it=0; it<iters; it++){
    for(let i=0;i<apps.length;i++) for(let j=i+1;j<apps.length;j++){
      const A=apps[i], B=apps[j], pa=mapPos[A], pb=mapPos[B];
      if(!pa||!pb) continue;
      const dx=pa.x-pb.x, dy=pa.y-pb.y, d2=dx*dx+dy*dy||0.01, d=Math.sqrt(d2);
      const f=Math.min(8000/d2, 8), fx=dx/d*f, fy=dy/d*f;
      if(!fixed(A)){ pa.x+=fx; pa.y+=fy; }
      if(!fixed(B)){ pb.x-=fx; pb.y-=fy; }
    }
    const seen = new Set();
    for(const a of apps) for(const b of (links[a]||[])){
      const k = a<b ? a+'|'+b : b+'|'+a;
      if(seen.has(k)) continue; seen.add(k);
      const pa=mapPos[a], pb=mapPos[b]; if(!pa||!pb) continue;
      const dx=pb.x-pa.x, dy=pb.y-pa.y, d=Math.sqrt(dx*dx+dy*dy)||0.01;
      const f=(d-150)*0.04, fx=dx/d*f, fy=dy/d*f;
      if(!fixed(a)){ pa.x+=fx; pa.y+=fy; }
      if(!fixed(b)){ pb.x-=fx; pb.y-=fy; }
    }
    // project cohesion — same-project nodes drift toward their
    // group's centroid so the map reads as neighborhoods
    if(nProjects>1){
      const cent = {};
      for(const a of apps){
        const c = cent[projOf(a)] ||= {x:0,y:0,n:0};
        c.x+=mapPos[a].x; c.y+=mapPos[a].y; c.n++;
      }
      for(const a of apps){
        if(fixed(a)) continue;
        const c = cent[projOf(a)];
        if(c && c.n>1){
          const p = mapPos[a];
          p.x += (c.x/c.n - p.x)*0.015;
          p.y += (c.y/c.n - p.y)*0.015;
        }
      }
    }
    for(const a of apps){
      if(fixed(a)) continue;
      const p=mapPos[a]; p.x-=p.x*0.02; p.y-=p.y*0.02;
    }
    // the focus node snaps to world-center — unless the user dragged it,
    // in which case their placement wins
    if(pin && mapPos[pin] && !pinned.has(pin)){ mapPos[pin].x=0; mapPos[pin].y=0; }
  }
  // collision pass — node dots + labels need ~110 world units of elbow
  // room; push apart any pair still closer than that
  const MIN = 135;
  for(let it=0; it<40; it++){
    let movedAny = false;
    for(let i=0;i<apps.length;i++) for(let j=i+1;j<apps.length;j++){
      const A=apps[i], B=apps[j], pa=mapPos[A], pb=mapPos[B];
      if(!pa||!pb) continue;
      let dx=pb.x-pa.x, dy=pb.y-pa.y;
      let d=Math.sqrt(dx*dx+dy*dy);
      if(d>=MIN) continue;
      if(d<0.01){ dx=Math.random()-0.5; dy=Math.random()-0.5; d=1; }
      const push=(MIN-d)/d/2;
      if(!fixed(A)){ pa.x-=dx*push; pa.y-=dy*push; }
      if(!fixed(B)){ pb.x+=dx*push; pb.y+=dy*push; }
      movedAny = true;
    }
    if(!movedAny) break;
  }
}
// world→screen fit: scale the layout's bounding box into the stage —
// a focused node lands on the stage center, not the bbox center
function fitMap(st){
  const apps = lastGraph.apps.filter(a=>mapPos[a]);
  const W = st.clientWidth||800, H = st.clientHeight||500;
  if(!apps.length) return {s:1, ox:W/2, oy:H/2};
  let x0=1e9,y0=1e9,x1=-1e9,y1=-1e9;
  for(const a of apps){ const p=mapPos[a];
    x0=Math.min(x0,p.x); y0=Math.min(y0,p.y);
    x1=Math.max(x1,p.x); y1=Math.max(y1,p.y); }
  const s = Math.min((W-160)/Math.max(x1-x0,120),
                     (H-160)/Math.max(y1-y0,120), 1.5);
  const p = (mapCenter && mapPos[mapCenter]) ? mapPos[mapCenter]
          : {x:(x0+x1)/2, y:(y0+y1)/2};
  return {s, ox:W/2-p.x*s, oy:H/2-p.y*s};
}
function edgePairs(){
  const seen = new Set(), out = [];
  const links = lastGraph.links || {};
  for(const a of lastGraph.apps) for(const b of (links[a]||[])){
    const k = a<b ? a+'|'+b : b+'|'+a;
    if(!seen.has(k) && mapPos[a] && mapPos[b]){ seen.add(k); out.push([a,b]); }
  }
  return out;
}
function edgeSvg(st, fit, pairs){
  return pairs.map(([a,b])=>{
    const hot = mapCenter && (a===mapCenter || b===mapCenter);
    const off = projFilter!=='' &&
      (projKey(a)!==projFilter || projKey(b)!==projFilter);
    return `<line x1="${mapPos[a].x*fit.s+fit.ox}" y1="${mapPos[a].y*fit.s+fit.oy}"` +
      ` x2="${mapPos[b].x*fit.s+fit.ox}" y2="${mapPos[b].y*fit.s+fit.oy}"` +
      ` stroke="${projColor(projOf(a))}" stroke-opacity="${off?'.05':hot?'.85':(projFilter!==''?'.5':'.22')}"` +
      ` stroke-width="${hot?2:1.3}"><title>${esc(a)} ↔ ${esc(b)}</title></line>`;
  }).join('');
}
// apps visible on a stage — teach requires login then shows only the
// apps you own (allocated or open); ask map shows everything
function stageApps(st){
  const teach = st.id==='mapfull-feed';
  if(teach && !authToken) return [];   // teach requires login first
  return teach
    ? lastGraph.apps.filter(a=>access.super || access.apps[a]
                              || access.open.includes(a))
    : lastGraph.apps;
}
// draw one stage from its current fit transform (no relayout)
function drawStage(st){
  const w = st.querySelector('.mapworld');
  const fit = st._fit;
  const teach = st.id==='mapfull-feed';
  st.querySelector('.maptools')?.classList.toggle('hidden', teach && !authToken);
  const apps = stageApps(st);
  const vis = new Set(apps);
  const pairs = edgePairs().filter(p=>vis.has(p[0])&&vis.has(p[1]));
  const S = a => ({x:mapPos[a].x*fit.s+fit.ox, y:mapPos[a].y*fit.s+fit.oy});
  const svg = `<svg class="edges" width="${st.clientWidth}" height="${st.clientHeight}">`
    + edgeSvg(st, fit, pairs) + `</svg>`;
  w.innerHTML = !apps.length
    ? '<div class="small" style="position:absolute;top:50%;left:50%;transform:translate(-50%,-50%)">' +
      (teach ? (authToken
          ? 'no apps allocated to you yet — ask your project admin'
          : 'log in to teach apps<br><button class="primary" style="margin-top:12px"' +
            ' onclick="openLogin()">log in</button>')
            : 'no apps yet — teach me on the Teach page') + '</div>'
    : svg + apps.map(a=>{
        const p = S(a), hue = projColor(projOf(a));
        const dim = (appQuery.trim() && !appMatch(a))
                 || (projFilter!=='' && projKey(a)!==projFilter);
        const lit = projFilter!=='' && projKey(a)===projFilter;
        const proj = projOf(a);
        return `<div class="mapnode ${a===mapCenter?'ctr':''} ${a===focusApp?'ctx':''} ${dim?'dim':''} ${lit?'lit':''}"` +
          ` data-app="${esc(a)}" style="left:${p.x}px;top:${p.y}px"` +
          ` title="${esc(a)}${proj?' · '+esc(proj):''}` +
          `${teach&&access.apps[a]?' · '+access.apps[a]:''}"` +
          ` onpointerdown="mapDown(event,'${esc(a)}')">` +
          (teach && canAdminApp(a)
            ? `<button class="adel" title="delete ${esc(a)}" onpointerdown="event.stopPropagation()"` +
              ` onclick="event.stopPropagation();deleteApp('${esc(a)}')">×</button>`
            : '') +
          `<div class="adot" style="border-color:${hue};color:${hue}` +
          `${lit?`;box-shadow:0 0 14px ${hue}`:''}">${esc(appAbbr(a))}</div>` +
          `<div class="aname">${esc(a)}</div></div>`;
      }).join('');
}
// recompute edge endpoints for the stage's current fit — nodes move
// via positionStage, the svg lines have to follow or they detach
function redrawEdges(st){
  const svg = st.querySelector('svg.edges'); if(!svg) return;
  const vis = new Set(stageApps(st));
  svg.innerHTML = edgeSvg(st, st._fit,
    edgePairs().filter(p=>vis.has(p[0])&&vis.has(p[1])));
}
// reposition existing nodes+edges to the stage's current fit (pan/zoom)
function positionStage(st){
  const fit = st._fit; if(!fit) return;
  st.querySelectorAll('.mapnode').forEach(n=>{
    const p = mapPos[n.dataset.app]; if(!p) return;
    n.style.left = (p.x*fit.s+fit.ox)+'px';
    n.style.top  = (p.y*fit.s+fit.oy)+'px';
  });
  redrawEdges(st);
}
// pan by dragging empty space, zoom with the wheel toward the cursor —
// once the user moves the view themselves we stop auto-fitting (_userView)
function initMapStage(st){
  if(st._mapInit) return; st._mapInit = true;
  st.addEventListener('pointerdown', e=>{
    if(e.target.closest('.mapnode') || e.target.closest('.maptools')
       || e.target.closest('.mapreset')) return;
    e.preventDefault();
    const fit = st._fit; if(!fit) return;
    const sx=e.clientX, sy=e.clientY, ox0=fit.ox, oy0=fit.oy;
    const mv = ev=>{
      st._userView = true;
      fit.ox = ox0+ev.clientX-sx; fit.oy = oy0+ev.clientY-sy;
      positionStage(st);
    };
    const up = ()=>{
      document.removeEventListener('pointermove', mv);
      document.removeEventListener('pointerup', up);
    };
    document.addEventListener('pointermove', mv);
    document.addEventListener('pointerup', up, {once:true});
  });
  st.addEventListener('wheel', e=>{
    e.preventDefault();
    const fit = st._fit; if(!fit) return;
    const r = st.getBoundingClientRect();
    const cx = e.clientX-r.left, cy = e.clientY-r.top;
    const ns = Math.min(4, Math.max(0.15, fit.s*Math.exp(-e.deltaY*0.0015)));
    const wx = (cx-fit.ox)/fit.s, wy = (cy-fit.oy)/fit.s;
    fit.s = ns; fit.ox = cx-wx*ns; fit.oy = cy-wy*ns;
    st._userView = true;
    positionStage(st);
  }, {passive:false});
}
function resetViews(){
  document.querySelectorAll('.mapfull').forEach(st=>{ st._userView=false; });
}
function renderMaps(full){
  renderCtx();
  const apps = lastGraph.apps;
  if(focusApp && !apps.includes(focusApp)){ focusApp=''; sessionStorage.removeItem('tribalpilot_app'); }
  if(mapCenter && !apps.includes(mapCenter)) mapCenter='';
  for(const a of Object.keys(mapPos)) if(!apps.includes(a)) delete mapPos[a];
  layoutApps(full?160:25, mapCenter||null);
  saveMapPos();
  document.querySelectorAll('.mapfull').forEach(st=>{
    if(!st || st.clientWidth<40) return;          // hidden tab → fit later
    if(!st._userView) st._fit = fitMap(st);        // keep user's pan/zoom
    initMapStage(st);
    drawStage(st);
  });
}
// node pointer handling — <6px of travel = a click (open the chat modal),
// more = a drag; edges follow live and the map relaxes around the drop
let drag = null;
function mapDown(ev, a){
  ev.preventDefault();
  const node = ev.currentTarget;
  drag = {app:a, node, stage:node.closest('.mapfull'), moved:0, lx:ev.clientX, ly:ev.clientY};
  node.classList.add('drag');
  document.addEventListener('pointermove', mapMove);
  document.addEventListener('pointerup', mapUp, {once:true});
}
function mapMove(ev){
  if(!drag) return;
  const dx = ev.clientX - drag.lx, dy = ev.clientY - drag.ly;
  drag.lx = ev.clientX; drag.ly = ev.clientY;
  drag.moved += Math.abs(dx)+Math.abs(dy);
  const fit = drag.stage._fit || {s:1};
  const p = mapPos[drag.app];
  p.x += dx/fit.s; p.y += dy/fit.s;
  drag.node.style.left = (p.x*fit.s+fit.ox)+'px';
  drag.node.style.top  = (p.y*fit.s+fit.oy)+'px';
  redrawEdges(drag.stage);
}
function mapUp(ev){
  document.removeEventListener('pointermove', mapMove);
  if(!drag) return;
  const {app, moved, stage} = drag;
  drag.node.classList.remove('drag');
  drag = null;
  if(moved<6 && ev){ nodeMenu(stage.id==='mapfull-feed'?'feed':'ask', app, ev.clientX, ev.clientY); return; }
  // keep the node where it was dropped — pinned, never pulled back to
  // center; the rest of the map relaxes around it
  pinned.add(app);
  if(app===mapCenter) mapCenter='';
  layoutApps(60, null);
  saveMapPos(); renderMaps();
}
// per-app session memory — switching nodes keeps each app's log, so
// reopening a node resumes its chat (a mid-run answer streams back in)
const chatCache = {ask:{}, feed:{}};
// which app currently has an agent working — its node pulses on the map
let busyApp = '';
function setBusyNode(a, on){
  document.querySelectorAll(`.mapnode[data-app="${CSS.escape(a)}"]`)
    .forEach(n=>n.classList.toggle('busy', on));
}
// node click → small menu: chat (resume if a session exists) or just
// center the map on it; never opens the modal by accident
function nodeMenu(view, a, x, y){
  $('nmenu')?.remove();
  const m = document.createElement('div');
  m.className='nmenu'; m.id='nmenu';
  const hasSession = a===focusApp || (chatCache[view][a]||[]).length>0;
  const verb = view==='feed' ? 'teach' : 'ask';
  const ro = view==='feed' && authToken && !canEditApp(a);
  m.innerHTML = `<div class="nmenu-h">${esc(a)}${a===focusApp?' · session':''}` +
    `${view==='feed'&&access.apps[a]?' · '+access.apps[a]:''}</div>` +
    `<button ${ro?'disabled title="viewer role — read only"':''}` +
    ` onclick="event.stopPropagation();$('nmenu').remove();openChat('${view}','${esc(a)}')">` +
    `${ro?'👁 view only':(hasSession?'💬 resume '+verb:'💬 '+verb+' '+esc(a))}</button>` +
    (view==='feed' && canAdminApp(a)
      ? `<button onclick="event.stopPropagation();$('nmenu').remove();openMembers('${esc(a)}')">👥 members</button>`
      : '') +
    `<button onclick="event.stopPropagation();centerOn('${esc(a)}')">◎ center on map</button>`;
  document.body.appendChild(m);
  m.style.left = Math.min(x, innerWidth - m.offsetWidth - 8)+'px';
  m.style.top  = Math.min(y, innerHeight - m.offsetHeight - 8)+'px';
}
function centerOn(a){
  mapCenter = a; resetViews(); renderMaps(); $('nmenu')?.remove();
}
document.addEventListener('click', e=>{
  const m = $('nmenu');
  // clicks on a node open/move the menu — they must not close it
  if(m && !m.contains(e.target) && !e.target.closest('.mapnode')) m.remove();
  const u = $('umenu');
  if(u && !u.contains(e.target) && !e.target.closest('#userbox')) u.remove();
});
// the agent session is a modal — open the node's own chat, switching
// context swaps each app's log in/out of per-app memory
function openChat(view, a){
  const ov = $('chatov-'+view); if(!ov) return;
  if(a && a!==focusApp){
    chatCache.ask[focusApp] = chat;          // stash current
    chatCache.feed[focusApp] = teachLog;
    focusApp=a; newAppMode=false; sessionStorage.setItem('tribalpilot_app',a);
    chat = chatCache.ask[a]||[];             // restore target app's
    teachLog = chatCache.feed[a]||[];
    renderChat(); renderTeach(); refreshStageBar();
    mapCenter=a; resetViews();
  }
  ov.classList.remove('hidden');
  renderMaps();
}
function closeChat(view){ $('chatov-'+view)?.classList.add('hidden'); }
// ⟳ reset — wipe dragged positions, pins, pan/zoom and the focus so the
// map comes back exactly like a fresh load
function refitMaps(){
  pinned.clear(); mapPos={}; saveMapPos(); mapCenter='';
  resetViews(); renderMaps(true);
}
// one styled modal for every confirm — native confirm/prompt can't
// be themed and block the tab. opts.inputs renders multiple fields;
// opts.mustMatch requires field 0 and 1 to agree (retype-to-confirm);
// opts.inputMatch (single field) requires an exact string (delete).
function modal(title, body, onConfirm, opts={}){
  const fields = opts.inputs ||
    (opts.input ? [{placeholder: opts.input}] : []);
  const ov = document.createElement('div');
  ov.className = 'overlay';
  ov.innerHTML = `<div class="modal"><h4>${esc(title)}</h4>`
    + (body ? `<div class="mtext">${esc(body)}</div>` : '')
    + (opts.select
       ? `<select class="mselect" data-ms><option value="" disabled selected>` +
         `${esc(opts.select.label||'choose…')}</option>` +
         opts.select.options.map(o=>
           `<option value="${esc(o)}">${esc(o)}</option>`).join('')
         + `</select>`
       : '')
    + fields.map((f,i)=>
        `<input data-mi="${i}" type="${esc(f.type||'text')}" ` +
        `placeholder="${esc(f.placeholder)}">`)
      .join('')
    + `<div class="mbtns">` +
      (opts.required ? '' :
       `<button class="clear" id="m-no">cancel</button>`)
    + `<button class="primary ${opts.danger?'danger':''}" id="m-yes">`
    + `${esc(opts.confirmLabel||'ok')}</button></div></div>`;
  document.body.appendChild(ov);
  const close = ()=>ov.remove();
  ov.addEventListener('click',
    e=>{ if(!opts.required && e.target===ov) close(); });
  const no = ov.querySelector('#m-no');
  if(no) no.onclick = close;
  ov.querySelector('#m-yes').onclick = ()=>{
    const ins = [...ov.querySelectorAll('[data-mi]')];
    const sel = ov.querySelector('[data-ms]');
    const vals = ins.map(el=>el.value.trim());
    let bad = false;
    const [m1,m2] = opts.matchPair || [0,1];
    ins.forEach((el,i)=>{
      const miss = !vals[i]
        || (opts.mustMatch && i===m2 && vals[m1]!==vals[m2])
        || (i===0 && opts.inputMatch && vals[0]!==opts.inputMatch);
      el.style.borderColor = miss ? '#a33' : '';
      bad = bad || miss;
    });
    if(sel && !sel.value){ sel.style.borderColor='#a33'; bad=true; }
    if(bad) return;                              // stays open
    close(); onConfirm(...vals, sel ? sel.value : undefined);
  };
  const inp = ov.querySelector('[data-mi]');
  if(inp) inp.focus();
}
function toast(msg, ok){
  const t = document.createElement('div');
  t.className = 'toast '+(ok?'ok':'err');
  t.textContent = msg;
  document.body.appendChild(t);
  requestAnimationFrame(()=>t.classList.add('show'));
  setTimeout(()=>{ t.classList.remove('show');
    setTimeout(()=>t.remove(), 400); }, ok?2800:4500);
}
function esc(s){ const d=document.createElement('div'); d.textContent=asText(s); return d.innerHTML; }
// stale sessionStorage entries may hold whole response objects
function asText(v){
  if(typeof v === 'string') return v;
  if(v && typeof v === 'object') return v.answer || v.reply || v.error || JSON.stringify(v);
  return String(v ?? '');
}
function copyIcon(txt){ return `<button class="copy" title="copy" data-copy="${esc(txt)}"
  onclick="navigator.clipboard.writeText(this.dataset.copy);this.innerHTML='✓';setTimeout(()=>this.innerHTML=COPY_SVG,1000)">${COPY_SVG}</button>`; }

// text → html, turning ```...``` blocks into copyable command boxes
function renderMd(t){
  return esc(t||'(no answer)').split(/```(?:\w*\n)?/).map((seg,i)=>{
    if(i%2===0) return seg
      .replace(/(^|\n)([^\n]*inferred[^\n]*)/gi, (m, br, line) =>
        // the badge + block styling carry the meaning — drop the
        // redundant "inferred:"/"— not recorded" wording itself
        br + '<span class="inferred">' +
        line.replace(/inferred(\s*[—–-]\s*not recorded)?\s*:\s*/gi,'')
            .replace(/\s*\(inferred\)/gi,'').trim() + '</span>')
      .replace(/\n/g,'<br>');
    const cmd = seg.replace(/```$/,'').trim();
    return `<div class="cmd"><span>${cmd}</span>${copyIcon(cmd)}</div>`;
  }).join('');
}

// partition an answer into recorded content and inferred content —
// fences stay whole so a ``` block can't be torn mid-way; the render
// shows facts first, then everything the agent reasoned out
function splitInf(t){
  const fact=[], inf=[];
  let inCode=false, codeInf=false, code=[];
  for(const line of String(t||'').split('\n')){
    if(/^\s*```/.test(line)){
      if(!inCode){ inCode=true; code=[line]; codeInf=/inferred/i.test(line); }
      else { code.push(line); (codeInf?inf:fact).push(code.join('\n')); inCode=false; }
      continue;
    }
    if(inCode){ code.push(line); if(/inferred/i.test(line)) codeInf=true; continue; }
    (/inferred/i.test(line)?inf:fact).push(line);
  }
  if(inCode) (codeInf?inf:fact).push(code.join('\n'));   // unclosed fence
  return {fact:fact.join('\n').trim(), inf:inf.join('\n').trim()};
}
// ambient filler shown only until the first real agent event arrives —
// deliberately non-committal: real tool calls stream in as → lines
// and replace this, so the words never claim a specific action
const THINK_WORDS = ['working','thinking it through','still going',
  'on it','reading'];
let thinkIdx = 0;
setInterval(()=>{
  thinkIdx = (thinkIdx+1) % THINK_WORDS.length;
  document.querySelectorAll('.think-word').forEach(
    el => el.textContent = THINK_WORDS[thinkIdx] + '…');
}, 1600);
function thinkingHtml(steps){
  const inner = (steps && steps.length)
    ? steps.map(s=>`<div class="tstep">${esc(s)}</div>`).join('')
    : '<div class="think-word">thinking…</div>';
  return `<div class="thinking"><span class="tdots"><i></i><i></i><i></i></span>` +
         `<div class="tsteps">${inner}</div></div>`;
}
// real agent events → readable step lines
function evText(ev){
  if(ev.type==='step')   return ev.text;
  if(ev.type==='tool')   return `→ ${ev.name}(${JSON.stringify(ev.args).slice(0,90)})`;
  if(ev.type==='result') return `← ${ev.name}: ${ev.preview}`;
  return '';
}
async function readSSE(resp, onEv){
  const reader = resp.body.getReader(), dec = new TextDecoder();
  let buf = '';
  while(true){
    const {done, value} = await reader.read();
    if(done) break;
    buf += dec.decode(value, {stream:true});
    let i;
    while((i = buf.indexOf('\n\n')) >= 0){
      const raw = buf.slice(0,i).trim(); buf = buf.slice(i+2);
      if(raw.startsWith('data:')){
        try{ onEv(JSON.parse(raw.slice(5))); }catch(e){}
      }
    }
  }
}
function toolsHtml(tools){
  return tools && tools.length
    ? `<div class="tools">agent used: <b>${tools.map(esc).join('</b>, <b>')}</b></div>`
    : '';
}
function renderMsg(m){
  const hasInf = m.r && m.r!=='…' && /inferred/i.test(m.r);
  const {fact, inf} = hasInf ? splitInf(m.r) : {fact:m.r, inf:''};
  const body = m.r === '…' ? thinkingHtml(m.steps)
             : (hasInf ? '<div class="infer-badge">≈ inferred</div>' : '')
               + (fact ? renderMd(fact) : '')
               + (inf ? '<div class="infer-sep">inferred — agent reasoning '
                        + 'across other apps · verify before use</div>'
                        + renderMd(inf) : '')
               + (!fact && !inf ? renderMd('') : '')
               + toolsHtml(m.tools);
  return `<div class="q-bubble">${esc(m.q)}</div><div class="ans">${body}</div>`;
}
function renderChat(){
  const e = $('chat'); if(!e) return;
  e.innerHTML = chat.map(m => m.q !== undefined
    ? renderMsg(m)
    : `<div class="sys">${esc(m.sys)}</div>`).join('');
  e.scrollTop = e.scrollHeight;
}
function renderTeach(){
  const e = $('tchat'); if(!e) return;
  e.innerHTML = teachLog.map(m => m.q !== undefined
    ? renderMsg(m)
    : `<div class="sys">${m.sys}</div>`).join('');   // sys msgs are ours
  e.scrollTop = e.scrollHeight;
}
// ---- staged facts plumbing (teach page elements — guarded) ----
function stageParams(){
  const fd = new FormData();
  fd.append('session_id', sessionId);
  if(newAppMode) fd.append('new_app', '1');
  else if(focusApp) fd.append('app_hint', focusApp);
  return fd;
}
function stageQuery(){
  const p = new URLSearchParams({session_id: sessionId});
  if(newAppMode) p.set('new_app','1'); else if(focusApp) p.set('app_hint', focusApp);
  return p;
}
function adoptApp(app){
  if(!app) return;
  focusApp = app; mapCenter = app; newAppMode = false;
  sessionStorage.setItem('tribalpilot_app', app);
}
function setStageCount(n){
  const sb = $('stagebar'); if(!sb) return;
  sb.classList.toggle('hidden', !n);
  $('stagecount').textContent = n ? `${n} fact${n>1?'s':''} staged — not in the registry yet` : '';
}
async function refreshStageBar(){
  if(!$('stagebar')) return;
  if(!authToken){ setStageCount(0); return; }
  const items = await fetch('/api/feed/staged?'+stageQuery(),
    {headers:authHeaders()}).then(r=>r.json()).catch(()=>[]);
  setStageCount(Array.isArray(items) ? items.length : 0);
}
async function reviewStaged(){
  const items = await fetch('/api/feed/staged?'+stageQuery(),
    {headers:authHeaders()}).then(r=>r.json()).catch(()=>[]);
  const body = items.length
    ? items.map(s=>`<div class="tstep">#${esc(s.sid)} [${esc(s.category)}] ${esc(s.app)} — ${esc(JSON.stringify(s.data)).slice(0,160)}</div>`).join('')
    : '<div class="tstep">nothing staged</div>';
  teachLog.push({sys:`staged facts:<div class="tsteps" style="margin-top:4px">${body}</div>`});
  renderTeach();
}
async function applyStaged(){
  const r = await fetch('/api/feed/apply',{method:'POST',
    headers:authHeaders(), body:stageParams()})
    .then(r=>r.json()).catch(e=>({error:String(e)}));
  if(r.error){ teachLog.push({sys:'apply failed: '+r.error}); renderTeach(); return; }
  teachLog.push({sys:`✓ applied ${r.applied} fact${r.applied===1?'':'s'} to the registry`});
  const app = (r.saved||[]).map(s=>s.app).find(Boolean);
  if(newAppMode && app) adoptApp(app);
  setStageCount(0); renderTeach(); loadAppNodes();
}
async function discardStaged(){
  const r = await fetch('/api/feed/discard',{method:'POST',
    headers:authHeaders(), body:stageParams()})
    .then(r=>r.json()).catch(e=>({error:String(e)}));
  teachLog.push({sys: r.error ? 'discard failed: '+r.error
                 : `discarded ${r.discarded||0} staged fact${r.discarded===1?'':'s'}`});
  setStageCount(0); renderTeach();
}

// one agent brain, one request at a time — parallel asks just queue
// on Ollama and every question eats the time budget
// busy-lock: everything that could fire a second request while one is
// in flight — input, send, mic, attach. Recording in progress blocks
// a send entirely (lock would trap the mic mid-recording).
const ASK_LOCK = ['q','ask-btn','arec-btn'];
const TEACH_LOCK = ['tq','send-btn','rec-btn','tattach-btn'];
function setBusy(ids, on){
  ids.forEach(id=>{ const e=$(id); if(e) e.disabled=on; });
}
// per-request time limits — tracked to the server's budgets
// (TRIBALPILOT_AGENT_SECS for ask, TRIBALPILOT_INTAKE_SECS for teach, +30s
// margin for stream overhead / Ollama queuing)
let askTimeoutMs = (90 + 30) * 1000;
let teachTimeoutMs = (240 + 30) * 1000;
fetch('/api/config').then(r=>r.json())
  .then(c=>{
    if(c.agent_secs) askTimeoutMs = (c.agent_secs + 30) * 1000;
    if(c.intake_secs) teachTimeoutMs = (c.intake_secs + 30) * 1000;
  }).catch(()=>{});

// ---- voice (both tabs): record → transcribe → editable input ----
async function transcribeToInput(blob, inputEl, statusEl, btn, btnLabel){
  statusEl.textContent = 'transcribing…';
  const fd = new FormData();
  fd.append('audio', blob, 'note.webm');
  const r = await fetch('/api/transcribe',{method:'POST', body:fd})
    .then(r=>r.json()).catch(e=>({error:String(e)}));
  btn.innerHTML = btnLabel; btn.classList.remove('rec');
  if(r.error || !r.text){
    statusEl.textContent = r.error ? 'transcribe failed: '+r.error
                                   : 'heard nothing — try again';
    return;
  }
  inputEl.value = (inputEl.value.trim() ? inputEl.value.trim()+' ' : '') + r.text;
  inputEl.focus();
  statusEl.textContent = 'review the text, fix mishears, hit Learn';
}

// ---- auth: login lives in a shared overlay on every page; the nav's
// right side shows 'log in' when signed out or the email + a small
// menu (change password / sign out) when signed in ----
let authToken = sessionStorage.getItem('tribalpilot_token') || '';
let me = sessionStorage.getItem('tribalpilot_user') || '';
function buildAuthDom(){
  if($('authov')) return;
  const ov = document.createElement('div');
  ov.id = 'authov'; ov.className = 'overlay hidden';
  ov.innerHTML = `<div class="modal"><h4>log in</h4>` +
    `<div class="mtext">accounts are provisioned by your admin — ` +
    `there's no self-signup.</div>` +
    `<input id="lu" placeholder="email" autocomplete="username">` +
    `<input id="lp" type="password" placeholder="password" ` +
    `autocomplete="current-password">` +
    `<div class="small" id="lmsg" style="margin-bottom:10px"></div>` +
    `<div class="mbtns">` +
    `<button class="clear" onclick="forgotPw()">forgot password?</button>` +
    `<button class="primary" onclick="doAuth('login')">log in</button>` +
    `</div></div>`;
  ov.addEventListener('click', e=>{ if(e.target===ov) closeLogin(); });
  document.body.appendChild(ov);
  $('lu').addEventListener('keydown', e=>{ if(e.key==='Enter') doAuth('login'); });
  $('lp').addEventListener('keydown', e=>{ if(e.key==='Enter') doAuth('login'); });
}
function openLogin(){ buildAuthDom(); $('authov').classList.remove('hidden'); $('lu').focus(); }
function closeLogin(){ $('authov')?.classList.add('hidden'); }
function renderAuthUI(){
  const box = $('userbox'); if(!box) return;
  box.innerHTML = authToken
    ? `<button class="ubtn who" title="account" onclick="openUmenu(event)">${esc(me)} ▾</button>`
    : `<button class="ubtn" onclick="openLogin()">log in</button>`;
}
// the email chip's menu — change password or sign out
function openUmenu(ev){
  ev.stopPropagation();
  $('umenu')?.remove();
  const m = document.createElement('div');
  m.className = 'umenu'; m.id = 'umenu';
  m.innerHTML = `<div class="uhead">${esc(me)}</div>` +
    `<button onclick="$('umenu').remove();changePw()">🔑 change password</button>` +
    `<button onclick="$('umenu').remove();doLogout()">sign out</button>`;
  document.body.appendChild(m);
  const r = ev.currentTarget.getBoundingClientRect();
  m.style.top = (r.bottom + 6) + 'px';
  m.style.left = Math.max(8, r.right - m.offsetWidth) + 'px';
}
async function doAuth(kind){
  $('lmsg').textContent = '';
  const r = await fetch('/api/auth/'+kind, {method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({username:$('lu').value, password:$('lp').value})})
    .then(r=>r.json()).catch(e=>({error:String(e)}));
  $('lp').value = '';
  if(r.error){ $('lmsg').textContent = r.error; return; }
  authToken = r.token; me = r.user;
  sessionStorage.setItem('tribalpilot_token', authToken);
  sessionStorage.setItem('tribalpilot_user', me);
  closeLogin(); renderAuthUI(); refreshStageBar();
  // a provisioned account can't touch anything until the default
  // password is replaced — block with a modal that has no cancel
  if(r.must_change){ forcePwChange(); return; }
  window.checkPending?.(); loadAccess();
  window.onAuthChange?.();      // gated pages re-render their content
}
// forced first-login password change — no cancel, no overlay-close;
// the server 403s everything else anyway so the modal is courtesy
function forcePwChange(){
  modal('set your password',
    'first login — the default password has to be replaced ' +
    '(8+ characters, not the default).',
    async (a, _b)=>{
      const r = await fetch('/api/auth/password',{method:'POST',
        headers:{...authHeaders(),'Content-Type':'application/json'},
        body:JSON.stringify({new:a})})
        .then(r=>r.json()).catch(e=>({error:String(e)}));
      if(r.error || r.detail){
        toast('password change failed: '+(r.error||r.detail), false);
        forcePwChange();                    // still forced — reopen
        return;
      }
      toast('password set — welcome', true);
      window.checkPending?.(); loadAccess();
      window.onAuthChange?.();
    },
    {inputs:[{placeholder:'new password (8+ chars)',type:'password'},
             {placeholder:'type it again',type:'password'}],
     mustMatch:true, confirmLabel:'set password', required:true});
}
// voluntary change — from the account menu on the nav
function changePw(){
  modal('change password','',
    async (cur, nu, _c)=>{
      const r = await fetch('/api/auth/password',{method:'POST',
        headers:{...authHeaders(),'Content-Type':'application/json'},
        body:JSON.stringify({current:cur, new:nu})})
        .then(r=>r.json()).catch(e=>({error:String(e)}));
      if(r.error || r.detail){
        toast('change failed: '+(r.error||r.detail), false); return; }
      toast('password updated', true);
    },
    {inputs:[{placeholder:'current password',type:'password'},
             {placeholder:'new password (8+ chars)',type:'password'},
             {placeholder:'type it again',type:'password'}],
     mustMatch:true, matchPair:[1,2], confirmLabel:'change'});
}
// logged-out self-service — mails a reset link (dev shows it inline)
function forgotPw(){
  modal('reset password',
    'a reset link gets emailed — when no SMTP is configured ' +
    'the link appears right here.',
    async email=>{
      const r = await fetch('/api/auth/forgot',{method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({username:email})})
        .then(r=>r.json()).catch(e=>({error:String(e)}));
      if(r.error){ $('lmsg').textContent = r.error; return; }
      $('lmsg').innerHTML = esc(r.message||'reset link sent') +
        (r.dev_reset
         ? ` — <a href="${esc(r.dev_reset)}" ` +
           `style="color:var(--accent)">reset now</a>` : '');
    },
    {input:'your email', confirmLabel:'send link'});
}
// server rejected the token (restart wiped the in-memory store) —
// clear local auth so the UI actually shows logged-out
function dropAuth(){
  authToken=''; me=''; access = {...NO_ACCESS}; accessReady=false;
  sessionStorage.removeItem('tribalpilot_token');
  sessionStorage.removeItem('tribalpilot_user');
  $('newapp-btn')?.classList.add('hidden');
  $('tab-admin')?.classList.add('hidden');
  closeNov(); renderMaps(); renderAuthUI();
  setStageCount(0);
  window.onAuthChange?.();      // gated pages re-render logged out
}
async function doLogout(){
  await fetch('/api/auth/logout',{method:'POST',
    headers:{'X-TribalPilot-Token':authToken}});
  dropAuth();
}
function authHeaders(){ return {'X-TribalPilot-Token': authToken}; }

// ---- access control — drives all client-side gating; server still
// enforces every rule (this only decides what the UI offers) ----
let access = {super:false, apps:{}, projects:[], open:[], users:[]};
let accessReady = false;
const NO_ACCESS = {super:false, apps:{}, projects:[], open:[], users:[]};
// edit is optimistic until access loads (server enforces anyway);
// admin actions are pessimistic — never shown before we know
const canEditApp = a => !accessReady || access.super
  || ['editor','admin'].includes(access.apps[a])
  || access.open.includes(a);
const canAdminApp = a => accessReady
  && (access.super || access.apps[a]==='admin');
async function loadAccess(){
  const r = await fetch('/api/my/access',{headers:authHeaders()})
    .then(r=>r.ok ? r.json() : null).catch(()=>null);
  access = r || {...NO_ACCESS};
  accessReady = !!r;
  $('newapp-btn')?.classList.toggle('hidden',
    !(access.super || access.projects.length));
  $('tab-admin')?.classList.toggle('hidden', !access.super);
  renderMaps();
}

// ---- members overlay (fixed, like the node menu) — shared by the
// teach map and the knowledge page ----
function closeNov(){ document.querySelectorAll('.nov').forEach(e=>e.remove()); }
const userList = ()=>
  `<datalist id="ulist">${access.users.map(u=>
     `<option value="${esc(u)}">`).join('')}</datalist>`;
async function openMembers(a){
  closeNov();
  const rows = await fetch('/api/apps/'+encodeURIComponent(a)+'/members',
    {headers:authHeaders()}).then(r=>r.ok?r.json():[]).catch(()=>[]);
  const ov = document.createElement('div');
  ov.className='nov';
  ov.innerHTML = `<div class="novbox"><h4>👥 ${esc(a)} — members</h4>` +
    (rows.length ? rows.map(m=>
      `<div class="memrow"><span>${esc(m.username)}</span>` +
      `<span class="small">${esc(m.role)}</span>` +
      `<button class="clear" title="remove ${esc(m.username)}" ` +
      `onclick="delMember('${esc(a)}','${esc(m.username)}')">remove</button></div>`
      ).join('')
    : '<div class="small">no members — this app is open to every ' +
      'confirmed user (add one to restrict it)</div>') +
    `<div class="chatbar" style="margin-top:12px">` +
    `<input id="mem-email" list="ulist" placeholder="member email">` +
    `<select id="mem-role"><option value="editor">editor</option>` +
    `<option value="viewer">viewer</option>` +
    `<option value="admin">admin</option></select>` +
    `<button class="primary" ` +
    `onclick="addMember('${esc(a)}')">add member</button>` +
    `</div>` + userList() +
    `<div class="mbtns"><button class="clear" ` +
    `onclick="closeNov()">close</button></div></div>`;
  ov.onclick = e=>{ if(e.target===ov) closeNov(); };
  document.body.appendChild(ov);
}
async function addMember(a){
  const username = $('mem-email').value.trim().toLowerCase();
  const role = $('mem-role').value;
  if(!username) return;
  const r = await fetch('/api/apps/'+encodeURIComponent(a)+'/members',
    {method:'POST',
     headers:{...authHeaders(),'Content-Type':'application/json'},
     body:JSON.stringify({username, role})})
    .then(r=>r.json()).catch(e=>({error:String(e)}));
  if(r.error || r.detail){
    toast('add failed: '+(r.error||r.detail), false); return; }
  toast(`${username} is now ${role} on ${a}`, true);
  loadAccess(); openMembers(a);
}
// retype-the-email confirm — same pattern as app deletion and
// project-owner removal; a stray click can't strip access
function delMember(a, u){
  modal(`remove member from "${a}"`,
    `type ${u} to confirm — they lose their role on this app.`,
    async ()=>{
      const r = await fetch('/api/apps/'+encodeURIComponent(a)+
        '/members/'+encodeURIComponent(u),
        {method:'DELETE', headers:authHeaders()})
        .then(r=>r.json()).catch(e=>({error:String(e)}));
      if(r.error || r.detail){
        toast('remove failed: '+(r.error||r.detail), false); return; }
      toast(`${u} removed from ${a}`, true);
      if(u===me){ accessReady=false; }  // our own role may be gone
      loadAccess(); openMembers(a);
    },
    {input:`type "${u}" to confirm`, inputMatch:u,
     confirmLabel:'remove', danger:true});
}

// ---- shared bootstrap: auth chrome + global keys; pages call this
// first, then their own init ----
function initShared(){
  buildAuthDom();
  renderAuthUI();
  document.addEventListener('keydown', e=>{
    if(e.key==='Escape'){
      closeChat('ask'); closeChat('feed'); closeNov(); closeLogin();
      $('umenu')?.remove();
    }
  });
  window.addEventListener('resize', ()=>renderMaps());
}
