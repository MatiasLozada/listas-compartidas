import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import Request, build_opener, HTTPCookieProcessor
from urllib.error import HTTPError
from http.cookiejar import CookieJar

import uvicorn
from backend.main import create_app
from backend.store import Store

class UrukAPITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2] / '.test-data')
        cls.db = Path(cls.temp.name) / 'uruk.sqlite3'
        old = Store(cls.db)
        cls.legacy_room = old.create_room('Sala anterior')
        cls.legacy_list = old.create_board(cls.legacy_room['id'],'Compras','simple')['list_id']
        old.create_item(cls.legacy_room['id'],cls.legacy_list,'Anterior','Matías')
        cls.sock = socket.socket()
        cls.sock.bind(('127.0.0.1', 0))
        cls.base = 'http://127.0.0.1:' + str(cls.sock.getsockname()[1]) + '/api/v1'
        cls.server = uvicorn.Server(uvicorn.Config(create_app(cls.db),log_level='error',lifespan='off'))
        cls.thread = threading.Thread(target=cls.server.run,kwargs={'sockets':[cls.sock]},daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started: break
            time.sleep(.05)
        assert cls.server.started

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(10); cls.sock.close(); cls.temp.cleanup()

    def call(self, client, method, path, body=None, code=None):
        headers={'Content-Type':'application/json'}
        if code: headers['X-Room-Code']=code
        req=Request(self.base+path,method=method,headers=headers,
                   data=json.dumps(body).encode() if body is not None else None)
        try:
            with client.open(req,timeout=10) as response:
                return response.status,json.load(response),response.headers
        except HTTPError as e:
            with e: return e.code,json.load(e),e.headers

    def test_accounts_calendar_and_legacy(self):
        c1,c2,anon=[build_opener(HTTPCookieProcessor(CookieJar())) for _ in range(3)]
        code=self.legacy_room['code']
        self.assertEqual(self.call(anon,'GET','/boards',code=code)[0],401)
        self.assertEqual(self.call(anon,'POST','/rooms/join',{'code':code})[0],401)
        password='test password only'
        a=self.call(c1,'POST','/auth/register',{'username':'matias-a','display_name':'Matías','password':password})
        b=self.call(c2,'POST','/auth/register',{'username':'matias-b','display_name':'Matías','password':password})
        self.assertEqual(a[0],201);self.assertEqual(b[0],201)
        self.assertNotEqual(a[1]['id'],b[1]['id'])
        self.assertIn('HttpOnly',a[2]['Set-Cookie']);self.assertIn('samesite=strict',a[2]['Set-Cookie'].lower())
        self.assertNotIn('token',a[1])
        for c in (c1,c2):
            self.assertEqual(self.call(c,'GET','/boards',code=code)[0],403)
            self.assertEqual(self.call(c,'POST','/rooms/join',{'code':code})[0],200)
        self.assertEqual(self.call(c1,'GET','/auth/rooms')[1],[self.legacy_room])
        items='/lists/'+str(self.legacy_list)+'/items'
        old=self.call(c1,'GET',items,code=code)[1][0]
        self.assertEqual(old['created_by'],'Matías');self.assertIsNone(old['created_by_id'])
        item=self.call(c1,'POST',items,{'title':'Pan','actor':'Impostor'},code)[1]
        self.assertEqual(item['created_by'],'Matías (@matias-a)')
        self.assertEqual(item['created_by_id'],a[1]['id'])
        marked=self.call(c2,'PUT','/items/'+str(item['id'])+'/completion',{'completed':True,'actor':'Impostor'},code)[1]
        self.assertEqual(marked['completed_by'],'Matías (@matias-b)')
        self.assertEqual(marked['completed_by_id'],b[1]['id'])
        status,board,_=self.call(c1,'POST','/boards',{'name':'Rutinas','kind':'calendarized'},code)
        self.assertEqual(status,201)
        self.assertEqual(board['kind'],'calendarized')
        self.assertEqual(self.call(c1,'POST','/boards/'+str(board['id'])+'/lists',{'name':'invalid'},code)[0],409)
        lists='/boards/'+str(board['id'])+'/calendar-lists'
        self.assertEqual(self.call(c1,'GET',lists,code=code)[1],[])
        calendar=self.call(c1,'POST',lists,{'name':'Kine'},code)[1]
        other=self.call(c1,'POST',lists,{'name':'Medicacion'},code)[1]
        self.assertEqual(calendar['board_id'],board['id'])
        self.assertEqual([r['id'] for r in self.call(c1,'GET',lists,code=code)[1]],[calendar['id'],other['id']])
        compat=self.call(c1,'POST','/calendar-lists',{'name':'Compat'},code)[1]
        self.assertNotEqual(compat['board_id'],board['id'])
        self.assertEqual(next(b for b in self.call(c1,'GET','/boards',code=code)[1] if b['id']==compat['board_id'])['kind'],'calendarized')
        path='/calendar-lists/'+str(calendar['id'])
        event=self.call(c1,'POST',path+'/events',{'title':'Kine','recurrence':'weekly','start_date':'2027-01-01','end_date':'2027-01-31','weekdays':[0,2]},code)[1]
        base='/calendar-events/'+str(event['id'])+'/occurrences/'
        for day,state in [('2027-01-04','accepted'),('2027-01-06','rejected')]:
            self.assertEqual(self.call(c2,'PUT',base+day,{'status':state},code)[0],200)
        result=self.call(c1,'GET',path+'/month?year=2027&month=1',code=code)[1]
        self.assertEqual(result['counts'],{'planned':8,'accepted':1,'rejected':1,'pending':6})
        history=self.call(c1,'GET',base+'2027-01-06/history',code=code)[1]
        self.assertEqual(history[0]['actor_id'],b[1]['id'])
        # Existing separate lists remain in storage; their events appear in one calendar.
        self.assertEqual(self.call(c1,'POST','/calendar-lists/'+str(other['id'])+'/events',
                         {'title':'Medicacion','recurrence':'once','start_date':'2027-01-04'},code)[0],201)
        merged='/boards/'+str(board['id'])+'/calendar'
        result=self.call(c1,'GET',merged+'/month?year=2027&month=1',code=code)[1]
        self.assertEqual(result['counts'],{'planned':9,'accepted':1,'rejected':1,'pending':7})
        self.assertEqual({e['title'] for e in result['events']},{'Kine','Medicacion'})
        self.assertEqual(self.call(c1,'GET',path+'/month?year=2027&month=1',code=code)[1]['counts']['planned'],8)
        # Empty calendar board accepts events directly; no manual list creation.
        _,new_board,_=self.call(c1,'POST','/boards',{'name':'Directo','kind':'calendarized'},code)
        direct='/boards/'+str(new_board['id'])+'/calendar'
        self.assertEqual(self.call(c1,'GET',direct+'/month?year=2027&month=1',code=code)[1]['counts']['planned'],0)
        for title in ['Evento A','Evento B']:
            self.assertEqual(self.call(c1,'POST',direct+'/events',{'title':title,'recurrence':'once','start_date':'2027-01-04'},code)[0],201)
        self.assertEqual(self.call(c1,'GET',direct+'/month?year=2027&month=1',code=code)[1]['counts']['planned'],2)
        self.assertEqual(len(self.call(c1,'GET','/boards/'+str(new_board['id'])+'/calendar-lists',code=code)[1]),1)
        simple_id=next(b['id'] for b in self.call(c1,'GET','/boards',code=code)[1] if b['kind']=='simple')
        self.assertEqual(self.call(c1,'GET','/boards/'+str(simple_id)+'/calendar/month?year=2027&month=1',code=code)[0],404)
        self.assertEqual(self.call(anon,'GET',direct+'/month?year=2027&month=1',code=code)[0],401)

        self.assertEqual(self.call(c1,'POST','/auth/logout')[0],200)
        self.assertEqual(self.call(c1,'GET','/boards',code=code)[0],401)
        self.assertEqual(self.call(c1,'POST','/auth/login',{'username':'MATIAS-A','password':password})[0],200)
        self.assertEqual(self.call(c1,'GET','/auth/rooms')[1],[self.legacy_room])
