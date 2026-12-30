import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api } from './api';
import './styles.css';

const today = () => {
  const d = new Date();
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
};
const stamp = value => new Date(value).toLocaleString('es-AR');
const dayLabel = value => new Date(value + 'T12:00:00').toLocaleDateString('es-AR');
const authorLabel = (value, id) => value ? (id ? value : value + ' (nombre anterior, sin cuenta verificada)') : 'Persona desconocida';
const frequencies = { once: 'Puntual', daily: 'Cada día', weekly: 'Cada semana' };

// Keep the invitation code in the fragment, which is not sent with HTTP page requests.
function invitationFromLocation() {
  const code = new URLSearchParams(window.location.hash.slice(1)).get('invite');
  return code ? code.trim().toUpperCase().slice(0, 32) : '';
}
function invitationLink(code) {
  const url = new URL(window.location.pathname, window.location.origin);
  url.hash = new URLSearchParams({ invite: code }).toString();
  return url.href;
}
function clearInvitationLocation() {
  if (new URLSearchParams(window.location.hash.slice(1)).has('invite')) {
    window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search);
  }
}


function NameForm({ label, onSave, busy }) {
  const [name, setName] = useState('');
  return <form className="inline-form" onSubmit={async e => {
    e.preventDefault();
    if (await onSave(name.trim())) setName('');
  }}>
    <label>{label}<input required maxLength={100} value={name} onChange={e => setName(e.target.value)} placeholder={label}/></label>
    <button disabled={busy || !name.trim()} type="submit">Crear</button>
  </form>;
}

