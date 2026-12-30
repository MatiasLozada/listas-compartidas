import os
import secrets
import time
from collections import deque
from threading import Lock
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat

from backend.store import DomainError, Store
from backend.identity import Identity, SESSION_TTL_SECONDS
from backend.calendar_lists import CalendarLists
from backend.creation_permissions import CreationPermissions


class NameInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    name: str = Field(min_length=1, max_length=100)


class RoomInput(NameInput):
    create_key: str | None = Field(default=None, max_length=200)


class BoardInput(NameInput):
    kind: Literal['simple', 'multiple', 'calendarized'] = 'multiple'


class ActorInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    actor: str | None = Field(default=None, min_length=1, max_length=80)


class ItemQuantityInput(ActorInput):
    quantity: StrictFloat = 1
    unit: Literal['Un', 'Kg', 'Gr'] = 'Un'


class ItemInput(ItemQuantityInput):
    title: str = Field(min_length=1, max_length=200)


class ItemUpdateInput(ItemQuantityInput):
    title: str = Field(default='', min_length=1, max_length=200)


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


class LoginInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class RegisterInput(LoginInput):
    display_name: str = Field(min_length=1, max_length=80)


class CalendarEventInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    title: str = Field(min_length=1, max_length=200)
    start_date: date
    end_date: date | None = None
    recurrence: Literal['once', 'daily', 'weekly'] = 'once'
    weekdays: list[int] = Field(default_factory=list, max_length=7)


class CalendarResponseInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['pending', 'accepted', 'rejected']


class CreationDecisionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['approved','rejected','revoked']


