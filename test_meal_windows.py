"""실제 운영 DB를 변경하지 않는 새 작업본 검증."""
import json
import sqlite3
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime
from contextlib import closing
from unittest.mock import patch
import config
import app as server
from init_db import create_database
from diet_sync import parse_diet, store_diet


def run():
    config.DEMO_MODE = False
    results=[]
    def check(name, ok):
        assert ok, name
        results.append({'항목':name,'결과':'통과'})
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as td:
        config.DATABASE=str(Path(td)/'test.db')
        server.app.config.update(DATABASE=config.DATABASE,TESTING=True)
        create_database()
        fixed=datetime(2026,10,6,9,0,tzinfo=server.KST)
        server.now_kst=lambda:fixed
        def sql(q,args=()):
            with closing(sqlite3.connect(config.DATABASE)) as db,db:
                return db.execute(q,args).fetchall()
        def post(c,url,**data):
            with c.session_transaction() as s: token=s['csrf_token']
            return c.post(url,data={'csrf_token':token,**data},follow_redirects=True)
        def login(name='0000001',pw='Studnet123!'):
            c=server.app.test_client();c.get('/login');post(c,'/login',username=name,password=pw);return c
        def snapshot():
            return [sql('SELECT * FROM '+t) for t in ['reservations','tickets','notifications']]
        def reset():
            sql('DELETE FROM notifications');sql('DELETE FROM tickets');sql('DELETE FROM reservations')
        client=login();admin=login('admin','Admin123!')
        check('공식 및 첨부 식단 15일 조식·중식 총 30건',sql('SELECT count(*) FROM menus')[0][0]==30)
        ids=dict(sql("SELECT meal_type,id FROM menus WHERE menu_date='2026-10-06'"))
        for meal, stamps in [('조식',[('08:59:59',False),('09:00:00',True),('09:39:59',True),('09:40:00',False),('09:40:01',False),('09:59:59',False)]),('중식',[('11:59:59',False),('12:00:00',True),('12:59:59',True),('13:00:00',False),('13:00:01',False),('13:19:59',False)])]:
            for clock,allow in stamps:
                reset();h,m,s=map(int,clock.split(':'));fixed=fixed.replace(hour=h,minute=m,second=s)
                post(client,f'/reserve/{ids[meal]}')
                counts=[sql('SELECT count(*) FROM '+t)[0][0] for t in ['reservations','tickets','notifications']]
                check(meal+' 예약 경계 '+clock,counts==([1,1,1] if allow else [0,0,0]))
        fixed=fixed.replace(hour=12,minute=30,second=0)
        html=client.get('/student').get_data(as_text=True)
        check('공식 오늘 도시락과 고추마요순살치킨 표시', '도시락' in html and '고추마요순살치킨' in html and '12:00–13:00' in html)
        check('날짜 조회는 해당 날짜 공식 식단만 표시','언양식불고기' in client.get('/student?date=2026-10-07').get_data(as_text=True) and '고추마요순살치킨' not in client.get('/student?date=2026-10-07').get_data(as_text=True))
        check('식단 없는 날짜 안내', '등록된 공식 식단이 없습니다' in client.get('/student?date=2026-10-10').get_data(as_text=True))
        check('잘못된 날짜 400',client.get('/student?date=bad').status_code==400)
        reset()
        holiday=sql("SELECT id FROM menus WHERE menu_date='2026-10-09' AND meal_type='중식'")[0][0]
        fixed=fixed.replace(day=9)
        r=post(client,f'/reserve/{holiday}')
        check('한글날 운영 안함 직접 예약 차단','운영하지 않는 식단' in r.get_data(as_text=True) and snapshot()==[[],[],[]])
        fixed=fixed.replace(day=6)
        future=sql("SELECT id FROM menus WHERE menu_date='2026-10-07' AND meal_type='중식'")[0][0]
        post(client,f'/reserve/{future}')
        check('다음날 식단을 오늘 예약하는 요청 차단',snapshot()==[[],[],[]])
        sql('UPDATE menus SET total_quantity=0 WHERE id=?',(ids['중식'],));post(client,f"/reserve/{ids['중식']}")
        check('수량 0 예약 차단',snapshot()==[[],[],[]])
        sql('UPDATE menus SET total_quantity=1 WHERE id=?',(ids['중식'],))
        clients=[login(),login('0000002','Student123!')];barrier=threading.Barrier(2)
        def reserve_last(c):
            barrier.wait();return post(c,f"/reserve/{ids['중식']}").status_code
        with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(reserve_last,clients))
        check('마지막 수량 동시 요청 예약·식권·알림 각 1건',statuses==[200,200] and [len(x) for x in snapshot()]==[1,1,1])
        reset();sql('UPDATE menus SET total_quantity=100 WHERE id=?',(ids['중식'],))
        post(client,f"/reserve/{ids['중식']}")
        rid=sql('SELECT id FROM reservations')[0][0];code=sql('SELECT code FROM tickets')[0][0]
        before=snapshot();r=post(client,f'/admin/reservations/{rid}/prepare')
        check('학생 관리자 준비 요청 거부',r.status_code==403 and before==snapshot())
        before=snapshot();r=post(client,'/admin/diet/sync')
        check('학생 공식 식단 갱신 요청 거부',r.status_code==403 and before==snapshot())
        post(admin,f'/admin/reservations/{rid}/prepare');post(admin,f'/admin/reservations/{rid}/prepare')
        check('중식 준비 알림 중복 방지',sql("SELECT count(*) FROM notifications WHERE event_type='준비완료'")[0][0]==1)
        post(admin,'/admin/receive',ticket_code=code);before=snapshot();post(admin,'/admin/receive',ticket_code=code);post(client,f'/reservations/{rid}/cancel')
        check('중식 수령 완료 재사용·취소 거부',before==snapshot() and sql('SELECT status FROM reservations')[0][0]=='수령 완료')
        before=sql('SELECT id,total_quantity FROM menus');snap=json.loads((Path(__file__).parent/'data'/'official_diet.json').read_text(encoding='utf-8'))
        with closing(sqlite3.connect(config.DATABASE)) as db, db:store_diet(db,snap['rows'])
        check('공식 식단 재수입 시 메뉴 ID·수량 유지',before==sql('SELECT id,total_quantity FROM menus'))
        before=sql('SELECT * FROM menus')
        with patch('diet_sync.fetch_diet',side_effect=ValueError('검증용 수집 실패')):
            r=post(admin,'/admin/diet/sync')
        check('공식 사이트 실패 시 기존 식단 보존',before==sql('SELECT * FROM menus') and '기존 식단을 유지' in r.get_data(as_text=True))
        try:parse_diet('<caption>메디컬캠퍼스 식단</caption>메트로폴캠퍼스(경기도 양주)')
        except ValueError:rejected=True
        else:rejected=False
        check('다른 캠퍼스 식단 입력 거부',rejected)
        reset();fixed=fixed.replace(hour=9,minute=30)
        post(client,f"/reserve/{ids['조식']}");rid=sql('SELECT id FROM reservations')[0][0]
        post(client,f'/reservations/{rid}/cancel');before=snapshot();post(client,f'/reservations/{rid}/cancel')
        check('조식 정상 예약·취소 및 반복 취소 거부',sql('SELECT status FROM reservations')[0][0]=='취소' and before==snapshot())
        for meal, booking, clocks in [('조식',(9,30),[(9,39,59),(9,40,0),(9,40,1)]),('중식',(12,30),[(12,59,59),(13,0,0),(13,0,1)])]:
            for index,(hour,minute,second) in enumerate(clocks):
                reset();fixed=fixed.replace(hour=booking[0],minute=booking[1],second=0)
                post(client,f"/reserve/{ids[meal]}")
                rid=sql('SELECT id FROM reservations')[0][0]
                before=snapshot();fixed=fixed.replace(hour=hour,minute=minute,second=second)
                post(client,f'/reservations/{rid}/cancel')
                check(meal+f' 취소 경계 {hour:02}:{minute:02}:{second:02}',sql('SELECT status FROM reservations')[0][0]=='취소' if index==0 else before==snapshot())
    output=Path(__file__).with_name('새작업본_검증결과.json')
    output.write_text(json.dumps({'검증시각':datetime.now(server.KST).isoformat(),'결과':results},ensure_ascii=False,indent=2),encoding='utf-8')
    print('새 작업본 검증 통과:',len(results))

if __name__=='__main__':run()
