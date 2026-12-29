"""Historical unauthenticated v1.2 verifier. For Uruk v2 use test_uruk_api and smoke."""
import argparse
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen


def verify(path, base):
    def get(route, code=None):
        headers = {'X-Room-Code': code} if code else {}
        with urlopen(Request(base + route, headers=headers), timeout=10) as response:
            return json.load(response)
    assert get('/openapi.json')['info']['version'] == '1.2.0', 'Versión HTTP inesperada'
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        assert db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0] == 3
        rooms = [dict(r) for r in db.execute('SELECT * FROM rooms ORDER BY id')]
        events_checked = histories_checked = states_checked = 0
        for room in rooms:
            assert get('/api/v1/room', room['code']) == room
            expected_boards = [dict(r) for r in db.execute('SELECT * FROM boards WHERE room_id=? ORDER BY id',(room['id'],))]
            actual_boards = get('/api/v1/boards', room['code'])
            assert [{key: b[key] for key in ref} for b, ref in zip(actual_boards, expected_boards)] == expected_boards
            assert len(actual_boards) == len(expected_boards)
            for board in expected_boards:
                expected_lists = [dict(r) for r in db.execute('SELECT * FROM lists WHERE board_id=? ORDER BY id',(board['id'],))]
                assert get('/api/v1/boards/' + str(board['id']) + '/lists', room['code']) == expected_lists
            day = date.today().isoformat()
            actual = get('/api/v1/events?start=' + day + '&end=' + day, room['code'])
            expected = [dict(r) for r in db.execute('SELECT * FROM scheduled_events WHERE room_id=? ORDER BY id',(room['id'],))]
            assert len(actual) == len(expected)
            for event, reference in zip(actual, expected):
                assert {key: event[key] for key in reference} == reference
                history = [dict(r) for r in db.execute(
                    'SELECT occurrence_date,completed,changed_at,actor FROM scheduled_history WHERE task_id=? ORDER BY id DESC', (event['id'],))]
                assert get('/api/v1/events/' + str(event['id']) + '/history', room['code']) == history
                assert get('/api/v1/tasks/' + str(event['id']) + '/history', room['code']) == history
                events_checked += 1
                histories_checked += len(history)
                for mark in db.execute('SELECT * FROM scheduled_completions WHERE task_id=?', (event['id'],)):
                    day = mark['occurrence_date']
                    current = get('/api/v1/events?start=' + day + '&end=' + day, room['code'])
                    task = next(t for t in current if t['id'] == event['id'])
                    occurrence = next(o for o in task['occurrences'] if o['date'] == day)
                    assert occurrence['completed_at'] == mark['completed_at']
                    assert occurrence['completed_by'] == mark['completed_by']
                    assert occurrence['completed'] == (mark['completed_at'] is not None)
                    states_checked += 1
    report = {'api_version_matches_expected': True,
              'rooms_visible': len(rooms), 'events_visible': events_checked,
              'history_records_equal': histories_checked, 'completion_states_equal': states_checked,
              'integrity_check': 'ok', 'foreign_key_errors': 0, 'rooms_match_database': True}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True)
    parser.add_argument('--base', default='http://127.0.0.1:8000')
    args = parser.parse_args()
    verify(args.db, args.base)