def create_app(db_path=None, *, require_auth=True, secure_cookie=False, beta_mode=None, admin_username=None):
    store = Store(db_path or os.environ.get('LISTAS_DB') or Path(__file__).parent / 'data' / 'listas.sqlite3')
    identity = Identity(store)
    calendar = CalendarLists(store)
    permissions = CreationPermissions(store, beta_mode=beta_mode,
                                      admin_username=admin_username if admin_username is not None else os.environ.get('LISTAS_ADMIN_USERNAME'))
    if permissions.beta_mode and not require_auth:
        raise RuntimeError('Beta mode cannot operate without authentication.')
    cookie_name = 'uruk_session'
    signup_attempts = deque()
    signup_lock = Lock()
    app = FastAPI(title='Uruk · Listas compartidas', version='2.7.0', description='API de salas con cuenta, código de invitación y calendario.')
    # Legacy mode is used only by isolated regression tests; the real app always requires a session.
    app.add_middleware(CORSMiddleware, allow_origins=['http://localhost:5173', 'http://127.0.0.1:5173'],
                       allow_methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'], allow_headers=['Content-Type', 'X-Room-Code'])

    @app.exception_handler(DomainError)
    async def domain_error(request, exc):
        return JSONResponse(status_code=exc.status, content={'detail': str(exc)})

    def account(request: Request):
        if not require_auth:
            return None
        return identity.authenticate(request.cookies.get(cookie_name))

    Account = Annotated[dict | None, Depends(account)]

    def room(user: Account, x_room_code: Annotated[str | None, Header()] = None):
        if not x_room_code:
            raise DomainError('Falta el código de sala.', 401)
        current = store.room(x_room_code)
        if user:
            identity.require_membership(user['id'], current['id'])
            current['__account'] = user
        return current

    def actor_label(current, legacy=None):
        user = current.get('__account')
        return f"{user['display_name']} (@{user['username']})" if user else legacy

    def actor_id(current):
        return current.get('__account', {}).get('id')

    def calendar_actor(current):
        actor = current.get('__account')
        if not actor:
            raise DomainError('Iniciá sesión para usar listas calendarizadas.', 401)
        return actor

    def set_session(response, result):
        response.set_cookie(cookie_name, result['token'], max_age=SESSION_TTL_SECONDS,
                            httponly=True, secure=secure_cookie, samesite='strict', path='/api/v1')
        return result['user']

    @app.post('/api/v1/auth/register', status_code=201)
    def register(body: RegisterInput, response: Response):
        with signup_lock:
            now = time.monotonic()
            while signup_attempts and now - signup_attempts[0] > 300:
                signup_attempts.popleft()
            if len(signup_attempts) >= 20:
                raise DomainError('Demasiados registros. Esperá unos minutos.', 429)
            signup_attempts.append(now)
        return set_session(response, identity.register(body.username, body.password, body.display_name))

    @app.post('/api/v1/auth/login')
    def login(body: LoginInput, response: Response, request: Request):
        return set_session(response, identity.login(body.username, body.password, client_id=request.client.host if request.client else None))

    @app.get('/api/v1/auth/me')
    def me(user: Account):
        if not user:
            raise DomainError('Iniciá sesión.', 401)
        return user

    @app.post('/api/v1/auth/logout')
    def logout(request: Request, response: Response):
        token = request.cookies.get(cookie_name)
        if token:
            identity.logout(token)
        response.delete_cookie(cookie_name, path='/api/v1', secure=secure_cookie, httponly=True, samesite='strict')
        return {'ok': True}

    @app.get('/api/v1/auth/rooms')
    def my_rooms(user: Account):
        if not user:
            raise DomainError('Iniciá sesión.', 401)
        return identity.memberships(user['id'])

    def authenticated_id(user):
        if not user:
            raise DomainError('Iniciá sesión.', 401)
        return user['id']

    @app.get('/api/v1/auth/creation-permission')
    def creation_permission(user: Account):
        return permissions.permission(authenticated_id(user))

    @app.post('/api/v1/auth/creation-request')
    def creation_request(user: Account):
        return permissions.request(authenticated_id(user))

    @app.get('/api/v1/admin/creation-requests')
    def creation_requests(user: Account):
        return permissions.requests(authenticated_id(user))

    @app.put('/api/v1/admin/creation-requests/{user_id}')
    def creation_decision(user_id: int, body: CreationDecisionInput, user: Account):
        return permissions.decide(authenticated_id(user), user_id, body.status)

    Room = Annotated[dict, Depends(room)]

    @app.get('/api/v1/health')
    def health():
        return {'status': 'ok'}

    @app.get('/api/v1/config')
    def config():
        return {'requires_create_key': not require_auth and bool(os.environ.get('LISTAS_CREATE_KEY')), 'beta_mode': permissions.beta_mode}

    @app.post('/api/v1/rooms', status_code=201)
    def create_room(body: RoomInput, user: Account):
        if user:
            return permissions.create_room(authenticated_id(user), body.name)
        key = os.environ.get('LISTAS_CREATE_KEY')
        if key and not secrets.compare_digest(key.encode('utf-8'), (body.create_key or '').encode('utf-8')):
            raise DomainError('La clave para crear salas no es válida.', 403)
        created = store.create_room(body.name)
        if user:
            identity.join_room(user['id'], created['id'])
        return created

    @app.post('/api/v1/rooms/join')
    def join(body: JoinInput, user: Account):
        joined = store.room(body.code)
        if user:
            identity.join_room(user['id'], joined['id'])
        return joined

    @app.get('/api/v1/room')
    def current_room(current: Room):
        return {k: v for k, v in current.items() if k != '__account'}

    @app.get('/api/v1/room/permissions')
    def room_permissions(current: Room):
        return permissions.room_permissions(authenticated_id(current.get('__account')), current['id'])

    @app.put('/api/v1/room/name')
    def rename_room(body: NameInput, current: Room):
        return permissions.rename_room(authenticated_id(current.get('__account')), current['id'], body.name)

    @app.put('/api/v1/boards/{board_id}/name')
    def rename_board(board_id: int, body: NameInput, current: Room):
        return permissions.rename_board(authenticated_id(current.get('__account')), current['id'], board_id, body.name)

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
        return store.create_task(current['id'], list_id, body.title, body.recurrence, body.start_date, actor=actor_label(current, body.actor), actor_id=actor_id(current))

    @app.put('/api/v1/tasks/{task_id}/occurrences/{day}')
    def complete(task_id: int, day: date, body: CompletionInput, current: Room):
        return store.complete(current['id'], task_id, day, body.completed, actor=actor_label(current, body.actor), actor_id=actor_id(current))

    @app.get('/api/v1/tasks/{task_id}/history')
    def history(task_id: int, current: Room):
        return store.history(current['id'], task_id)


    @app.get('/api/v1/lists/{list_id}/items')
    def items(list_id: int, current: Room):
        return store.items(current['id'], list_id)

    @app.post('/api/v1/lists/{list_id}/items', status_code=201)
    def create_item(list_id: int, body: ItemInput, current: Room):
        return store.create_item(current['id'], list_id, body.title, actor=actor_label(current, body.actor),
                                 actor_id=actor_id(current), quantity=body.quantity, unit=body.unit,
                                 record_creation=bool(body.model_fields_set & {'quantity', 'unit'}))

    @app.patch('/api/v1/items/{item_id}')
    def update_item(item_id: int, body: ItemUpdateInput, current: Room):
        changes = body.model_dump(include={'title', 'quantity', 'unit'}, exclude_unset=True)
        return store.update_item(current['id'], item_id, changes,
                                          actor=actor_label(current, body.actor), actor_id=actor_id(current))

    @app.delete('/api/v1/items/{item_id}')
    def delete_item(item_id: int, current: Room):
        return store.delete_item(current['id'], item_id, actor=actor_label(current, None), actor_id=actor_id(current))

    @app.put('/api/v1/items/{item_id}/completion')
    def complete_item(item_id: int, body: CompletionInput, current: Room):
        return store.complete_item(current['id'], item_id, body.completed, actor=actor_label(current, body.actor), actor_id=actor_id(current))

    @app.get('/api/v1/items/{item_id}/history')
    def item_history(item_id: int, current: Room):
        return store.item_history(current['id'], item_id)

    @app.get('/api/v1/events')
    def room_events(current: Room, start: date = Query(...), end: date = Query(...)):
        return store.room_events(current['id'], start, end)

    @app.post('/api/v1/events', status_code=201)
    def create_event(body: TaskInput, current: Room):
        return store.create_event(current['id'], body.title, body.recurrence, body.start_date, actor=actor_label(current, body.actor), actor_id=actor_id(current))

    @app.put('/api/v1/events/{event_id}/occurrences/{day}')
    def complete_event(event_id: int, day: date, body: CompletionInput, current: Room):
        return store.complete(current['id'], event_id, day, body.completed, actor=actor_label(current, body.actor), actor_id=actor_id(current))

    @app.get('/api/v1/events/{event_id}/history')
    def event_history(event_id: int, current: Room):
        return store.history(current['id'], event_id)

    @app.get('/api/v1/boards/{board_id}/calendar/month')
    def board_calendar_month(board_id: int, current: Room, year: int = Query(ge=1, le=9999), month: int = Query(ge=1, le=12)):
        calendar_actor(current)
        return calendar.month(current['id'], None, year, month, board_id=board_id)

    @app.post('/api/v1/boards/{board_id}/calendar/events', status_code=201)
    def board_calendar_create_event(board_id: int, body: CalendarEventInput, current: Room):
        return calendar.create_event(current['id'], None, body.title, body.start_date, body.end_date,
                                     body.recurrence, body.weekdays, calendar_actor(current), board_id=board_id)

    @app.get('/api/v1/boards/{board_id}/calendar-lists')
    def board_calendar_lists(board_id: int, current: Room):
        calendar_actor(current)
        return calendar.list(current['id'], board_id)

    @app.post('/api/v1/boards/{board_id}/calendar-lists', status_code=201)
    def board_calendar_create_list(board_id: int, body: NameInput, current: Room):
        return calendar.create_list(current['id'], body.name, calendar_actor(current), board_id)

    @app.get('/api/v1/calendar-lists')
    def calendar_lists(current: Room):
        calendar_actor(current)
        return calendar.list(current['id'])

    @app.post('/api/v1/calendar-lists', status_code=201)
    def calendar_create_list(body: NameInput, current: Room):
        return calendar.create_list(current['id'], body.name, calendar_actor(current))

    @app.post('/api/v1/calendar-lists/{list_id}/events', status_code=201)
    def calendar_create_event(list_id: int, body: CalendarEventInput, current: Room):
        return calendar.create_event(current['id'], list_id, body.title, body.start_date,
                                     body.end_date, body.recurrence, body.weekdays, calendar_actor(current))

    @app.get('/api/v1/calendar-lists/{list_id}/month')
    def calendar_month(list_id: int, current: Room, year: int = Query(ge=1, le=9999), month: int = Query(ge=1, le=12)):
        calendar_actor(current)
        return calendar.month(current['id'], list_id, year, month)

    @app.put('/api/v1/calendar-events/{event_id}/occurrences/{day}')
    def calendar_response(event_id: int, day: date, body: CalendarResponseInput, current: Room):
        return calendar.set_response(current['id'], event_id, day, body.status, calendar_actor(current))

    @app.get('/api/v1/calendar-events/{event_id}/occurrences/{day}/history')
    def calendar_history(event_id: int, day: date, current: Room):
        calendar_actor(current)
        return calendar.history(current['id'], event_id, day)

    # Compiled UI and API share one HTTPS origin when deployed. Never serve the database.
    frontend = os.environ.get('LISTAS_FRONTEND_DIR')
    if frontend:
        directory = Path(frontend).resolve()
        if not (directory / 'index.html').is_file():
            raise RuntimeError('No se encontró el frontend compilado.')
        app.mount('/', StaticFiles(directory=directory, html=True), name='frontend')
    return app