function History({ task, kind, code, revision }) {
  const [events, setEvents] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setEvents(null);
    setError('');
    api('/' + kind + '/' + task.id + '/history', { code, signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setEvents(data); })
      .catch(e => { if (e.name !== 'AbortError' && !controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [task.id, kind, code, revision]);
  const creation = kind === 'items' ? events?.find(e => e.event_type === 'created') : null;
  const changes = events?.filter(e => e.event_type !== 'created');
  return <div className="history" aria-live="polite">
    <strong>Historial · {task.title}</strong>
    {kind === 'items' && <p className="history-creation">Anotado por {authorLabel(creation?.actor || task.created_by,creation?.actor_id || task.created_by_id)}
      {(creation?.changed_at || task.created_at) && <> el {stamp(creation?.changed_at || task.created_at)}</>}
    </p>}
    {error && <p role="alert">{error}</p>}
    {!events && !error && <p>Cargando historial.</p>}
    {changes?.length === 0 && <p>Todavía no hay cambios.</p>}
    {changes?.length > 0 && <ol>{changes.map((e, i) => <li key={i}>
      {e.event_type === 'updated' ? 'Tarea editada' : e.event_type === 'deleted' ? 'Eliminada' : e.completed ? 'Marcada' : 'Desmarcada'} el {stamp(e.changed_at)} por {authorLabel(e.actor,e.actor_id)}
      {e.event_type === 'updated' && e.quantity != null && <span>{e.title ? e.title + ' · ' : ''}{quantityLabel(e.quantity, e.unit)}</span>}
      <span>{e.occurrence_date ? <>Ocurrencia: {dayLabel(e.occurrence_date)}</> : null}</span>
    </li>)}</ol>}
  </div>;
}

function BoardForm({ onSave, busy }) {
  const [name, setName] = useState('');
  const [kind, setKind] = useState('simple');
  return <form className="board-form" onSubmit={async e => {
    e.preventDefault();
    if (await onSave({ name: name.trim(), kind })) setName('');
  }}>
    <label>Nuevo tablero<input required maxLength={100} value={name} disabled={busy} onChange={e => setName(e.target.value)}/></label>
    <label>Tipo de tablero<select value={kind} disabled={busy} onChange={e => setKind(e.target.value)}>
      <option value="simple">Tablero simple · una lista</option>
      <option value="multiple">Tablero con varias listas</option>
      <option value="calendarized">Tablero calendarizado</option>
    </select></label>
    <button disabled={busy || !name.trim()}>Crear tablero</button>
  </form>;
}

function useRemote(path, code, revision) {
  const [state, setState] = useState({ data: [], loading: true, error: '', identity: null });
  const identity = path ? JSON.stringify([path,code]) : null;
  useEffect(() => {
    const controller = new AbortController();
    setState(old => ({ data: old.identity === identity ? old.data : [], loading: !!path, error: '', identity }));
    if (path) api(path, { code, signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setState({ data, loading: false, error: '', identity }); })
      .catch(e => { if (e.name !== 'AbortError') setState({ data: [], loading: false, error: e.message, identity }); });
    return () => controller.abort();
  }, [path, code, revision]);
  return state.identity === identity ? state : {data: [], loading: !!path, error: ''};
}

function Status({ loading, error }) {
  return <>{loading && <p role="status">Cargando…</p>}{error && <p className="error" role="alert">{error}</p>}</>;
}

const normalizeSearch = value => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('es-AR');
function useBoardLayout() {
  const [wide, setWide] = useState(() => window.matchMedia('(min-width: 960px)').matches);
  const [preference, setPreference] = useState(() => {
    try { return localStorage.getItem('uruk-layout') === 'list' ? 'list' : 'board'; }
    catch { return 'board'; }
  });
  useEffect(() => {
    const media = window.matchMedia('(min-width: 960px)');
    const update = () => setWide(media.matches);
    media.addEventListener('change', update); return () => media.removeEventListener('change', update);
  }, []);
  const choose = mode => { setPreference(mode); try {localStorage.setItem('uruk-layout',mode);} catch {} };
  return {wide, boardMode: wide && preference === 'board', choose};
}
function ViewSwitch({layout}) {
  return layout.wide && <div className="view-switch" role="group" aria-label="Vista del tablero">
    <button type="button" aria-pressed={layout.boardMode} onClick={()=>layout.choose('board')}><span aria-hidden="true">▥</span> Tablero</button>
    <button type="button" aria-pressed={!layout.boardMode} onClick={()=>layout.choose('list')}><span aria-hidden="true">☰</span> Lista</button>
  </div>;
}
function SearchTools({query, setQuery, sort, setSort, calendar=false}) {
  return <div className="search-tools">
    <label className="search-field"><span aria-hidden="true">⌕</span><input type="search" aria-label={calendar?'Buscar eventos':'Buscar tareas'} placeholder={calendar?'Buscar eventos':'Buscar tareas'} value={query} onChange={e=>setQuery(e.target.value)}/></label>
    <label className="sort-field"><span className="sr-only">Ordenar por</span><select value={sort} onChange={e=>setSort(e.target.value)} aria-label="Ordenar por">{calendar?<><option value="default">Fecha ↑</option><option value="reverse">Fecha ↓</option></>:<><option value="default">Antiguas</option><option value="reverse">Recientes</option><option value="title">Nombre A–Z</option></>}</select></label>
  </div>;
}
function WorkflowLane({status,label,count,children,empty,loading}) {
  return <section className={'workflow-lane lane-'+status} aria-label={label}>
    <header className="lane-heading"><h3><span className="lane-dot" aria-hidden="true"/>{label}</h3><span className="lane-count">{count}</span></header>
    <div className="tasks">{children}</div>
    {!loading && count===0 && <p className="lane-empty">{empty}</p>}
  </section>;
}

const quantityLabel = (quantity = 1, unit = 'Un') =>
  new Intl.NumberFormat('es-AR', {maximumFractionDigits: 12}).format(quantity ?? 1) + ' ' + (unit || 'Un');

function ItemHistoryPanel({ item, code, revision, close, inline = false }) {
  const panel = useRef(null);
  useEffect(() => {
    if (inline) panel.current?.scrollIntoView({block:'nearest'});
  }, [item.id, inline]);
  return <section className={inline ? 'item-history-inline' : 'item-history-panel'} ref={panel} aria-label={'Historial de ' + item.title}>
    <div className="item-history-header"><h3>Actividad</h3><button type="button" className="text-button" onClick={close}>Cerrar historial</button></div>
    <History task={item} kind="items" code={code} revision={revision}/>
  </section>;
}

// Horizontal gestures complement the checkbox, never replace it. Vertical touch
// scrolling stays native, and a short, diagonal or opposite swipe does nothing.
function ItemCard({ item, blocked, showHistory, historyOpen, children, complete, edit, remove }) {
  const [mode, setMode] = useState(null);
  const [draft, setDraft] = useState({title:'',quantity:'1',unit:'Un'});
  const amount=Number(draft.quantity);
  const valid=!!draft.title.trim() && draft.quantity.trim()!=='' && Number.isFinite(amount) &&
    amount>=(draft.unit==='Un'?1:0.001) && (draft.unit!=='Un' || Number.isInteger(amount));
  const startEdit=()=>{
    setDraft({title:item.title, quantity:String(item.quantity ?? 1), unit:item.unit || 'Un'});
    setMode('edit');
  };
  const pointer = useRef(null);
  const suppressClick = useRef(0);
  const [drag, setDrag] = useState(0);
  const right = !item.completed;
  const start = e => {
    if (!e.isPrimary) return;
    suppressClick.current = 0;
    if (blocked || mode || e.pointerType !== 'touch' || e.target.closest('button,input,a,select,textarea')) return;
    pointer.current = {id:e.pointerId,x:e.clientX,y:e.clientY,horizontal:false,cancelled:false};
  };
  const move = e => {
    const p = pointer.current;
    if (!p || p.id !== e.pointerId || p.cancelled) return;
    const dx=e.clientX-p.x, dy=e.clientY-p.y;
    if (!p.horizontal) {
      if (Math.abs(dy)>10 && Math.abs(dy)>=Math.abs(dx)) { p.cancelled=true; setDrag(0); return; }
      if (Math.abs(dx)<10 || Math.abs(dx)<Math.abs(dy)*1.25) return;
      p.horizontal=true;
      suppressClick.current=Date.now()+650;
    }
    const allowed=right ? Math.max(0,dx) : Math.min(0,dx);
    setDrag(Math.max(-104,Math.min(104,allowed)));
  };
  const finish = (e, cancelled = false) => {
    const p=pointer.current;
    if (!p || p.id!==e.pointerId) return;
    pointer.current=null;
    setDrag(0);
    if (p.horizontal) suppressClick.current=Date.now()+650;
    const dx=e.clientX-p.x, dy=e.clientY-p.y;
    if (!cancelled && !p.cancelled && p.horizontal && !blocked && Math.abs(dx)>=64 &&
        Math.abs(dx)>=Math.abs(dy)*1.4 && (right ? dx>0 : dx<0)) complete(!item.completed);
  };
  return <article className={'task item-card ' + (item.completed ? 'done' : '')} data-item-id={item.id}>
    <div className={'item-swipe ' + (right ? 'swipe-complete' : 'swipe-reopen')}
      onPointerDown={start} onPointerMove={move} onPointerUp={e=>finish(e)}
      onPointerCancel={e=>finish(e,true)}
      onClickCapture={e=>{ if(Date.now()<suppressClick.current){e.preventDefault();e.stopPropagation();suppressClick.current=0;} }}>
      <div className="swipe-feedback" aria-hidden="true">{drag!==0 && <span>{right?'✓ Hecho':'↶ Pendiente'}</span>}</div>
      <div className={'item-swipe-content' + (drag!==0?' dragging':'')} style={{transform:drag ? 'translateX('+drag+'px)' : undefined}}>
        <div className="item-main-row">
          <label className="task-check"><input type="checkbox" checked={item.completed} disabled={blocked}
            onChange={e=>complete(e.target.checked)}/><span>{item.title}</span></label>
          <span className="item-quantity" aria-label={'Cantidad: ' + quantityLabel(item.quantity,item.unit)}>{quantityLabel(item.quantity,item.unit)}</span>
        </div>
        {item.completed_at && <p className="muted">Realizado el {stamp(item.completed_at)} por {authorLabel(item.completed_by,item.completed_by_id)}</p>}
        <div className="item-actions">
          <button type="button" className="text-button" aria-expanded={historyOpen} onClick={showHistory}>Ver historial</button>
          <button type="button" className="text-button" aria-expanded={mode==='edit'} disabled={blocked || !!mode} onClick={startEdit}>Editar</button>
          <button type="button" className="text-button item-delete" aria-expanded={mode==='delete'} disabled={blocked || !!mode} onClick={()=>setMode('delete')}>Eliminar</button>
        </div>
      </div>
    </div>
    {mode==='edit' && <form className="item-edit-form" aria-label={'Editar ' + item.title} onSubmit={async e=>{
      e.preventDefault();
      if (!blocked && valid && await edit({title:draft.title.trim(),quantity:amount,unit:draft.unit})) setMode(null);
    }}>
      <label className="edit-title">Nombre<input name="edit-title" autoFocus required maxLength={200} value={draft.title} disabled={blocked}
        onChange={e=>setDraft(d=>({...d,title:e.target.value}))}/></label>
      <label>Cantidad<input name="edit-quantity" type="number" required step={draft.unit==='Un'?'1':'any'}
        min={draft.unit==='Un'?'1':'0.001'} inputMode={draft.unit==='Un'?'numeric':'decimal'} value={draft.quantity}
        disabled={blocked} onChange={e=>setDraft(d=>({...d,quantity:e.target.value}))}/></label>
      <label>Unidad<select name="edit-unit" value={draft.unit} disabled={blocked} onChange={e=>setDraft(d=>({...d,unit:e.target.value}))}>
        <option value="Un">Un</option><option value="Kg">Kg</option><option value="Gr">Gr</option>
      </select></label>
      <div className="edit-controls"><button type="button" className="secondary" disabled={blocked} onClick={()=>setMode(null)}>Cancelar</button>
        <button type="submit" disabled={blocked || !valid}>Guardar cambios</button></div>
    </form>}
    {mode==='delete' && <div className="item-delete-confirm" role="group" aria-label={'Eliminar ' + item.title}>
      <p>¿Eliminar <strong>{item.title}</strong> para todos los miembros de la sala?</p>
      <div className="edit-controls"><button type="button" className="secondary" disabled={blocked} onClick={()=>setMode(null)}>Cancelar</button>
        <button type="button" className="danger-button" disabled={blocked} onClick={async()=>{if(await remove()) setMode(null);}}>Confirmar eliminación</button></div>
    </div>}
    {children}
  </article>;
}

function ListView({ list, code, revision, busy, action, refresh }) {
  const { data: items, loading, error } = useRemote('/lists/' + list.id + '/items', code, revision);
  const [tab, setTab] = useState('pending');
  const [title, setTitle] = useState('');
  const [quantity,setQuantity] = useState('1');
  const [unit,setUnit] = useState('Un');
  const [history, setHistory] = useState(null);
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState('default');
  const layout = useBoardLayout();
  const blocked = busy || loading;
  const amount=Number(quantity);
  const validQuantity=quantity.trim()!=='' && Number.isFinite(amount) && amount>=(unit==='Un'?1:0.001) && (unit!=='Un' || Number.isInteger(amount));
  const matching = items.filter(item=>normalizeSearch(item.title).includes(normalizeSearch(query.trim())));
  const ordered = [...matching].sort((a,b)=>sort==='title'?a.title.localeCompare(b.title,'es-AR'):sort==='reverse'?b.id-a.id:a.id-b.id);
  const pending = ordered.filter(item=>!item.completed), done=ordered.filter(item=>item.completed);
  const visible = tab==='pending'?pending:done;
  const selected = history == null ? null : items.find(item=>item.id===history);
  const closeHistory=()=>setHistory(null);
  const historyPanel = (item,inline) => <ItemHistoryPanel key={item.id} item={item} code={code} revision={revision} close={closeHistory} inline={inline}/>;
  const itemCard = item => <ItemCard key={item.id} item={item} blocked={blocked}
    historyOpen={selected?.id===item.id} showHistory={()=>setHistory(selected?.id===item.id?null:item.id)}
    edit={body=>action(()=>api('/items/' + item.id, {code,method:'PATCH',body}))}
    remove={async()=>{const ok=await action(()=>api('/items/' + item.id,{code,method:'DELETE'}));if(ok && selected?.id===item.id) closeHistory();return ok;}}
    complete={completed=>{ if(!blocked && completed!==item.completed) action(()=>api('/items/' + item.id + '/completion', {code,method:'PUT',body:{completed}})); }}>
    {!layout.boardMode && selected?.id===item.id && historyPanel(item,true)}
  </ItemCard>;
  return <section className="panel main-panel" aria-busy={loading}>
    <div className="section-header">
      <div><p className="eyebrow">TAREAS COMPARTIDAS</p><h2>{list.name}</h2></div>
      <div className="view-actions"><ViewSwitch layout={layout}/><button className="secondary refresh-button" disabled={blocked} onClick={refresh}>Actualizar</button></div>
    </div>
        {!layout.boardMode && <div className="list-tabs" role="tablist" aria-label="Estado de los elementos">
          {[['pending', 'Pendientes'], ['done', 'Hechos']].map(([value, label]) =>
            <button key={value} id={'tab-' + value} role="tab" aria-label={label} data-tab={value} aria-selected={tab === value}
              aria-controls="list-panel" tabIndex={tab === value ? 0 : -1}
              onClick={() => setTab(value)}
              onKeyDown={e => {
                if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
                  e.preventDefault();
                  const next = e.key === 'Home' ? 'pending' : e.key === 'End' ? 'done' : tab === 'pending' ? 'done' : 'pending';
                  setTab(next); document.getElementById('tab-' + next)?.focus();
                }
              }}>{label} <span className="tab-count">{items.filter(item => item.completed === (value === 'done')).length}</span></button>)}
        </div>}
    <Status loading={loading} error={error}/>

    <div className="task-toolbar item-toolbar"><SearchTools {...{query,setQuery,sort,setSort}}/>
    <form className="item-form task-form quantity-form" onSubmit={async e => {
      e.preventDefault();
      if (!validQuantity || !title.trim() || blocked) return;
      if (await action(() => api('/lists/' + list.id + '/items', { code, method: 'POST', body: { title: title.trim(), quantity:amount, unit } }))) {
        setTitle(''); setQuantity('1'); setUnit('Un'); setTab('pending'); setQuery('');
      }
    }}>
      <label className="item-title-field"><span className="sr-only">¿Qué querés anotar?</span><input name="title" required maxLength={200} disabled={busy} value={title} onChange={e => setTitle(e.target.value)} placeholder="¿Qué falta?"/></label>
      <label className="item-qty-field"><span className="sr-only">Cantidad</span><input type="number" name="quantity" aria-label="Cantidad" inputMode={unit==='Un'?'numeric':'decimal'} required min={unit==='Un'?'1':'0.001'} step={unit==='Un'?'1':'any'} disabled={busy} value={quantity} onChange={e=>setQuantity(e.target.value)}/></label>
      <label className="item-unit-field"><span className="sr-only">Unidad</span><select name="unit" aria-label="Unidad" disabled={busy} value={unit} onChange={e=>setUnit(e.target.value)}>
        <option value="Un">Un</option><option value="Kg">Kg</option><option value="Gr">Gr</option>
      </select></label>
      <button aria-label="Agregar elemento" disabled={blocked || !title.trim() || !validQuantity}>＋ Agregar</button>
    </form></div>
    <p className="swipe-hint">{tab==='done'?'Deslizá hacia la izquierda para volver a pendientes.':'Deslizá hacia la derecha para marcar como hecho.'}</p>
    {layout.boardMode ? <div className={'workflow-lanes two-lanes'+(selected?' with-item-history':'')} aria-label="Tareas por estado">
      <WorkflowLane status="pending" label="Pendientes" count={pending.length} loading={loading} empty={query?'Sin coincidencias':'Todo al día. Agregá una tarea arriba.'}>{pending.map(itemCard)}</WorkflowLane>
      <WorkflowLane status="done" label="Hechos" count={done.length} loading={loading} empty={query?'Sin coincidencias':'Las tareas completadas aparecen acá.'}>{done.map(itemCard)}</WorkflowLane>
      {selected && historyPanel(selected,false)}
    </div> : <div id="list-panel" role="tabpanel" aria-labelledby={'tab-' + tab}>
      {selected && !visible.some(item=>item.id===selected.id) && historyPanel(selected,true)}
      {!loading && !error && !visible.length && <p className="empty-small">{query?'No hay coincidencias.':tab === 'done' ? 'Todavía no hay elementos hechos.' : 'No hay pendientes. ¡Todo al día!'}</p>}
      <div className="tasks">{visible.map(itemCard)}</div>
    </div>}
  </section>;
}

function EventsView({ board, onBack, code, revision, busy, action, refresh }) {
  const [day, setDay] = useState(today);
  const [history, setHistory] = useState(null);
  const { data: events, loading, error } = useRemote('/events?start=' + day + '&end=' + day, code, revision);
  const blocked = busy || loading;
  const occurrences = events.flatMap(task => task.occurrences.map(o => ({ task, ...o })));
  return <section className="panel main-panel" aria-busy={loading}>
    <button className="text-button" onClick={onBack}>‹ Volver a las listas calendarizadas</button>
    <div className="section-header"><div><p className="eyebrow">TABLERO CALENDARIZADO · {board.name}</p><h2>Eventos anteriores</h2></div><button className="secondary" disabled={blocked} onClick={refresh}>Actualizar</button></div>
    <p className="muted">Los eventos de versiones anteriores conservan sus marcas, origen e historial. Para programar nuevas actividades, volvé a las listas calendarizadas.</p>
    <div className="date-row"><label>Fecha de las recurrentes<input required type="date" disabled={busy} value={day} onChange={e => { if (e.target.value) setDay(e.target.value); }}/></label><p>{occurrences.filter(o => o.completed).length} de {occurrences.length} realizados</p></div>
    <p className="muted">Los eventos puntuales se muestran siempre. Cambiá la fecha para ver otras ocurrencias.</p>
    <Status loading={loading} error={error}/>
    {!loading && !error && !occurrences.length && <p className="empty-small">No hay eventos para esta fecha.</p>}
    <div className="tasks">{occurrences.map(o => <article className={'task ' + (o.completed ? 'done' : '')} key={o.task.id + o.date}>
      <label className="task-check"><input type="checkbox" checked={o.completed} disabled={blocked}
        onChange={e => { const completed = e.target.checked; action(() => api('/events/' + o.task.id + '/occurrences/' + o.date, { code, method: 'PUT', body: { completed } })); }}/><span>{o.task.title}</span></label>
      <div className="task-meta"><span className="tag">{frequencies[o.task.recurrence]}</span><span>{dayLabel(o.date)}</span></div>
      {o.task.source_list_name && <p className="muted">Origen: {o.task.source_board_name} / {o.task.source_list_name}</p>}
      <p className="muted">Creado por {authorLabel(o.task.created_by,o.task.created_by_id)}</p>
      <p className="muted">{o.completed_at ? 'Realizado el ' + stamp(o.completed_at) + ' por ' + authorLabel(o.completed_by,o.completed_by_id) : 'Pendiente'}</p>
      <button className="text-button" aria-expanded={history?.id === o.task.id} onClick={() => setHistory(history?.id === o.task.id ? null : o.task)}>Ver historial</button>
    </article>)}</div>
    {events.filter(t => !t.occurrences.length).map(t => <div className="inactive-task" key={t.id}>
      <span>{t.title} · {frequencies[t.recurrence]} · desde {dayLabel(t.start_date)}. Sin ocurrencia en esta fecha.</span>
      <span>Creado por {authorLabel(t.created_by,t.created_by_id)}</span>
      {t.source_list_name && <span>Origen: {t.source_board_name} / {t.source_list_name}</span>}
      <button className="text-button" onClick={() => setHistory(t)}>Ver historial</button>
    </div>)}
    {history && <><button className="text-button" onClick={() => setHistory(null)}>Cerrar historial</button><History task={history} kind="events" code={code} revision={revision}/></>}
  </section>;
}


const weekdayLabels = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];
const responseLabels = { pending: 'Pendiente', accepted: 'Aceptado', rejected: 'Rechazado' };
const monthLabel = (year, month) => new Intl.DateTimeFormat('es-AR', { month: 'long', year: 'numeric' }).format(new Date(year, month - 1, 15));
const dateWeekday = value => new Intl.DateTimeFormat('es-AR', { weekday: 'short', day: 'numeric', month: 'short' }).format(new Date(value + 'T12:00:00'));

