"""실제 HTTP 처리와 SQLite 값을 검증하는 재실행 가능한 T-01~T-20 테스트.
독립 임시 DB만 사용하며 사용자의 cafeteria.db는 변경하지 않는다.
"""
import json
import re
import tempfile
import traceback
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta
from pathlib import Path
from app import create_app
from database import connect,seed_demo,stamp

BASE=datetime(2026,10,4,12)
RESULTS=[]

class Env:
    def __init__(self,capacity=20):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'test.db';self.at=BASE
        self.app=create_app({'TESTING':True,'SECRET_KEY':'test-only-secret','DATABASE':str(self.path),'NOW':lambda:self.at})
        seed_demo(self.path,BASE)
        self.sql('UPDATE menus SET reservation_capacity=?,reservation_open_at=?,reservation_close_at=?,cancel_close_at=?',(capacity,stamp(BASE-timedelta(hours=1)),stamp(BASE+timedelta(hours=1)),stamp(BASE+timedelta(hours=1))))
        self.student=self.login('0000001');self.other=self.login('0000002');self.admin=self.login('admin')
    def sql(self,sql,args=()):
        with closing(connect(self.path)) as db, db:
            cursor=db.execute(sql,args)
            return [dict(r) for r in cursor.fetchall()] if cursor.description else cursor.lastrowid
    def login(self,login):
        client=self.app.test_client();client.get('/login');self.post(client,'/login',{'login_id':login,'password':'demo1234!'});return client
    def post(self,client,url,data=None):
        client.get('/login')
        with client.session_transaction() as s:csrf=s['csrf']
        return client.post(url,data=dict(data or {},csrf=csrf),follow_redirects=True)
    def reserve(self,client=None,mid=1):return self.post(client or self.student,f'/reserve/{mid}')
    def reservation(self):return self.sql('SELECT * FROM reservations ORDER BY id DESC LIMIT 1')[0]
    def code(self):return self.sql('SELECT ticket_code FROM tickets ORDER BY id DESC LIMIT 1')[0]['ticket_code']
    def prepare(self,rid=None):return self.post(self.admin,f'/prepare/{rid or self.reservation()["id"]}')
    def receive(self,code=None):return self.post(self.admin,'/receive',{'ticket_code':code or self.code()})
    def count(self,table):return self.sql(f'SELECT COUNT(*) n FROM {table}')[0]['n']

def has(response,text):assert text in response.get_data(as_text=True),text
def t01(e):
    c=e.app.test_client();has(e.post(c,'/login',{'login_id':'0000001','password':'wrong'}),'올바르지');assert c.get('/menus').status_code==302
    c=e.login('0000001');assert c.get('/menus').status_code==200
    with c.session_transaction() as s:assert s['user_id']==1
    assert e.sql('SELECT password_hash FROM users WHERE id=1')[0]['password_hash']!='demo1234!'
def t02(e):
    has(e.student.get('/menus'),'제육볶음');e.at=BASE+timedelta(days=1);has(e.student.get('/menus'),'오늘 등록된 메뉴가 없습니다')
def t03(e):
    has(e.reserve(),'예약이 완료');assert [e.count(t) for t in ['reservations','tickets','notifications']]==[1,1,1]
    row=e.reservation();assert row['status']=='reserved' and row['reserved_at']==stamp(BASE)
def t04(e):
    start=BASE-timedelta(hours=1);end=BASE+timedelta(hours=1)
    for offset,ok in [(-1,False),(0,True),(1,True)]:
        e.at=start+timedelta(seconds=offset);r=e.reserve(mid=1 if offset<=0 else 2);has(r,'예약이 완료' if ok else '예약 가능 시간이 아닙니다')
    for offset,ok in [(-1,True),(0,False),(1,False)]:
        f=Env();f.at=end+timedelta(seconds=offset);has(f.reserve(),'예약이 완료' if ok else '예약 가능 시간이 아닙니다')
def t05(e):
    e.reserve();has(e.reserve(),'중복 예약');assert e.count('reservations')==1 and e.count('tickets')==1 and e.count('notifications')==1
def t06(e):
    e.sql('UPDATE menus SET reservation_capacity=0 WHERE id=1');has(e.reserve(),'수량이 마감');assert e.count('reservations')==0
    e.sql('UPDATE menus SET reservation_capacity=1 WHERE id=1')
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies=list(pool.map(e.reserve,[e.student,e.other]))
    assert sum('예약이 완료' in r.get_data(as_text=True) for r in replies)==1
    assert e.count('reservations')==1 and e.count('tickets')==1 and e.count('notifications')==1
