import tempfile,sqlite3,json
from pathlib import Path
from datetime import datetime
from contextlib import closing
import config
import app as server
from init_db import create_database

def run():
 results=[]
 def check(name,ok):
  assert ok,name
  results.append({'항목':name,'결과':'통과'})
 with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as td:
  config.DATABASE=str(Path(td)/'test.db');server.app.config.update(DATABASE=config.DATABASE,TESTING=True)
  create_database();server.now_kst=lambda:datetime(2026,10,6,22,0,tzinfo=server.KST)
  def sql(q,args=()):
   with closing(sqlite3.connect(config.DATABASE)) as db,db:return db.execute(q,args).fetchall()
  c=server.app.test_client();c.get('/login')
  with c.session_transaction() as s:token=s['csrf_token']
  c.post('/login',data=dict(username='0000001',password='Studnet123!',csrf_token=token))
  def post(url):
   with c.session_transaction() as s:token=s['csrf_token']
   return c.post(url,data={'csrf_token':token},follow_redirects=True)
  mid=sql("SELECT id FROM menus WHERE menu_date='2026-10-06' AND meal_type='중식'")[0][0]
  config.DEMO_MODE=False;post(f'/reserve/{mid}')
  check('정상 모드는 야간 예약 차단',not sql('SELECT id FROM reservations'))
  config.DEMO_MODE=True;post(f'/reserve/{mid}')
  rid=sql('SELECT id FROM reservations')[0][0]
  check('시연 모드 야간 예약 허용',len(sql('SELECT id FROM reservations'))==1)
  post(f'/reserve/{mid}');check('시연 중 중복 예약 차단',len(sql('SELECT id FROM reservations'))==1)
  check('예약내역 야간 취소 버튼 표시','취소' in c.get('/reservations').get_data(as_text=True))
  post(f'/reservations/{rid}/cancel');check('시연 중 야간 취소 허용',sql('SELECT status FROM reservations')[0][0]=='취소')
  future=sql("SELECT id FROM menus WHERE menu_date='2026-10-13' AND meal_type='중식'")[0][0]
  post(f'/reserve/{future}');check('시연 중 다른 날짜 예약 허용',len(sql("SELECT id FROM reservations WHERE status<>'취소'"))==1)
  before=sql('SELECT * FROM reservations')
  closed=sql("SELECT id FROM menus WHERE menu_date='2026-10-16' AND meal_type='조식'")[0][0]
  post(f'/reserve/{closed}');check('시연 중 운영 중단 식단 차단',before==sql('SELECT * FROM reservations'))
  empty=sql("SELECT id FROM menus WHERE menu_date='2026-10-06' AND meal_type='조식'")[0][0]
  sql('UPDATE menus SET total_quantity=0 WHERE id=?',(empty,));post(f'/reserve/{empty}')
  check('시연 중 매진 식단 차단',before==sql('SELECT * FROM reservations'))
  check('시연 안내와 정상 운영 시간 구분 표시','과제 시연 모드' in c.get('/student').get_data(as_text=True) and '정상 취소 마감' in c.get('/student').get_data(as_text=True))
 Path(__file__).with_name('시연모드_검증결과.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
 print('Demo checks passed:',len(results))

if __name__=='__main__':run()