function CalendarHistory({ occurrence, title, code, revision }) {
  const { data, loading, error } = useRemote('/calendar-events/' + occurrence.event_id + '/occurrences/' + occurrence.date + '/history', code, revision);
  return <div className="history" aria-live="polite"><strong>Historial · {title} · {dayLabel(occurrence.date)}</strong>
    <Status loading={loading} error={error}/>
    {!loading && !error && !data.length && <p>Sin cambios registrados.</p>}
    {!!data.length && <ol>{data.map((h, i) => <li key={i}>{responseLabels[h.status]} el {stamp(h.changed_at)} por {authorLabel(h.actor,h.actor_id)}</li>)}</ol>}
  </div>;
}

function CalendarView({ board, code, revision, busy, action, refresh }) {
  const [archived, setArchived] = useState(false);
  const calendarPath = '/boards/' + board.id + '/calendar';
  const [period, setPeriod] = useState(today().slice(0, 7));
  const [tab, setTab] = useState('pending');
  const [filter, setFilter] = useState('all');
  const [history, setHistory] = useState(null);
  const [title, setTitle] = useState('');
  const [recurrence, setRecurrence] = useState('once');
  const [startDate, setStartDate] = useState(today);
  const [endDate, setEndDate] = useState('');
  const [weekdays, setWeekdays] = useState([]);
  const [eventFormOpen, setEventFormOpen] = useState(false);
  const [query,setQuery] = useState('');
  const [sort,setSort] = useState('default');
  const layout=useBoardLayout();
  const [year, month] = period.split('-').map(Number);
  const schedule = useRemote(calendarPath + '/month?year=' + year + '&month=' + month, code, revision);
  const counts = schedule.data?.counts || { planned: 0, pending: 0, accepted: 0, rejected: 0 };
  const occurrences = schedule.data?.occurrences || [];
  const matched=occurrences.filter(o=>normalizeSearch(o.title).includes(normalizeSearch(query.trim())));
  const ordered=sort==='reverse'?[...matched].reverse():matched;
  const visible = ordered.filter(o => tab === 'pending' ? o.status === 'pending' : o.status !== 'pending' && (filter === 'all' || o.status === filter));
  const events = schedule.data?.events || [];
  const blocked = busy || schedule.loading;
  function shift(offset) {
    const d = new Date(year, month - 1 + offset, 15);
    setPeriod(d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0')); setHistory(null);
  }
  async function respond(o, status) {
    await action(() => api('/calendar-events/' + o.event_id + '/occurrences/' + o.date, { code, method: 'PUT', body: { status } }));
  }
  const eventFor = id => events.find(e => e.id === id);
  const eventCard = o => {
        const event = eventFor(o.event_id);
        return <article className={'task calendar-occurrence ' + (o.status === 'accepted' ? 'done' : '')} key={o.event_id + ':' + o.date}>
          <div className="calendar-occurrence-heading"><div><strong>{event?.title || o.title}</strong><p className="muted">{dateWeekday(o.date)}</p></div><span className={'status-chip '+o.status}>{responseLabels[o.status]}</span></div>
          {event?.created_by && <p className="muted">Planificado por {authorLabel(event.created_by,event.created_by_id)}</p>}
          {o.changed_by && <p className="muted">Último cambio: {authorLabel(o.changed_by,o.changed_by_id)}{o.changed_at ? ' · '+stamp(o.changed_at) : ''}</p>}
          <div className="calendar-actions">
            {o.status !== 'accepted' && <button disabled={blocked} onClick={() => respond(o,'accepted')}>Aceptar</button>}
            {o.status !== 'rejected' && <button className="secondary reject-button" disabled={blocked} onClick={() => respond(o,'rejected')}>Rechazar</button>}
            {o.status !== 'pending' && <button className="text-button" disabled={blocked} onClick={() => respond(o,'pending')}>Volver a pendiente</button>}
          </div>
          <button className="text-button" aria-expanded={history?.event_id === o.event_id && history?.date === o.date}
            onClick={() => setHistory(history?.event_id === o.event_id && history?.date === o.date ? null : o)}>Ver historial</button>
          {history?.event_id === o.event_id && history?.date === o.date && <CalendarHistory occurrence={o} title={event?.title || o.title} code={code} revision={revision}/>}
        </article>;
  };
  if (archived && board.has_legacy_events) return <EventsView board={board} onBack={() => setArchived(false)} {...{code, revision, busy, action, refresh}}/>;
  return <section className="panel main-panel calendar-view" aria-busy={schedule.loading}>
    <div className="section-header"><div><p className="eyebrow">TABLERO CALENDARIZADO</p><h2>{board.name}</h2></div><div className="view-actions"><ViewSwitch layout={layout}/><button className="secondary refresh-button" disabled={busy || schedule.loading} onClick={refresh}>Actualizar</button></div></div>
    {board.has_legacy_events && <button className="secondary legacy-events-nav" disabled={busy} onClick={() => setArchived(true)}>Eventos anteriores</button>}

    <div className="calendar-content">
      <div className="calendar-toolbar">
      <SearchTools {...{query,setQuery,sort,setSort}} calendar/>
      <details className="calendar-add-event" open={eventFormOpen} onToggle={e => setEventFormOpen(e.currentTarget.open)}><summary>＋ Programar evento</summary>
        <form className="calendar-form task-form" onSubmit={async e => {
          e.preventDefault();
          if (await action(() => api(calendarPath + '/events', { code, method: 'POST', body: { title: title.trim(), start_date: startDate, end_date: recurrence === 'once' || !endDate ? null : endDate, recurrence, weekdays: recurrence === 'weekly' ? weekdays : [] } }))) {
            setTitle(''); setPeriod(startDate.slice(0,7)); setTab('pending'); setHistory(null); setEventFormOpen(false); setQuery('');
          }
        }}>
          <label>Actividad<input required maxLength={200} value={title} disabled={busy} onChange={e => setTitle(e.target.value)} placeholder="Ej. Kinesiología"/></label>
          <label>Frecuencia<select value={recurrence} onChange={e => setRecurrence(e.target.value)} disabled={busy}><option value="once">Una vez</option><option value="daily">Todos los días</option><option value="weekly">Días de la semana</option></select></label>
          {recurrence === 'weekly' && <fieldset><legend>Días de la semana</legend><div className="calendar-weekdays">{weekdayLabels.map((label, i) => <label key={i} className="weekday-option"><input type="checkbox" checked={weekdays.includes(i)} disabled={busy} onChange={e => setWeekdays(old => e.target.checked ? [...old,i].sort((a,b)=>a-b) : old.filter(v=>v!==i))}/>{label}</label>)}</div></fieldset>}
          <div className="form-row"><label>Desde<input type="date" required value={startDate} disabled={busy} onChange={e => setStartDate(e.target.value)}/></label>
            {recurrence !== 'once' && <label>Hasta (opcional)<input type="date" min={startDate} value={endDate} disabled={busy} onChange={e => setEndDate(e.target.value)}/></label>}</div>
          <button disabled={blocked || !title.trim() || !startDate || (recurrence === 'weekly' && !weekdays.length) || (recurrence !== 'once' && endDate && endDate < startDate)}>Guardar evento</button>
        </form>
      </details></div>
      <div className="calendar-month-nav" aria-label="Mes de las ocurrencias"><button className="secondary" aria-label="Mes anterior" disabled={busy} onClick={() => shift(-1)}>‹</button><strong>{monthLabel(year, month)}</strong><button className="secondary" aria-label="Mes siguiente" disabled={busy} onClick={() => shift(1)}>›</button></div>
      <Status loading={schedule.loading} error={schedule.error}/>
      {!schedule.loading && !schedule.error && <div className="calendar-summary" aria-label="Resumen del mes">
        <div><strong>{counts.planned}</strong><span>Planificados</span></div>
        <div className="accepted"><strong>{counts.accepted}</strong><span>Aceptados</span></div>
        <div className="rejected"><strong>{counts.rejected}</strong><span>Rechazados</span></div>
        <div><strong>{counts.pending}</strong><span>Pendientes</span></div>
      </div>}
      {layout.boardMode ? <div className="workflow-lanes three-lanes" aria-label="Eventos por estado">
      {['pending','accepted','rejected'].map(status=>{
        const lane=ordered.filter(o=>o.status===status);
        return <WorkflowLane key={status} status={status} label={status==='pending'?'Pendientes':status==='accepted'?'Aceptados':'Rechazados'} count={lane.length} loading={schedule.loading} empty={query?'Sin coincidencias':'No hay eventos en este estado.'}>{lane.map(eventCard)}</WorkflowLane>;
      })}
      </div> : <>
      <div className="list-tabs" role="tablist" aria-label="Estado del calendario">
        {[['pending','Pendientes'],['done','Hechos']].map(([value,label]) =>
          <button key={value} id={'calendar-tab-'+value} role="tab" aria-selected={tab===value} aria-controls="calendar-results" tabIndex={tab===value?0:-1}
            onClick={() => {setTab(value);setHistory(null);}}
            onKeyDown={e => {
              if (['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) {
                e.preventDefault(); const next=e.key==='Home'?'pending':e.key==='End'?'done':tab==='pending'?'done':'pending';
                setTab(next);setHistory(null);document.getElementById('calendar-tab-'+next)?.focus();
              }
            }}>{label}</button>)}
      </div>
      <div id="calendar-results" role="tabpanel" aria-labelledby={'calendar-tab-'+tab}>
      {tab === 'done' && <label>Mostrar<select value={filter} onChange={e => setFilter(e.target.value)}><option value="all">Aceptados y rechazados</option><option value="accepted">Solo aceptados</option><option value="rejected">Solo rechazados</option></select></label>}
      {!schedule.loading && !schedule.error && !visible.length && <p className="empty-small">No hay eventos en esta vista. Podés programar uno arriba o cambiar de mes.</p>}
      <div className="tasks">{visible.map(eventCard)}</div>
      </div></>}
    </div>
  </section>;
}

function RenameControl({ kind, name, busy, onSave }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(name);
  const label = 'Editar nombre ' + (kind === 'room' ? 'de sala' : 'del tablero');
  if (!editing) return <button className="secondary rename-toggle" type="button" disabled={busy} onClick={() => {setValue(name);setEditing(true);}}>{label}</button>;
  return <form className={'rename-form rename-' + kind} onSubmit={async e => {
    e.preventDefault();
    if (value.trim() && await onSave(value.trim())) setEditing(false);
  }}>
    <label>{kind === 'room' ? 'Nuevo nombre de la sala' : 'Nuevo nombre del tablero'}<input required maxLength={100} value={value} onChange={e => setValue(e.target.value)} disabled={busy}/></label>
    <div className="rename-actions"><button disabled={busy || !value.trim() || value.trim() === name}>Guardar nombre</button><button className="secondary" type="button" disabled={busy} onClick={() => setEditing(false)}>Cancelar</button></div>
  </form>;
}

function Workspace({ room, actor, leave, onRoomRename }) {
  const [board, setBoard] = useState(null);
  const [list, setList] = useState(null);
  const [creatingBoard, setCreatingBoard] = useState(false);
  const [creatingList, setCreatingList] = useState(false);
  const [roomToolsOpen, setRoomToolsOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const roomInfo = useRemote('/room', room.code, revision);
  const roomPermission = useRemote('/room/permissions', room.code, 0);
  const canRename = roomPermission.data?.can_rename === true;
  const roomName = roomInfo.data?.name || room.name;
  const boards = useRemote('/boards', room.code, revision);
  const lists = useRemote(board?.kind === 'multiple' ? '/boards/' + board.id + '/lists' : '', room.code, revision);
  useEffect(() => {
    if (!boards.loading && board?.id) {
      const updated = boards.data.find(b => b.id === board.id);
      if (updated && updated.name !== board.name) {
        setBoard(updated);
        if (updated.kind === 'simple') setList({ id: updated.list_id, name: updated.name });
      }
    }
  }, [boards.data, boards.loading, board?.id, board?.name]);
  const refresh = () => setRevision(v => v + 1);
  useEffect(() => {
    let last = 0;
    const onFocus = () => { if (!document.hidden && Date.now()-last > 1000) { last=Date.now(); setRevision(v => v + 1); } };
    window.addEventListener('focus', onFocus); document.addEventListener('visibilitychange', onFocus);
    return () => { window.removeEventListener('focus', onFocus); document.removeEventListener('visibilitychange', onFocus); };
  }, []);
  const [copied, setCopied] = useState('');
  const [showLink, setShowLink] = useState(false);
  const link = invitationLink(room.code);
  async function copyInvitation(kind) {
    const value = kind === 'link' ? link : room.code;
    try { await navigator.clipboard.writeText(value); setCopied(kind); }
    catch {
      setCopied('');
      if (kind === 'link') setShowLink(true);
      else setError('No se pudo copiar. Seleccioná el código manualmente.');
    }
  }
  async function shareInvitation() {
    if (typeof navigator.share !== 'function') return copyInvitation('link');
    try {
      await navigator.share({ title: 'Uruk', text: 'Te invito a mi sala de Uruk.', url: link });
    } catch (e) { if (e.name !== 'AbortError') await copyInvitation('link'); }
  }
  function selectBoard(b) {
    setBoard(b); setError(''); setCreatingBoard(false); setCreatingList(false); setRoomToolsOpen(false);
    if (window.matchMedia('(max-width: 759px)').matches) window.scrollTo(0, 0);
    setList(b.kind === 'simple' ? { id: b.list_id, name: b.name } : null);
  }
  async function action(fn) {
    setBusy(true); setError(''); setNotice('');
    try { await fn(); refresh(); setNotice('Cambios guardados'); return true; }
    catch (e) { setError(e.message); return false; }
    finally { setBusy(false); }
  }
  const props = { code: room.code, revision, busy, action, refresh };
  return <main className="room-surface">
    <header className="room-header"><div><h1>{roomName}</h1><p className="muted"><span className="sr-only">Estás usando esta sala como </span><strong>{actor}</strong></p></div><button className="secondary" disabled={busy} aria-label="Volver a mis salas" onClick={leave}>‹ Mis salas</button></header>
    <details className="room-tools" open={roomToolsOpen} onToggle={e => setRoomToolsOpen(e.currentTarget.open)}><summary>Invitar y opciones de sala</summary>
    {canRename && <div className="room-rename-control"><RenameControl kind="room" name={roomName} busy={busy} onSave={name => action(async () => {
      const updated = await api('/room/name', { code: room.code, method: 'PUT', body: { name } });
      onRoomRename(updated);
    })}/></div>}
    <section className="invite"><div><strong>Invitá a esta sala</strong><p>Compartí el enlace o el código con personas de confianza.</p></div><div className="invite-actions"><code aria-label="Código de invitación">{room.code}</code><button className="secondary" onClick={() => copyInvitation('code')}>{copied === 'code' ? 'Código copiado' : 'Copiar código'}</button><button className="secondary" onClick={() => copyInvitation('link')}>{copied === 'link' ? 'Enlace copiado' : 'Copiar enlace'}</button>{typeof navigator.share === 'function' && <button className="secondary" onClick={shareInvitation}>Compartir enlace</button>}</div>
      <details className="invite-link-details" open={showLink} onToggle={e => setShowLink(e.currentTarget.open)}><summary>Ver enlace de invitación</summary><label>Enlace de invitación<input readOnly value={link} onFocus={e => e.target.select()}/></label></details>
    </section>
    </details>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="sr-only" role="status">{busy ? 'Guardando…' : notice}</div>
    <div className={'workspace ' + (board ? 'has-board' : 'room-overview') + (list ? ' has-list' : '')}>
      <aside className="panel workspace-nav">
        {board && <button className="secondary mobile-back" disabled={busy} onClick={() => { setBoard(null); setList(null); setError(''); window.scrollTo(0,0); }}>‹ Tableros</button>}
        {board?.kind === 'multiple' && list && <button className="secondary mobile-back" disabled={busy} onClick={() => { setList(null); window.scrollTo(0,0); }}>‹ Listas</button>}
        <div className="board-directory">
        <h2>Tableros</h2>
        <Status loading={boards.loading} error={boards.error}/>
        <nav aria-label="Tableros">{boards.data.map(b => <button key={b.id} disabled={busy} className={'nav-item ' + (board?.id === b.id ? 'selected' : '')}
          aria-pressed={board?.id === b.id} onClick={() => selectBoard(b)}>{b.name}<small>{b.kind === 'simple' ? 'Una lista' : b.kind === 'calendarized' ? 'Calendarizado' : 'Varias listas'}</small></button>)}</nav>
        {!boards.loading && !boards.error && !boards.data.length && <p className="muted">Creá tu primer tablero.</p>}
        <details className="create-board" open={creatingBoard} onToggle={e => setCreatingBoard(e.currentTarget.open)}><summary>＋ Nuevo tablero</summary>
        <BoardForm busy={busy || boards.loading} onSave={body => action(async () => {
          const b = await api('/boards', { code: room.code, method: 'POST', body }); selectBoard(b);
        })}/>
        </details></div>
        {canRename && board && <details key={board.id} className="board-tools"><summary>Opciones del tablero</summary><RenameControl key={board.id} kind="board" name={board.name} busy={busy} onSave={name => action(async () => {
          const updated = await api('/boards/' + board.id + '/name', { code: room.code, method: 'PUT', body: { name } });
          setBoard(updated);
          if (updated.kind === 'simple') setList({ id: updated.list_id, name: updated.name });
        })}/></details>}
        {board?.kind === 'multiple' && <div className="list-directory">
          <h2>Listas de {board.name}</h2><Status loading={lists.loading} error={lists.error}/>
          <nav aria-label="Listas">{lists.data.map(l => <button key={l.id} disabled={busy} className={'nav-item ' + (list?.id === l.id ? 'selected' : '')} aria-pressed={list?.id === l.id} onClick={() => { setList(l); setError(''); setCreatingList(false); if (window.matchMedia('(max-width: 759px)').matches) window.scrollTo(0,0); }}>{l.name}</button>)}</nav>
          <details className="create-list" open={creatingList} onToggle={e => setCreatingList(e.currentTarget.open)}><summary>＋ Nueva lista</summary><NameForm key={board.id} label="Nueva lista" busy={busy || lists.loading} onSave={name => action(async () => {
            setList(await api('/boards/' + board.id + '/lists', { code: room.code, method: 'POST', body: { name } })); setCreatingList(false); if (window.matchMedia('(max-width: 759px)').matches) window.scrollTo(0,0);
          })}/></details>
        </div>}
      </aside>
      {board?.kind === 'calendarized' ? <CalendarView key={board.id} board={boards.data.find(b => b.id === board.id) || board} {...props}/> : list ? <ListView key={list.id} list={list} {...props}/> :
        <section className="panel main-panel" aria-busy={boards.loading || lists.loading}>
          <div className="section-header"><h2>{board?.name || 'Un lugar para organizarse'}</h2><button className="secondary" disabled={busy || boards.loading || lists.loading} onClick={refresh}>Actualizar</button></div>
          <div className="empty"><span aria-hidden="true">✓</span><h3>Lo que hacemos en común</h3><p>{board ? 'Elegí o creá una lista para anotar elementos.' : 'Elegí o creá un tablero. Para fechas y rutinas, creá uno calendarizado.'}</p></div>
        </section>}
    </div>
  </main>;
}

function AuthForm({ onAuth, busy, invited = false }) {
  const [register, setRegister] = useState(invited);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  return <section className="panel auth-panel">
    <h2>{register ? 'Creá tu cuenta' : 'Iniciá sesión'}</h2>
    <p className="muted">Tu usuario es único, aunque otras personas tengan el mismo nombre.</p>
    <form className="auth-form" onSubmit={async e => {
      e.preventDefault();
      if (await onAuth(register, { username: username.trim(), password, ...(register ? { display_name: displayName.trim() } : {}) })) setPassword('');
    }}>
      {register && <label>Nombre para mostrar<input id="auth-display" value={displayName} maxLength={80} required autoComplete="name" onChange={e=>setDisplayName(e.target.value)}/></label>}
      <label>Usuario<input id="auth-username" required minLength={3} maxLength={32} value={username} autoComplete="username" autoCapitalize="none" spellCheck={false} onChange={e=>setUsername(e.target.value)}/></label>
      {register && <p className="muted">3 a 32 caracteres: letras sin tildes, números, punto, guion o guion bajo.</p>}
      <label>Contraseña<input id="auth-password" type="password" required minLength={register?10:1} maxLength={128} value={password} autoComplete={register?'new-password':'current-password'} onChange={e=>setPassword(e.target.value)}/></label>
      {register && <p className="muted">Usá una contraseña de al menos 10 caracteres y guardala en tu gestor de contraseñas.</p>}
      <button id="auth-submit" disabled={busy || !username.trim() || !password || (register && !displayName.trim())}>{register ? 'Crear cuenta' : 'Entrar'}</button>
    </form>
    <button className="text-button" type="button" disabled={busy} onClick={()=>{setRegister(!register);setPassword('');}}>{register?'Ya tengo cuenta':'Crear una cuenta'}</button>
  </section>;
}

const permissionLabels = {
  not_requested: 'Sin solicitar', pending: 'Pendiente', approved: 'Aprobada',
  rejected: 'Rechazada', revoked: 'Revocada'
};

function CreationPanel({ permission, loading, error, busy, onRefresh, onRequest, onCreate }) {
  const status = permission?.status;
  return <section className="panel creation-panel" data-permission-status={status || ''} aria-busy={loading}>

    <h2>Creá una sala</h2>
    <p className="muted">Un lugar para los planes de todos los días.</p>
    <Status loading={loading} error={error}/>
    {!loading && !error && permission?.can_create ? <>
      {permission.beta_mode && <p className="permission-note"><span className="status-chip approved">Autorizado</span> Podés crear todas las salas que necesites.</p>}
      <NameForm label="Nombre de la sala" busy={busy} onSave={onCreate}/>{permission.beta_mode && <button className="text-button refresh-permission" disabled={busy} onClick={onRefresh}>Actualizar estado</button>}
    </> : !loading && !error && status && <>
      <div className="permission-note" role="status">
        <span className={'status-chip ' + status}>{permissionLabels[status]}</span>
        <p>{status === 'not_requested' ? 'Uruk está en beta. Solicitá autorización una sola vez para poder crear salas.' : status === 'pending' ? 'Tu solicitud está en revisión. Mientras tanto podés unirte a otras salas.' : status === 'rejected' ? 'La solicitud no fue aprobada. Podés volver a solicitar autorización.' : 'Tu autorización fue revocada. Tus salas actuales siguen disponibles y podés solicitar nuevamente.'}</p>
      </div>
      <div className="permission-actions">
        {status !== 'pending' && <button className="request-permission" disabled={busy} onClick={onRequest}>{status === 'not_requested' ? 'Solicitar autorización' : 'Volver a solicitar'}</button>}
        <button className="secondary refresh-permission" disabled={busy || loading} onClick={onRefresh}>Actualizar estado</button>
      </div>
    </>}
    {!loading && error && <button className="secondary refresh-permission" disabled={busy} onClick={onRefresh}>Reintentar</button>}
  </section>;
}

function AdminDashboard({ onClose }) {
  const [revision, setRevision] = useState(0);
  const [filter, setFilter] = useState('all');
  const [working, setWorking] = useState(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const {data: requests, loading, error: loadError} = useRemote('/admin/creation-requests', undefined, revision);
  const visible = requests.filter(r => filter === 'all' || r.status === filter);
  const pendingCount = requests.filter(r => r.status === 'pending').length;
  async function decide(record, status) {
    setWorking(record.user_id); setError(''); setNotice('');
    try {
      await api('/admin/creation-requests/' + record.user_id, {method:'PUT', body:{status}});
      setNotice((permissionLabels[status] || status) + ': @' + record.username);
      setRevision(v => v + 1);
    } catch (e) { setError(e.message); }
    finally { setWorking(null); }
  }
  return <section className="panel admin-dashboard" aria-busy={loading}>
    <div className="section-header"><div><p className="eyebrow">ADMINISTRACIÓN · BETA</p><h2>Permisos para crear salas</h2>{!loading && !loadError && <p className="muted">{pendingCount} {pendingCount === 1 ? 'pendiente' : 'pendientes'}</p>}</div><button className="secondary" onClick={onClose} disabled={working !== null}>Volver</button></div>
    <p className="muted">La autorización es por cuenta, no por sala. Revocar el permiso impide crear salas nuevas, sin eliminar las que ya existen.</p>
    <div className="admin-controls"><label>Filtrar solicitudes<select value={filter} onChange={e => setFilter(e.target.value)}><option value="all">Todas</option>{Object.entries(permissionLabels).filter(([key]) => key !== 'not_requested').map(([key,label])=><option value={key} key={key}>{label}</option>)}</select></label><button className="secondary" disabled={loading || working !== null} onClick={() => setRevision(v => v + 1)}>Actualizar solicitudes</button></div>
    <Status loading={loading} error={loadError}/>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="permission-note" role="status">{notice}</p>}
    {!loading && !loadError && !visible.length && <p className="empty-small">No hay solicitudes en este estado.</p>}
    <div className="admin-requests">{visible.map(r => <article className="admin-request task" key={r.user_id} data-username={r.username} data-status={r.status}>
      <div className="calendar-occurrence-heading"><div><strong>{r.display_name}</strong><p className="muted">@{r.username}</p></div><span className={'status-chip '+r.status}>{permissionLabels[r.status] || r.status}</span></div>
      {r.requested_at && <p className="muted">Solicitud: {stamp(r.requested_at)}</p>}
      {r.decided_at && <p className="muted">Última decisión: {stamp(r.decided_at)}</p>}
      <div className="permission-actions">
        {r.status !== 'approved' && <button disabled={working !== null || loading} onClick={() => decide(r,'approved')}>Aprobar</button>}
        {r.status === 'pending' && <button className="secondary reject-button" disabled={working !== null || loading} onClick={() => decide(r,'rejected')}>Rechazar</button>}
        {r.status === 'approved' && <button className="secondary reject-button" disabled={working !== null || loading} onClick={() => decide(r,'revoked')}>Revocar permiso</button>}
      </div>
    </article>)}</div>
  </section>;
}

function App() {
  const [user, setUser] = useState(null);
  const [checking, setChecking] = useState(true);
  const [room, setRoom] = useState(null);
  const [rooms, setRooms] = useState([]);
  const [permissionRevision, setPermissionRevision] = useState(0);
  const [adminOpen, setAdminOpen] = useState(false);
  const {data: permission, loading: permissionLoading, error: permissionError} = useRemote(user ? '/auth/creation-permission' : '', undefined, permissionRevision);
  const refreshPermission = () => setPermissionRevision(v => v + 1);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [invitation, setInvitation] = useState(invitationFromLocation);
  const attemptedInvitation = useRef('');
  useEffect(() => {
    function onHashChange() {
      const next = invitationFromLocation();
      attemptedInvitation.current = '';
      setInvitation(next);
      if (next) { setRoom(null); setError(''); }
    }
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);
  function cancelInvitation() {
    clearInvitationLocation();
    attemptedInvitation.current = '';
    setInvitation('');
    setError('');
  }
  async function joinInvitation(target) {
    setBusy(true); setError('');
    try {
      const joined = await api('/rooms/join', { method: 'POST', body: { code: target } });
      setRoom(joined); setAdminOpen(false);
      setCode('');
      clearInvitationLocation();
      setInvitation('');
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    const controller = new AbortController();
    api('/auth/me', { signal: controller.signal }).then(u => setUser(u)).catch(e => { if (e.name !== 'AbortError' && e.status !== 401) setError(e.message); }).finally(() => { if (!controller.signal.aborted) setChecking(false); });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!user) return;
    const controller = new AbortController();
    api('/auth/rooms', { signal: controller.signal }).then(setRooms).catch(e => { if (e.name !== 'AbortError') setError(e.message); });
    return () => controller.abort();
  }, [user, room?.id, room?.name]);
  useEffect(() => {
    if (checking || !user || !invitation || busy) return;
    const attempt = user.id + ':' + invitation;
    if (attemptedInvitation.current === attempt) return;
    attemptedInvitation.current = attempt;
    joinInvitation(invitation);
  }, [checking, user, invitation, busy]);
  async function authenticate(register, body) {
    setBusy(true); setError('');
    try { setUser(await api('/auth/' + (register?'register':'login'), { method: 'POST', body })); return true; }
    catch (e) { setError(e.message); return false; }
    finally { setBusy(false); }
  }
  async function requestCreation() {
    setBusy(true); setError('');
    try { await api('/auth/creation-request', {method:'POST'}); refreshPermission(); }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  async function enter(path, body) {
    setBusy(true); setError('');
    try { setRoom(await api(path, { method: 'POST', body })); setAdminOpen(false); cancelInvitation(); return true; }
    catch (e) { setError(e.message); if (path === '/rooms') refreshPermission(); return false; }
    finally { setBusy(false); }
  }
  async function logout() {
    setBusy(true); setError('');
    try { await api('/auth/logout', {method:'POST'}); setUser(null); setRoom(null); setRooms([]); setCode(''); setAdminOpen(false); attemptedInvitation.current = ''; }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  const label = user ? user.display_name + ' (@' + user.username + ')' : '';
  return <div className="shell">
    <div className="brand"><span aria-hidden="true">✓</span> Uruk</div>
    {room && user ? <Workspace key={room.id} room={room} actor={label} onRoomRename={setRoom} leave={() => { setRoom(null); setError(''); setCode(''); }}/> : <>
      {!user && <header className="hero"><p className="eyebrow">MENOS MENSAJES. MÁS HECHO.</p><h1 className="hero-tagline">Pequeñas tareas en un espacio en común.</h1><p>Organizá proyectos, pendientes y rutinas con las personas que quieras.</p></header>}
      {invitation && <section className="panel invitation-notice" aria-label="Invitación a una sala">
        <strong>¡Te invitaron a una sala!</strong><p>{user ? (busy ? 'Ingresando a la sala…' : 'Podés volver a intentar ingresar con este enlace.') : 'Creá tu cuenta o iniciá sesión y entrarás automáticamente a la sala.'}</p>
        <div className="invitation-notice-actions">{user && !busy && <button className="secondary" onClick={() => joinInvitation(invitation)}>Reintentar invitación</button>}<button className="text-button" disabled={busy} onClick={cancelInvitation}>Cancelar invitación</button></div>
      </section>}
      {error && <div className="error" role="alert">{error}</div>}
      {checking ? <p role="status">Cargando tu sesión…</p> : !user ? <AuthForm key={invitation ? 'invited' : 'normal'} busy={busy} onAuth={authenticate} invited={!!invitation}/> : <>
        <div className="account-header"><p>Hola, <strong>{label}</strong></p><div className="account-actions">{permission?.is_admin && !permissionLoading && <button className="secondary admin-toggle" disabled={busy} onClick={() => setAdminOpen(v => !v)}>{adminOpen ? 'Mis salas' : 'Administrar permisos'}</button>}<button className="secondary" disabled={busy} onClick={logout}>Cerrar sesión</button></div></div>
        {adminOpen && permission?.is_admin ? <AdminDashboard onClose={() => setAdminOpen(false)}/> : <>
        <section className="panel my-rooms"><h1>Mis salas</h1>{!rooms.length && <p className="muted">Todavía no tenés salas. Creá una o unite con un código de invitación.</p>}<div className="room-grid">{rooms.map(r => <button className="nav-item" key={r.id} disabled={busy} onClick={()=>{setRoom(r);cancelInvitation();}}>{r.name}<small>Abrir sala</small></button>)}</div></section>
        <div className="entry-grid">
          <CreationPanel permission={permission} loading={permissionLoading} error={permissionError} busy={busy} onRefresh={refreshPermission} onRequest={requestCreation} onCreate={name => enter('/rooms', { name })}/>
          <section className="panel"><h2>Unirse a una sala</h2><p className="muted">Ingresá el código de invitación.</p><form onSubmit={e => { e.preventDefault(); enter('/rooms/join', { code: code.trim() }); }}><label>Código de sala<input required maxLength={32} autoCapitalize="characters" autoComplete="off" spellCheck={false} value={code} onChange={e => setCode(e.target.value.toUpperCase())} placeholder="ABCDEFGHIJ"/></label><button disabled={busy || !code.trim()}>Entrar a la sala</button></form></section>
        </div><p className="footnote">Tu sesión identifica tus cambios. Compartí el código o enlace de las salas únicamente con personas de confianza. Conservá la contraseña: todavía no hay una recuperación automática.</p></>}
      </>}
    </>}
  </div>;
}

createRoot(document.getElementById('root')).render(<React.StrictMode><App/></React.StrictMode>);