def t07(e):
    e.reserve();rid=e.reservation()['id'];e.at=BASE+timedelta(hours=1,seconds=-1);has(e.post(e.student,f'/cancel/{rid}'),'예약이 취소');assert e.reservation()['status']=='cancelled'
    for seconds in [0,1]:
        f=Env();f.reserve();rid=f.reservation()['id'];f.at=BASE+timedelta(hours=1,seconds=seconds);has(f.post(f.student,f'/cancel/{rid}'),'취소 가능 시간이 아닙니다');assert f.reservation()['status']=='reserved'
def t08(e):
    e.reserve();rid=e.reservation()['id'];assert e.other.get(f'/ticket/{rid}').status_code==404
    has(e.post(e.other,f'/cancel/{rid}'),'본인 예약만');has(e.other.get('/history'),'예약 내역이 없습니다');has(e.other.get('/notifications'),'알림이 없습니다');assert e.reservation()['status']=='reserved'
def t09(e):
    e.reserve();rid=e.reservation()['id'];e.post(e.student,f'/cancel/{rid}');at=e.reservation()['cancelled_at'];has(e.post(e.student,f'/cancel/{rid}'),'이미 취소');assert e.reservation()['cancelled_at']==at
    e.reserve();rid=e.reservation()['id'];e.receive();has(e.post(e.student,f'/cancel/{rid}'),'수령 완료되어');assert e.reservation()['status']=='received'
def t10(e):
    e.reserve();rid=e.reservation()['id'];r=e.student.get(f'/ticket/{rid}');has(r,e.code());has(r,'name="viewport"');assert e.student.get('/static/style.css').status_code==200
def t11(e):
    e.reserve();rid=e.reservation()['id']
    for path in ['/admin','/admin/ticket']:assert e.student.get(path).status_code==403
    for path,data in [(f'/prepare/{rid}',{}),('/receive',{'ticket_code':e.code()})]:assert e.post(e.student,path,data).status_code==403
    assert e.reservation()['status']=='reserved'
def t12(e):
    e.reserve();e.reserve(e.other);e.post(e.student,f'/cancel/1');r=e.admin.get('/admin?date=2026-10-04');has(r,'予約'.replace('予約','예약 인원'));has(r,'<strong>1</strong>명');assert e.sql("SELECT COUNT(*) n FROM reservations WHERE status!='cancelled'")[0]['n']==1
def t13(e):
    e.reserve();e.prepare();at=e.reservation()['prepared_at'];e.at+=timedelta(seconds=1);has(e.prepare(),'예약 완료 상태만');assert e.reservation()['prepared_at']==at and e.reservation()['status']=='prepared'
    assert e.sql("SELECT COUNT(*) n FROM notifications WHERE event_type='meal_prepared'")[0]['n']==1
def t14(e):
    e.reserve();e.prepare();has(e.receive(),'수령 완료 처리했습니다');assert e.reservation()['status']=='received' and e.reservation()['received_at']==stamp(BASE)
def t15(e):
    has(e.receive('UNKNOWN'),'존재하지 않는');e.reserve();rid=e.reservation()['id'];code=e.code();e.post(e.student,f'/cancel/{rid}');has(e.receive(code),'유효하지 않은');assert e.reservation()['received_at'] is None
def t16(e):
    e.reserve();e.receive();at=e.reservation()['received_at'];e.at+=timedelta(seconds=3);has(e.receive(),'이미 사용된');assert e.reservation()['received_at']==at
    with e.app.test_request_context('/menus'):assert e.app.congestion()['count']==1
def t17(e):
    e.reserve();e.prepare();assert [n['user_id'] for n in e.sql('SELECT user_id FROM notifications')]==[1,1];has(e.other.get('/notifications'),'알림이 없습니다');has(e.student.get('/notifications'),'준비 완료')
def records(e,times):
    e.sql('DELETE FROM notifications');e.sql('DELETE FROM tickets');e.sql('DELETE FROM reservations')
    for i,when in enumerate(times):
        # 서로 다른 학생·메뉴 조합을 사용하여 실제 유일성 제약을 유지한다.
        mid=e.sql('INSERT INTO menus(meal_date,name,reservation_capacity,reservation_open_at,reservation_close_at,cancel_close_at) VALUES(?,?,?,?,?,?)',('2026-10-04',f'집계 테스트{i}',1,stamp(BASE-timedelta(hours=1)),stamp(BASE+timedelta(hours=1)),stamp(BASE+timedelta(hours=1))))
        e.sql("INSERT INTO reservations(user_id,menu_id,status,reserved_at,received_at) VALUES(1,?,'received',?,?)",(mid,stamp(BASE),stamp(when)))
