"""Integration tests against a real local HTTP server; no pytest/httpx required."""
import concurrent.futures
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import uvicorn
from backend.main import create_app
from backend.store import Store


class APITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2] / '.test-data'
        root.mkdir(exist_ok=True)
        cls.temp = tempfile.TemporaryDirectory(dir=root)
        cls.db = Path(cls.temp.name) / 'test.sqlite3'
        cls.sock = socket.socket()
        cls.sock.bind(('127.0.0.1', 0))
        cls.base = 'http://127.0.0.1:' + str(cls.sock.getsockname()[1]) + '/api/v1'
        cls.server = uvicorn.Server(uvicorn.Config(create_app(cls.db, require_auth=False), log_level='error', lifespan='off'))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={'sockets': [cls.sock]}, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started:
                return
            time.sleep(.05)
        raise RuntimeError('El servidor de prueba no inició.')

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=10)
        cls.sock.close()
        cls.temp.cleanup()

    def request(self, path, method='GET', body=None, code=None):
        headers = {'Content-Type': 'application/json'}
        if code:
            headers['X-Room-Code'] = code
        req = Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                      headers=headers, method=method)
        try:
            with urlopen(req, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def setUp(self):
        status, self.room = self.request('/rooms', 'POST', {'name': 'Casa'})
        self.assertEqual(status, 201)
        self.code = self.room['code']
        _, self.board = self.request('/boards', 'POST', {'name': 'Hogar'}, self.code)
        _, self.list = self.request('/boards/' + str(self.board['id']) + '/lists', 'POST', {'name': 'Rutinas'}, self.code)

    def task(self, recurrence='daily', start='2026-12-24'):
        status, task = self.request('/lists/' + str(self.list['id']) + '/tasks', 'POST',
                                   {'title': 'Regar', 'recurrence': recurrence, 'start_date': start}, self.code)
        self.assertEqual(status, 201)
        return task

    def mark(self, task, day='2026-12-24', completed=True, code=None):
        return self.request('/tasks/' + str(task['id']) + '/occurrences/' + day,
                            'PUT', {'completed': completed}, code or self.code)

    def history(self, task):
        return self.request('/tasks/' + str(task['id']) + '/history', code=self.code)[1]

    def tasks(self, start='2026-12-24', end='2026-12-25'):
        return self.request('/lists/' + str(self.list['id']) + '/tasks?start=' + start + '&end=' + end, code=self.code)

    def test_room_code_join_and_validation(self):
        self.assertEqual(len(self.code), 10)
        status, joined = self.request('/rooms/join', 'POST', {'code': '  ' + self.code.lower() + '  '})
        self.assertEqual(status, 200)
        self.assertEqual(joined, self.room)
        self.assertEqual(self.request('/rooms/join', 'POST', {'code': 'WRONG'})[0], 401)
        self.assertEqual(self.request('/boards')[0], 401)
        self.assertEqual(self.request('/boards', code='WRONG')[0], 401)
        self.assertEqual(self.request('/rooms', 'POST', {'name': '  '})[0], 422)
        codes = {self.request('/rooms', 'POST', {'name': 'Otra'})[1]['code'] for _ in range(10)}
        self.assertEqual(len(codes), 10)

    def test_shared_room_and_hierarchy(self):
        _, joined = self.request('/rooms/join', 'POST', {'code': self.code})
        status, boards = self.request('/boards', code=joined['code'])
        self.assertEqual(status, 200)
        self.assertEqual(boards, [self.board])
        self.assertEqual(self.request('/boards/' + str(self.board['id']) + '/lists', code=self.code)[1], [self.list])
        self.assertEqual(self.request('/boards/999999/lists', code=self.code)[0], 404)

    def test_other_room_cannot_read_or_write_nested_resources(self):
        task = self.task()
        other = self.request('/rooms', 'POST', {'name': 'Privada'})[1]['code']
        for path, method, body in [
            ('/boards/' + str(self.board['id']) + '/lists', 'GET', None),
            ('/boards/' + str(self.board['id']) + '/lists', 'POST', {'name': 'Intrusa'}),
            ('/lists/' + str(self.list['id']) + '/tasks?start=2026-12-24&end=2026-12-25', 'GET', None),
            ('/lists/' + str(self.list['id']) + '/tasks', 'POST', {'title': 'Intrusa', 'start_date': '2026-12-24'}),
            ('/tasks/' + str(task['id']) + '/history', 'GET', None),
        ]:
            with self.subTest(path=path, method=method):
                self.assertEqual(self.request(path, method, body, other)[0], 404)
        self.assertEqual(self.mark(task, code=other)[0], 404)

    def test_once_mark_unmark_and_history(self):
        task = self.task('once')
        self.assertEqual(self.mark(task, completed=False)[0], 200)
        self.assertEqual(self.history(task), [])
        status, first = self.mark(task)
        self.assertEqual(status, 200)
        self.assertTrue(first['completed'])
        self.assertTrue(first['completed_at'].endswith('+00:00'))
        self.assertEqual(self.mark(task)[1], first)
        self.assertEqual(len(self.history(task)), 1)
        self.assertIsNone(self.mark(task, completed=False)[1]['completed_at'])
        self.assertEqual([e['completed'] for e in self.history(task)], [0, 1])
        self.mark(task)
        self.assertEqual(len(self.history(task)), 3)
        self.assertEqual(self.mark(task, '2026-12-25')[0], 400)
        self.assertEqual(len(self.tasks('2027-01-01', '2027-01-01')[1][0]['occurrences']), 1)

    def test_daily_occurrences_preserve_independent_marks(self):
        task = self.task()
        first = self.mark(task)[1]
        self.mark(task, '2026-12-25')
        self.mark(task, '2026-12-25', False)
        occurrences = self.tasks()[1][0]['occurrences']
        self.assertEqual(occurrences[0]['completed_at'], first['completed_at'])
        self.assertFalse(occurrences[1]['completed'])
        self.assertEqual(len(self.history(task)), 3)
        self.assertEqual(self.mark(task, '2026-12-23')[0], 400)

    def test_weekly_and_year_boundary(self):
        task = self.task('weekly')
        status, tasks = self.tasks('2026-12-23', '2027-01-07')
        self.assertEqual(status, 200)
        self.assertEqual([o['date'] for o in tasks[0]['occurrences']], ['2026-12-24', '2026-12-31', '2027-01-07'])
        self.assertEqual(self.mark(task, '2026-12-25')[0], 400)
        self.assertEqual(self.mark(task, '2026-12-31')[0], 200)

    def test_leap_day_and_before_start(self):
        self.task('daily', '2028-02-28')
        occurrences = self.tasks('2028-02-28', '2028-03-01')[1][0]['occurrences']
        self.assertEqual([o['date'] for o in occurrences], ['2028-02-28', '2028-02-29', '2028-03-01'])
        self.assertEqual(self.tasks()[1][0]['occurrences'], [])

    def test_invalid_inputs_and_ranges(self):
        path = '/lists/' + str(self.list['id']) + '/tasks'
        for body in [
            {'title': ' ', 'start_date': '2026-12-24'},
            {'title': 'X', 'start_date': '2026-02-30'},
            {'title': 'X', 'start_date': '2026-12-24', 'recurrence': 'monthly'},
            {'title': 'X', 'start_date': '2026-12-24', 'extra': 1},
        ]:
            self.assertEqual(self.request(path, 'POST', body, self.code)[0], 422)
        self.assertEqual(self.tasks('2026-12-25', '2026-12-24')[0], 400)
        self.assertEqual(self.tasks('2026-01-01', '2028-01-01')[0], 400)
        self.assertEqual(self.tasks('invalid', '2026-12-24')[0], 422)
        task = self.task()
        self.assertEqual(self.mark(task, completed='false')[0], 422)
        self.assertEqual(self.mark(task, 'not-a-date')[0], 422)

    def test_persistence_after_store_reopen(self):
        task = self.task()
        first = self.mark(task)[1]
        reopened = Store(self.db)
        self.assertEqual(reopened.room(self.code)['id'], self.room['id'])
        self.assertEqual(reopened.history(self.room['id'], task['id'])[0]['changed_at'], first['completed_at'])

    def test_concurrent_repeated_put_is_idempotent(self):
        task = self.task()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.mark(task), range(8)))
        self.assertTrue(all(status == 200 for status, _ in results))
        self.assertEqual(len({r['completed_at'] for _, r in results}), 1)
        self.assertEqual(len(self.history(task)), 1)

    def test_board_types_are_explicit_and_simple_is_atomic(self):
        status, simple = self.request('/boards', 'POST', {'name': 'Rutinas', 'kind': 'simple'}, self.code)
        self.assertEqual(status, 201)
        self.assertEqual(simple['kind'], 'simple')
        lists = self.request('/boards/' + str(simple['id']) + '/lists', code=self.code)[1]
        self.assertEqual([l['id'] for l in lists], [simple['list_id']])
        self.assertEqual(self.request('/boards/' + str(simple['id']) + '/lists', 'POST', {'name': 'Extra'}, self.code)[0], 409)
        _, multiple = self.request('/boards', 'POST', {'name': 'Rutinas', 'kind': 'multiple'}, self.code)
        self.assertEqual(multiple['kind'], 'multiple')
        self.assertIsNone(multiple['list_id'])
        for name in ['Una', 'Otra']:
            self.assertEqual(self.request('/boards/' + str(multiple['id']) + '/lists', 'POST', {'name': name}, self.code)[0], 201)
        self.assertEqual(self.request('/boards', 'POST', {'name': 'X', 'kind': 'auto'}, self.code)[0], 422)

    def test_items_need_only_title_and_pending_order(self):
        path = '/lists/' + str(self.list['id']) + '/items'
        status, first = self.request(path, 'POST', {'title': 'Pan'}, self.code)
        self.assertEqual(status, 201)
        self.assertIsNone(first['completed_at'])
        self.assertNotIn('start_date', first)
        self.assertNotIn('recurrence', first)
        _, second = self.request(path, 'POST', {'title': 'Leche'}, self.code)
        self.request('/items/' + str(first['id']) + '/completion', 'PUT', {'completed': True}, self.code)
        self.assertEqual([r['id'] for r in self.request(path, code=self.code)[1]], [second['id'], first['id']])
        for body in [{'title': ' '}, {'title': 'X', 'start_date': '2026-12-24'}, {'title': 'X', 'recurrence': 'daily'}]:
            self.assertEqual(self.request(path, 'POST', body, self.code)[0], 422)

    def test_item_quantities_round_trip_and_validation(self):
        path = '/lists/' + str(self.list['id']) + '/items'
        for quantity, unit in [(0, 'Un'), (-2, 'Kg'), (1.5, 'Un'), (2, 'L'), (True, 'Un'),
                               ('2', 'Kg'), (float('inf'), 'Kg'), (float('nan'), 'Gr')]:
            status, _ = self.request(path, 'POST', {'title': 'Pan', 'quantity': quantity, 'unit': unit}, self.code)
            self.assertEqual(status, 422, (quantity, unit))
        status, item = self.request(path, 'POST', {'title': 'Pan', 'quantity': 1.25, 'unit': 'Kg'}, self.code)
        self.assertEqual(status, 201)
        self.assertEqual((item['quantity'], item['unit']), (1.25, 'Kg'))
        base = '/items/' + str(item['id'])
        self.assertEqual(self.request(base, 'PATCH', {'unit': 'Un'}, self.code)[0], 422)
        status, item = self.request(base, 'PATCH', {'quantity': 1250.5, 'unit': 'Gr'}, self.code)
        self.assertEqual(status, 200)
        self.assertEqual((item['quantity'], item['unit']), (1250.5, 'Gr'))
        self.assertEqual(self.request(base, 'PATCH', {'quantity': 1250.5}, self.code)[0], 200)
        self.assertEqual(self.request(path, code=self.code)[1], [item])
        self.assertEqual(self.request(base + '/completion', 'PUT', {'completed': True}, self.code)[1]['unit'], 'Gr')
        events = self.request(base + '/history', code=self.code)[1]
        self.assertEqual([(e['event_type'], e['quantity'], e['unit']) for e in events],
                         [('completion', 1250.5, 'Gr'), ('updated', 1250.5, 'Gr'), ('created', 1.25, 'Kg')])

    def test_edit_and_soft_delete_preserve_history_and_room_scope(self):
        path = '/lists/' + str(self.list['id']) + '/items'
        _, item = self.request(path, 'POST', {'title': 'Pan', 'quantity': 2, 'unit': 'Un', 'actor': 'Ana'}, self.code)
        base = '/items/' + str(item['id'])
        other = self.request('/rooms', 'POST', {'name': 'Otra sala'})[1]['code']
        for method, body in [('PATCH', {'title':'Intruso'}), ('DELETE', None)]:
            self.assertEqual(self.request(base, method, body, other)[0], 404)
            self.assertEqual(self.request(base, method, body)[0], 401)
        _, completed = self.request(base + '/completion', 'PUT', {'completed': True, 'actor':'Ana'}, self.code)
        for invalid in [{'title': ' '}, {'title': None}, {'quantity': 1.5, 'unit': 'Un'}]:
            self.assertEqual(self.request(base, 'PATCH', invalid, self.code)[0], 422)
        status, updated = self.request(base, 'PATCH', {'title': '  Pan integral  ', 'quantity': 0.5, 'unit': 'Kg', 'actor':'Beto'}, self.code)
        self.assertEqual(status, 200)
        self.assertEqual((updated['title'], updated['quantity'], updated['unit']), ('Pan integral', 0.5, 'Kg'))
        self.assertEqual(updated['completed_at'], completed['completed_at'])
        self.assertEqual(updated['created_at'], item['created_at'])
        self.assertEqual(updated['created_by'], 'Ana')
        self.assertEqual(self.request(base, 'PATCH', {'title':'Pan integral'}, self.code)[0], 200)
        history = self.request(base + '/history', code=self.code)[1]
        self.assertEqual([(h['event_type'], h['title']) for h in history], [('updated','Pan integral'), ('completion','Pan'), ('created','Pan')])
        self.assertEqual(history[0]['actor'], 'Beto')
        self.assertEqual(self.request(base, 'DELETE', code=self.code)[0], 200)
        self.assertEqual(self.request(base, 'DELETE', code=self.code)[0], 200)
        self.assertEqual(self.request(path, code=self.code)[1], [])
        self.assertEqual(self.request(base, 'PATCH', {'title':'No'}, self.code)[0], 404)
        self.assertEqual(self.request(base + '/completion', 'PUT', {'completed':False}, self.code)[0], 404)
        history = self.request(base + '/history', code=self.code)[1]
        self.assertEqual([h['event_type'] for h in history], ['deleted','updated','completion','created'])
        reopened = Store(self.db)
        self.assertEqual(reopened.items(self.room['id'], self.list['id']), [])
        self.assertEqual(reopened.item_history(self.room['id'], item['id']), history)

    def test_item_timestamp_history_idempotence_and_reopen(self):
        _, item = self.request('/lists/' + str(self.list['id']) + '/items', 'POST', {'title': 'Pan'}, self.code)
        path = '/items/' + str(item['id']) + '/completion'
        _, first = self.request(path, 'PUT', {'completed': True}, self.code)
        self.assertTrue(first['completed_at'].endswith('+00:00'))
        self.assertEqual(self.request(path, 'PUT', {'completed': True}, self.code)[1], first)
        self.request(path, 'PUT', {'completed': False}, self.code)
        reopened = Store(self.db)
        self.assertFalse(reopened.items(self.room['id'], self.list['id'])[0]['completed'])
        history = reopened.item_history(self.room['id'], item['id'])
        self.assertEqual([e['completed'] for e in history], [0, 1])
        self.assertEqual(history[1]['changed_at'], first['completed_at'])
        self.request(path, 'PUT', {'completed': True}, self.code)
        self.assertEqual(len(self.request('/items/' + str(item['id']) + '/history', code=self.code)[1]), 3)
        self.assertEqual(self.request(path, 'PUT', {'completed': 'yes'}, self.code)[0], 422)

    def test_items_concurrent_put(self):
        _, item = self.request('/lists/' + str(self.list['id']) + '/items', 'POST', {'title': 'Pan'}, self.code)
        path = '/items/' + str(item['id']) + '/completion'
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.request(path, 'PUT', {'completed': True}, self.code), range(8)))
        self.assertTrue(all(status == 200 for status, _ in results))
        self.assertEqual(len({r['completed_at'] for _, r in results}), 1)
        self.assertEqual(len(self.request('/items/' + str(item['id']) + '/history', code=self.code)[1]), 1)

    def test_events_are_room_scoped_without_list(self):
        body = {'title': 'Control', 'recurrence': 'weekly', 'start_date': '2026-12-24'}
        status, event = self.request('/events', 'POST', body, self.code)
        self.assertEqual(status, 201)
        self.assertIsNone(event['source_list_id'])
        path = '/events/' + str(event['id'])
        self.assertEqual(self.request(path + '/occurrences/2026-12-25', 'PUT', {'completed': True}, self.code)[0], 400)
        self.assertEqual(self.request(path + '/occurrences/2026-12-31', 'PUT', {'completed': True}, self.code)[0], 200)
        events = self.request('/events?start=2026-12-24&end=2026-12-31', code=self.code)[1]
        self.assertEqual([o['completed'] for o in events[0]['occurrences']], [False, True])
        self.assertEqual(len(self.request(path + '/history', code=self.code)[1]), 1)
        self.assertEqual(self.request('/lists/' + str(self.list['id']) + '/items', code=self.code)[1], [])

    def test_new_resources_are_isolated_between_rooms(self):
        _, item = self.request('/lists/' + str(self.list['id']) + '/items', 'POST', {'title': 'Pan'}, self.code)
        _, event = self.request('/events', 'POST', {'title': 'Evento', 'start_date': '2026-12-24'}, self.code)
        other = self.request('/rooms', 'POST', {'name': 'Otra'})[1]['code']
        for path, method, body in [
            ('/lists/' + str(self.list['id']) + '/items', 'GET', None),
            ('/lists/' + str(self.list['id']) + '/items', 'POST', {'title': 'X'}),
            ('/items/' + str(item['id']) + '/completion', 'PUT', {'completed': True}),
            ('/items/' + str(item['id']) + '/history', 'GET', None),
            ('/events/' + str(event['id']) + '/occurrences/2026-12-24', 'PUT', {'completed': True}),
            ('/events/' + str(event['id']) + '/history', 'GET', None),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.request(path, method, body, other)[0], 404)
                self.assertEqual(self.request(path, method, body)[0], 401)
        self.assertEqual(self.request('/events?start=2026-12-24&end=2026-12-25', code=other)[1], [])

    def test_two_participants_attribution_and_idempotence(self):
        path = '/lists/' + str(self.list['id']) + '/items'
        status, item = self.request(path, 'POST', {'title': 'Pan', 'actor': '  Matías  '}, self.code)
        self.assertEqual(status, 201)
        self.assertEqual(item['created_by'], 'Matías')
        completion = '/items/' + str(item['id']) + '/completion'
        _, mark = self.request(completion, 'PUT', {'completed': True, 'actor': 'Gisela'}, self.code)
        self.assertEqual(mark['completed_by'], 'Gisela')
        self.assertEqual(self.request(completion, 'PUT', {'completed': True, 'actor': 'Otra persona'}, self.code)[1], mark)
        _, undone = self.request(completion, 'PUT', {'completed': False, 'actor': 'Matías'}, self.code)
        self.assertIsNone(undone['completed_by'])
        history = self.request('/items/' + str(item['id']) + '/history', code=self.code)[1]
        self.assertEqual([h['actor'] for h in history], ['Matías', 'Gisela'])
        self.assertEqual(self.request(path, 'POST', {'title': 'X', 'actor': ' '}, self.code)[0], 422)
        self.assertEqual(self.request(path, 'POST', {'title': 'X', 'actor': 'x'*81}, self.code)[0], 422)
        self.assertEqual(Store(self.db).items(self.room['id'], self.list['id'])[0]['created_by'], 'Matías')

    def test_recurring_attribution_is_per_occurrence(self):
        _, event = self.request('/events', 'POST', {'title': 'Regar', 'recurrence': 'daily',
                                'start_date': '2026-12-24', 'actor': 'Matías'}, self.code)
        self.assertEqual(event['created_by'], 'Matías')
        base = '/events/' + str(event['id'])
        for day, actor in [('2026-12-24', 'Gisela'), ('2026-12-25', 'Matías')]:
            result = self.request(base + '/occurrences/' + day, 'PUT', {'completed': True, 'actor': actor}, self.code)[1]
            self.assertEqual(result['completed_by'], actor)
        self.request(base + '/occurrences/2026-12-25', 'PUT', {'completed': False, 'actor': 'Gisela'}, self.code)
        actual = self.request('/events?start=2026-12-24&end=2026-12-25', code=self.code)[1][0]
        self.assertEqual([o['completed_by'] for o in actual['occurrences']], ['Gisela', None])
        self.assertEqual([h['actor'] for h in self.request(base + '/history', code=self.code)[1]],
                         ['Gisela', 'Matías', 'Gisela'])

    def test_legacy_endpoints_write_the_shared_event_model(self):
        legacy = self.task('daily')
        base = '/events/' + str(legacy['id'])
        self.mark(legacy)
        events = self.request('/events?start=2026-12-24&end=2026-12-25', code=self.code)[1]
        self.assertEqual(events[0]['id'], legacy['id'])
        self.assertTrue(events[0]['occurrences'][0]['completed'])
        self.request(base + '/occurrences/2026-12-24', 'PUT', {'completed': False}, self.code)
        self.assertFalse(self.tasks()[1][0]['occurrences'][0]['completed'])
        self.assertEqual(self.history(legacy), self.request(base + '/history', code=self.code)[1])
        self.assertEqual([e['completed'] for e in self.history(legacy)], [0, 1])
        with Store(self.db).connect() as db:
            for table in ('tasks', 'completions', 'events'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
