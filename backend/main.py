import os
import secrets
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from backend.store import DomainError, Store


class NameInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    name: str = Field(min_length=1, max_length=100)


class RoomInput(NameInput):
    create_key: str | None = Field(default=None, max_length=200)


class BoardInput(NameInput):
    kind: Literal['simple', 'multiple'] = 'multiple'


class ActorInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    actor: str | None = Field(default=None, min_length=1, max_length=80)


class ItemInput(ActorInput):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    title: str = Field(min_length=1, max_length=200)


class JoinInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    code: str = Field(min_length=1, max_length=32)


class TaskInput(ActorInput):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    title: str = Field(min_length=1, max_length=200)
    recurrence: Literal['once', 'daily', 'weekly'] = 'once'
    start_date: date


class CompletionInput(ActorInput):
    completed: StrictBool


def create_app(db_path=None):
    store = Store(db_path or os.environ.get('LISTAS_DB') or Path(__file__).parent / 'data' / 'listas.sqlite3')
    app = FastAPI(title='Listas compartidas', version='1.2.0', description='API local. Código de sala mediante X-Room-Code.')
    app.add_middleware(CORSMiddleware, allow_origins=['http://localhost:5173', 'http://127.0.0.1:5173'],
                       allow_methods=['GET', 'POST', 'PUT'], allow_headers=['Content-Type', 'X-Room-Code'])

    @app.exception_handler(DomainError)
    async def domain_error(request, exc):
        return JSONResponse(status_code=exc.status, content={'detail': str(exc)})

    def room(x_room_code: Annotated[str | None, Header()] = None):
        if not x_room_code:
            raise DomainError('Falta el código de sala.', 401)
        return store.room(x_room_code)

    Room = Annotated[dict, Depends(room)]

    @app.get('/api/v1/health')
    def health():
        return {'status': 'ok'}

    @app.get('/api/v1/config')
    def config():
        return {'requires_create_key': bool(os.environ.get('LISTAS_CREATE_KEY'))}

    @app.post('/api/v1/rooms', status_code=201)
    def create_room(body: RoomInput):
        key = os.environ.get('LISTAS_CREATE_KEY')
        if key and not secrets.compare_digest(key.encode('utf-8'), (body.create_key or '').encode('utf-8')):
            raise DomainError('La clave para crear salas no es válida.', 403)
        return store.create_room(body.name)

    @app.post('/api/v1/rooms/join')
    def join(body: JoinInput):
        return store.room(body.code)

    @app.get('/api/v1/room')
    def current_room(current: Room):
        return current

    @app.get('/api/v1/boards')
    def boards(current: Room):
        return store.boards(current['id'])

    @app.post('/api/v1/boards', status_code=201)
    def create_board(body: BoardInput, current: Room):
        return store.create_board(current['id'], body.name, body.kind)

    @app.get('/api/v1/boards/{board_id}/lists')
    def lists(board_id: int, current: Room):
        return store.lists(current['id'], board_id)

    @app.post('/api/v1/boards/{board_id}/lists', status_code=201)
    def create_list(board_id: int, body: NameInput, current: Room):
        return store.create_list(current['id'], board_id, body.name)

    @app.get('/api/v1/lists/{list_id}/tasks')
    def tasks(list_id: int, current: Room, start: date = Query(...), end: date = Query(...)):
        return store.tasks(current['id'], list_id, start, end)

    @app.post('/api/v1/lists/{list_id}/tasks', status_code=201)
    def create_task(list_id: int, body: TaskInput, current: Room):
        return store.create_task(current['id'], list_id, body.title, body.recurrence, body.start_date, actor=body.actor)

    @app.put('/api/v1/tasks/{task_id}/occurrences/{day}')
    def complete(task_id: int, day: date, body: CompletionInput, current: Room):
        return store.complete(current['id'], task_id, day, body.completed, actor=body.actor)

    @app.get('/api/v1/tasks/{task_id}/history')
    def history(task_id: int, current: Room):
        return store.history(current['id'], task_id)


    @app.get('/api/v1/lists/{list_id}/items')
    def items(list_id: int, current: Room):
        return store.items(current['id'], list_id)

    @app.post('/api/v1/lists/{list_id}/items', status_code=201)
    def create_item(list_id: int, body: ItemInput, current: Room):
        return store.create_item(current['id'], list_id, body.title, actor=body.actor)

    @app.put('/api/v1/items/{item_id}/completion')
    def complete_item(item_id: int, body: CompletionInput, current: Room):
        return store.complete_item(current['id'], item_id, body.completed, actor=body.actor)

    @app.get('/api/v1/items/{item_id}/history')
    def item_history(item_id: int, current: Room):
        return store.item_history(current['id'], item_id)

    @app.get('/api/v1/events')
    def room_events(current: Room, start: date = Query(...), end: date = Query(...)):
        return store.room_events(current['id'], start, end)

    @app.post('/api/v1/events', status_code=201)
    def create_event(body: TaskInput, current: Room):
        return store.create_event(current['id'], body.title, body.recurrence, body.start_date, actor=body.actor)

    @app.put('/api/v1/events/{event_id}/occurrences/{day}')
    def complete_event(event_id: int, day: date, body: CompletionInput, current: Room):
        return store.complete(current['id'], event_id, day, body.completed, actor=body.actor)

    @app.get('/api/v1/events/{event_id}/history')
    def event_history(event_id: int, current: Room):
        return store.history(current['id'], event_id)

    # Compiled UI and API share one HTTPS origin when deployed. Never serve the database.
    frontend = os.environ.get('LISTAS_FRONTEND_DIR')
    if frontend:
        directory = Path(frontend).resolve()
        if not (directory / 'index.html').is_file():
            raise RuntimeError('No se encontró el frontend compilado.')
        app.mount('/', StaticFiles(directory=directory, html=True), name='frontend')
    return app