def t18(e):
    records(e,[BASE-timedelta(minutes=10,seconds=1),BASE-timedelta(minutes=10),BASE,BASE+timedelta(seconds=1),BASE,BASE])
    # 취소/미수령 예약의 received_at 값이 있어도 집계하지 않는다.
    e.sql("UPDATE reservations SET status='cancelled' WHERE id=5")
    e.sql("UPDATE reservations SET status='reserved' WHERE id=6")
    with e.app.test_request_context('/menus'):assert e.app.congestion()['count']==2
    e.sql("UPDATE reservations SET status='reserved' WHERE id=2")
    with e.app.test_request_context('/menus'):assert e.app.congestion()['count']==1
def t19(e):
    for count,expect in [(3,'여유'),(4,'보통'),(7,'보통'),(8,'혼잡')]:
        records(e,[BASE]*count)
        with e.app.test_request_context('/menus'):assert e.app.congestion()=={'count':count,'label':expect,'window':10}
def t20(e):
    e.reserve();rid=e.reservation()['id'];has(e.student.get('/history'),'예약 완료');e.prepare();has(e.student.get('/notifications'),'준비 완료');has(e.student.get(f'/ticket/{rid}'),'준비 완료');e.receive();has(e.student.get('/history'),'수령 완료')
    e.reserve(mid=2);rid2=e.reservation()['id'];e.post(e.student,f'/cancel/{rid2}');assert e.reservation()['status']=='cancelled'
    assert [e.count(t) for t in ['reservations','tickets','notifications']]==[2,2,3]

def supplementary():
    """오류를 유도해 트랜잭션 전체 취소와 CSRF 거부를 직접 확인한다."""
    e=Env();e.sql("CREATE TRIGGER reject_notify BEFORE INSERT ON notifications BEGIN SELECT RAISE(ABORT,'fault injected'); END")
    has(e.reserve(),'전체 처리를 취소');assert [e.count(t) for t in ['reservations','tickets','notifications']]==[0,0,0]
    e.sql('DROP TRIGGER reject_notify');e.reserve();e.sql("CREATE TRIGGER reject_prepare_notify BEFORE INSERT ON notifications WHEN NEW.event_type='meal_prepared' BEGIN SELECT RAISE(ABORT,'fault injected'); END")
    has(e.prepare(),'전체 처리를 취소');assert e.reservation()['status']=='reserved' and e.reservation()['prepared_at'] is None and e.count('notifications')==1
    assert e.student.post('/reserve/2',data={}).status_code==400
    e.sql('DROP TRIGGER reject_prepare_notify');e.post(e.student,'/cancel/1');e.prepare(1);assert e.reservation()['status']=='cancelled'

def run():
    out=Path(__file__).parent/'verification';out.mkdir(exist_ok=True)
    for i,fn in enumerate([t01,t02,t03,t04,t05,t06,t07,t08,t09,t10,t11,t12,t13,t14,t15,t16,t17,t18,t19,t20],1):
        result={'id':f'T-{i:02}','status':'통과','scope':'Flask 테스트 클라이언트·SQLite'}
        try:fn(Env())
        except Exception:
            result.update(status='실패',detail=traceback.format_exc())
        if i==10 and result['status']=='통과':result.update(status='부분 확인',scope='HTTP·식권 문구·반응형 선언 확인; 실제 화면·휴대폰 검증 별도')
        RESULTS.append(result);print(result['id'],result['status'])
    try:supplementary();RESULTS.append({'id':'추가','status':'통과','scope':'예약·준비 알림 오류 전체 취소, CSRF, 취소 예약 준비 거부'})
    except Exception:RESULTS.append({'id':'추가','status':'실패','detail':traceback.format_exc()})
    (out/'test_results.json').write_text(json.dumps(RESULTS,ensure_ascii=False,indent=2),encoding='utf8')
    assert not any(r['status']=='실패' for r in RESULTS),json.dumps(RESULTS,ensure_ascii=False,indent=2)
if __name__=='__main__':run()


