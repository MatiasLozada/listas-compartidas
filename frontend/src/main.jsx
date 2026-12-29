import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api } from './api';
import './styles.css';

const today = () => {
  const d = new Date();
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
};
const stamp = value => new Date(value).toLocaleString('es-AR');
const dayLabel = value => new Date(value + 'T12:00:00').toLocaleDateString('es-AR');
const authorLabel = value => value || 'Persona desconocida';
const frequencies = { once: 'Puntual', daily: 'Cada día', weekly: 'Cada semana' };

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
      .then(setEvents).catch(e => { if (e.name !== 'AbortError') setError(e.message); });
    return () => controller.abort();
  }, [task.id, kind, code, revision]);
  return <div className="history" aria-live="polite">
    <strong>Historial · {task.title}</strong>
    {error && <p role="alert">{error}</p>}
    {!events && !error && <p>Cargando historial…</p>}
    {events?.length === 0 && <p>Todavía no hay marcas.</p>}
    {events?.length > 0 && <ol>{events.map((e, i) => <li key={i}>
      {e.completed ? 'Marcada' : 'Desmarcada'} el {stamp(e.changed_at)} por {authorLabel(e.actor)}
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
    </select></label>
    <button disabled={busy || !name.trim()}>Crear tablero</button>
  </form>;
}

function useRemote(path, code, revision) {
  const [state, setState] = useState({ data: [], loading: true, error: '' });
  useEffect(() => {
    const controller = new AbortController();
    setState({ data: [], loading: !!path, error: '' });
    if (path) api(path, { code, signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setState({ data, loading: false, error: '' }); })
      .catch(e => { if (e.name !== 'AbortError') setState({ data: [], loading: false, error: e.message }); });
    return () => controller.abort();
  }, [path, code, revision]);
  return state;
}

function Status({ loading, error }) {
  return <>{loading && <p role="status">Cargando…</p>}{error && <p className="error" role="alert">{error}</p>}</>;
}

function ListView({ list, code, actor, revision, busy, action, refresh }) {
  const { data: items, loading, error } = useRemote('/lists/' + list.id + '/items', code, revision);
  const [tab, setTab] = useState('pending');
  const [title, setTitle] = useState('');
  const [history, setHistory] = useState(null);
  const blocked = busy || loading;
  const visible = items.filter(item => item.completed === (tab === 'done'));
  return <section className="panel main-panel" aria-busy={loading}>
    <div className="section-header">
      <div>
        <div className="list-tabs" role="tablist" aria-label="Estado de los elementos">
          {[['pending', 'Pendientes'], ['done', 'Hechos']].map(([value, label]) =>
            <button key={value} id={'tab-' + value} role="tab" data-tab={value} aria-selected={tab === value}
              aria-controls="list-panel" tabIndex={tab === value ? 0 : -1}
              onClick={() => setTab(value)}
              onKeyDown={e => {
                if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
                  e.preventDefault();
                  const next = e.key === 'Home' ? 'pending' : e.key === 'End' ? 'done' : tab === 'pending' ? 'done' : 'pending';
                  setTab(next); document.getElementById('tab-' + next)?.focus();
                }
              }}>{label}</button>)}
        </div>
        <h2>{list.name}</h2>
      </div>
      <button className="secondary" disabled={blocked} onClick={refresh}>Actualizar</button>
    </div>
    <Status loading={loading} error={error}/>
    <div id="list-panel" role="tabpanel" aria-labelledby={'tab-' + tab}>
      <p className="muted">{visible.length} {tab === 'done' ? 'elementos realizados' : 'elementos pendientes'}</p>
      {!loading && !error && !visible.length && <p className="empty-small">{tab === 'done' ? 'Todavía no hay elementos hechos.' : 'No hay pendientes. Podés anotar algo abajo.'}</p>}
      <div className="tasks">{visible.map(item => <article className={'task ' + (item.completed ? 'done' : '')} key={item.id}>
        <label className="task-check"><input type="checkbox" checked={item.completed} disabled={blocked}
          onChange={e => { const completed = e.target.checked; action(() => api('/items/' + item.id + '/completion', { code, method: 'PUT', body: { completed, actor } })); }}/><span>{item.title}</span></label>
        <p className="muted">Anotado por {authorLabel(item.created_by)}</p>
        {item.completed_at && <p className="muted">Realizado el {stamp(item.completed_at)} por {authorLabel(item.completed_by)}</p>}
        <button className="text-button" aria-expanded={history?.id === item.id} onClick={() => setHistory(history?.id === item.id ? null : item)}>Ver historial</button>
      </article>)}</div>
    </div>
    {history && <><button className="text-button" onClick={() => setHistory(null)}>Cerrar historial</button><History task={history} kind="items" code={code} revision={revision}/></>}
    <form className="item-form task-form" onSubmit={async e => {
      e.preventDefault();
      if (await action(() => api('/lists/' + list.id + '/items', { code, method: 'POST', body: { title: title.trim(), actor } }))) {
        setTitle(''); setTab('pending');
      }
    }}>
      <h3>Anotar un elemento</h3>
      <label>¿Qué querés anotar?<input required maxLength={200} disabled={busy} value={title} onChange={e => setTitle(e.target.value)} placeholder="Por ejemplo, comprar pan"/></label>
      <button disabled={blocked || !title.trim()}>Agregar elemento</button>
    </form>
  </section>;
}

function EventsView({ code, actor, revision, busy, action, refresh }) {
  const [day, setDay] = useState(today);
  const [title, setTitle] = useState('');
  const [recurrence, setRecurrence] = useState('once');
  const [startDate, setStartDate] = useState(today);
  const [history, setHistory] = useState(null);
  const { data: events, loading, error } = useRemote('/events?start=' + day + '&end=' + day, code, revision);
  const blocked = busy || loading;
  const occurrences = events.flatMap(task => task.occurrences.map(o => ({ task, ...o })));
  return <section className="panel main-panel" aria-busy={loading}>
    <div className="section-header"><div><p className="eyebrow">FECHAS Y RUTINAS DE LA SALA</p><h2>Eventos</h2></div><button className="secondary" disabled={blocked} onClick={refresh}>Actualizar</button></div>
    <p className="muted">Los eventos son independientes de las listas. Los anteriores conservan su origen, sus marcas y su historial.</p>
    <div className="date-row"><label>Fecha de las recurrentes<input required type="date" disabled={busy} value={day} onChange={e => { if (e.target.value) setDay(e.target.value); }}/></label><p>{occurrences.filter(o => o.completed).length} de {occurrences.length} realizados</p></div>
    <p className="muted">Los eventos puntuales se muestran siempre. Cambiá la fecha para ver otras ocurrencias.</p>
    <Status loading={loading} error={error}/>
    {!loading && !error && !occurrences.length && <p className="empty-small">No hay eventos para esta fecha.</p>}
    <div className="tasks">{occurrences.map(o => <article className={'task ' + (o.completed ? 'done' : '')} key={o.task.id + o.date}>
      <label className="task-check"><input type="checkbox" checked={o.completed} disabled={blocked}
        onChange={e => { const completed = e.target.checked; action(() => api('/events/' + o.task.id + '/occurrences/' + o.date, { code, method: 'PUT', body: { completed, actor } })); }}/><span>{o.task.title}</span></label>
      <div className="task-meta"><span className="tag">{frequencies[o.task.recurrence]}</span><span>{dayLabel(o.date)}</span></div>
      {o.task.source_list_name && <p className="muted">Origen: {o.task.source_board_name} / {o.task.source_list_name}</p>}
      <p className="muted">Creado por {authorLabel(o.task.created_by)}</p>
      <p className="muted">{o.completed_at ? 'Realizado el ' + stamp(o.completed_at) + ' por ' + authorLabel(o.completed_by) : 'Pendiente'}</p>
      <button className="text-button" aria-expanded={history?.id === o.task.id} onClick={() => setHistory(history?.id === o.task.id ? null : o.task)}>Ver historial</button>
    </article>)}</div>
    {events.filter(t => !t.occurrences.length).map(t => <div className="inactive-task" key={t.id}>
      <span>{t.title} · {frequencies[t.recurrence]} · desde {dayLabel(t.start_date)}. Sin ocurrencia en esta fecha.</span>
      <span>Creado por {authorLabel(t.created_by)}</span>
      {t.source_list_name && <span>Origen: {t.source_board_name} / {t.source_list_name}</span>}
      <button className="text-button" onClick={() => setHistory(t)}>Ver historial</button>
    </div>)}
    {history && <><button className="text-button" onClick={() => setHistory(null)}>Cerrar historial</button><History task={history} kind="events" code={code} revision={revision}/></>}
    <form className="event-form task-form" onSubmit={async e => {
      e.preventDefault();
      if (await action(() => api('/events', { code, method: 'POST', body: { title: title.trim(), recurrence, start_date: startDate, actor } }))) setTitle('');
    }}>
      <h3>Agregar evento</h3><label>¿Qué hay que hacer?<input required maxLength={200} disabled={busy} value={title} onChange={e => setTitle(e.target.value)} placeholder="Por ejemplo, regar las plantas"/></label>
      <div className="form-row"><label>Frecuencia<select value={recurrence} disabled={busy} onChange={e => setRecurrence(e.target.value)}>{Object.entries(frequencies).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <label>{recurrence === 'once' ? 'Fecha del evento' : 'Primera ocurrencia'}<input required type="date" disabled={busy} value={startDate} onChange={e => setStartDate(e.target.value)}/></label></div>
      <button disabled={blocked || !title.trim()}>Agregar evento</button>
    </form>
  </section>;
}

function Workspace({ room, actor, leave }) {
  const [section, setSection] = useState('lists');
  const [board, setBoard] = useState(null);
  const [list, setList] = useState(null);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const boards = useRemote('/boards', room.code, revision);
  const lists = useRemote(board && section === 'lists' ? '/boards/' + board.id + '/lists' : '', room.code, revision);
  const refresh = () => setRevision(v => v + 1);
  const [copied, setCopied] = useState(false);
  async function copyInvitation() {
    try { await navigator.clipboard.writeText(room.code); setCopied(true); }
    catch { setError('No se pudo copiar. Seleccioná el código manualmente.'); }
  }
  function selectBoard(b) {
    setSection('lists'); setBoard(b); setError('');
    setList(b.kind === 'simple' ? { id: b.list_id, name: b.name } : null);
  }
  async function action(fn) {
    setBusy(true); setError('');
    try { await fn(); refresh(); return true; }
    catch (e) { setError(e.message); return false; }
    finally { setBusy(false); }
  }
  const props = { code: room.code, actor, revision, busy, action, refresh };
  return <>
    <header className="room-header"><div><p className="eyebrow">TU ESPACIO COMPARTIDO</p><h1>{room.name}</h1><p className="muted">Estás usando esta sala como <strong>{actor}</strong>.</p></div><button className="secondary" disabled={busy} onClick={leave}>Salir de la sala</button></header>
    <section className="invite"><div><strong>Invitá con este código</strong><p>Compartilo para entrar a esta misma sala.</p></div><div className="invite-actions"><code aria-label="Código de invitación">{room.code}</code><button className="secondary" onClick={copyInvitation}>{copied ? 'Copiado' : 'Copiar código'}</button></div></section>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="workspace">
      <aside className="panel">
        <button className={'nav-item events-nav ' + (section === 'events' ? 'selected' : '')} disabled={busy} aria-pressed={section === 'events'} onClick={() => { setSection('events'); setError(''); }}>Eventos</button>
        <hr/><h2>Tableros</h2>
        <Status loading={boards.loading} error={boards.error}/>
        <nav aria-label="Tableros">{boards.data.map(b => <button key={b.id} disabled={busy} className={'nav-item ' + (board?.id === b.id && section === 'lists' ? 'selected' : '')}
          aria-pressed={board?.id === b.id && section === 'lists'} onClick={() => selectBoard(b)}>{b.name}<small>{b.kind === 'simple' ? 'Una lista' : 'Varias listas'}</small></button>)}</nav>
        {!boards.loading && !boards.error && !boards.data.length && <p className="muted">Creá tu primer tablero.</p>}
        <BoardForm busy={busy || boards.loading} onSave={body => action(async () => {
          const b = await api('/boards', { code: room.code, method: 'POST', body }); selectBoard(b);
        })}/>
        {section === 'lists' && board?.kind === 'multiple' && <>
          <hr/><h2>Listas</h2><Status loading={lists.loading} error={lists.error}/>
          <nav aria-label="Listas">{lists.data.map(l => <button key={l.id} disabled={busy} className={'nav-item ' + (list?.id === l.id ? 'selected' : '')} aria-pressed={list?.id === l.id} onClick={() => { setList(l); setError(''); }}>{l.name}</button>)}</nav>
          <NameForm key={board.id} label="Nueva lista" busy={busy || lists.loading} onSave={name => action(async () => {
            setList(await api('/boards/' + board.id + '/lists', { code: room.code, method: 'POST', body: { name } }));
          })}/>
        </>}
      </aside>
      {section === 'events' ? <EventsView {...props}/> : list ? <ListView key={list.id} list={list} {...props}/> :
        <section className="panel main-panel" aria-busy={boards.loading || lists.loading}>
          <div className="section-header"><h2>{board?.name || 'Un lugar para organizarse'}</h2><button className="secondary" disabled={busy || boards.loading || lists.loading} onClick={refresh}>Actualizar</button></div>
          <div className="empty"><span aria-hidden="true">✓</span><h3>Lo que hacemos en común</h3><p>{board ? 'Elegí o creá una lista para anotar elementos.' : 'Elegí o creá un tablero. Para fechas y rutinas, entrá en Eventos.'}</p></div>
        </section>}
    </div>
    <p className="footnote">El código permite consultar y modificar la sala. Guardalo para volver a entrar. Usá Actualizar para ver los cambios de otra persona.</p>
  </>;
}

function App() {
  const [room, setRoom] = useState(null);
  const [actor, setActor] = useState('');
  const [requiresKey, setRequiresKey] = useState(false);
  const [createKey, setCreateKey] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api('/config', { signal: controller.signal }).then(c => setRequiresKey(c.requires_create_key)).catch(() => {});
    return () => controller.abort();
  }, []);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function enter(path, body) {
    if (!actor.trim()) { setError('Ingresá tu nombre para identificar tus cambios.'); return false; }
    setBusy(true); setError('');
    try { setRoom(await api(path, { method: 'POST', body })); setCreateKey(''); return true; }
    catch (e) { setError(e.message); return false; }
    finally { setBusy(false); }
  }
  return <div className="shell">
    <div className="brand"><span aria-hidden="true">✓</span> en común <small>LISTAS COMPARTIDAS</small></div>
    {room ? <Workspace key={room.id} room={room} actor={actor.trim()} leave={() => { setRoom(null); setError(''); setCode(''); }}/> : <>
      <header className="hero"><p className="eyebrow">MENOS MENSAJES. MÁS HECHO.</p><h1>Pequeñas tareas.<br/>Un espacio en común.</h1><p>Organizá proyectos, pendientes y rutinas con otra persona.<br/>Creá una sala, compartí el código y empiecen.</p></header>
      {error && <div className="error" role="alert">{error}</div>}
      <label className="actor-entry">Tu nombre<input id="actor-name" required maxLength={80} value={actor} disabled={busy} onChange={e => setActor(e.target.value)} autoComplete="given-name" placeholder="¿Cómo te llamás?"/></label>
      <div className="entry-grid">
        <section className="panel"><span className="step">01 / EMPEZAR</span><h2>Creá una sala</h2><p className="muted">Un lugar para los planes de todos los días.</p>{requiresKey && <label>Clave para crear salas<input type="password" maxLength={200} autoComplete="off" value={createKey} onChange={e => setCreateKey(e.target.value)}/></label>}<NameForm label="Nombre de la sala" busy={busy || !actor.trim() || (requiresKey && !createKey)} onSave={name => enter('/rooms', { name, ...(requiresKey ? { create_key: createKey } : {}) })}/></section>
        <section className="panel"><span className="step">02 / SUMARSE</span><h2>¿Ya te invitaron?</h2><p className="muted">Ingresá el código que te compartieron.</p><form onSubmit={e => { e.preventDefault(); enter('/rooms/join', { code: code.trim() }); }}><label>Código de sala<input required maxLength={32} autoCapitalize="characters" autoComplete="off" spellCheck={false} value={code} onChange={e => setCode(e.target.value.toUpperCase())} placeholder="ABCDEFGHIJ"/></label><button disabled={busy || !code.trim() || !actor.trim()}>Entrar a la sala</button></form></section>
      </div><p className="footnote">Sin cuentas: el nombre identifica tus cambios, pero no verifica tu identidad. Compartí el código solo con personas de confianza.</p>
    </>}
  </div>;
}

createRoot(document.getElementById('root')).render(<React.StrictMode><App/></React.StrictMode>);
