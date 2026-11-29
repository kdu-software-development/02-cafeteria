"""QR access controls and menu writes against an isolated database."""
import json,sqlite3,tempfile,re,subprocess,xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime
from contextlib import closing
import app as server
import config
from init_db import create_database

def run():
 config.DEMO_MODE = False
 config.PUBLIC_URL = "http://192.0.2.42:5002"
 results=[]
 def check(name,ok):
  assert ok,name
  results.append({'항목':name,'결과':'통과'})
 with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as td:
  config.DATABASE=str(Path(td)/'test.db');server.app.config.update(DATABASE=config.DATABASE,TESTING=True)
  create_database();server.now_kst=lambda:datetime(2026,10,6,12,30,tzinfo=server.KST)
  def sql(query,args=()):
   with closing(sqlite3.connect(config.DATABASE)) as db,db:return db.execute(query,args).fetchall()
  def login(name,pw):
   c=server.app.test_client();c.get('/login')
   with c.session_transaction() as s:token=s['csrf_token']
   c.post('/login',data=dict(username=name,password=pw,csrf_token=token));return c
  def post(c,url,**values):
   with c.session_transaction() as s:token=s['csrf_token']
   return c.post(url,data=dict(csrf_token=token,**values),follow_redirects=True)
  student=login('0000001','Studnet123!');other=login('0000002','Student123!');admin=login('admin','Admin123!')
  data=dict(menu_date='2026-10-26',meal_type='중식',description='백미밥\n된장국\n제육볶음',total_quantity='30',is_served='1')
  check('학생 식단 등록 권한 거부',post(student,'/admin/menus/save',**data).status_code==403)
  check('CSRF 없는 식단 저장 거부',admin.post('/admin/menus/save',data=data).status_code==400)
  post(admin,'/admin/menus/save',**data)
  rows=sql("SELECT id,description,end_time,cancel_deadline FROM menus WHERE menu_date='2026-10-26' AND meal_type='중식'")
  check('관리자 식단 등록 및 마감 자동 설정',len(rows)==1 and rows[0][1:]==('백미밥\n된장국\n제육볶음','13:00','13:00'))
  mid=rows[0][0];data.update(description='비빔밥\n미역국',total_quantity='40');post(admin,'/admin/menus/save',**data)
  check('식단 수정 시 ID와 단일 식단 유지',sql("SELECT id,total_quantity FROM menus WHERE menu_date='2026-10-26'")==[(mid,40)])
  html=student.get('/student?date=2026-10-26').get_data(as_text=True)
  check('학생 화면 관리자 식단 표시','비빔밥' in html and '관리자 등록 식단' in html)
  before=sql('SELECT * FROM menus')
  for field,value in [('menu_date','bad'),('meal_type','석식'),('total_quantity','-1'),('description','')]:
   bad=dict(data);bad[field]=value;post(admin,'/admin/menus/save',**bad)
   check('잘못된 식단 입력 거부 '+field,before==sql('SELECT * FROM menus'))
  mid=sql("SELECT id FROM menus WHERE menu_date='2026-10-06' AND meal_type='중식'")[0][0]
  post(student,f'/reserve/{mid}');rid=sql('SELECT id FROM reservations')[0][0];code=sql('SELECT code FROM tickets')[0][0]
  qr=student.get(f'/ticket/{rid}/qr.svg')
  check('본인 QR 이미지 응답 및 캐시 금지',qr.status_code==200 and qr.mimetype=='image/svg+xml' and 'no-store' in qr.headers['Cache-Control'])
  check('다른 학생 QR 조회 거부',other.get(f'/ticket/{rid}/qr.svg').status_code==404)
  check('비로그인 QR 조회 거부',server.app.test_client().get(f'/ticket/{rid}/qr.svg').status_code==302)
  # Rasterize the actual SVG square paths, then independently decode with jsQR.
  svg=ET.fromstring(qr.data);size=round(float(svg.attrib['viewBox'].split()[2])*10)
  pixels=bytearray([255])*(size*size*4)
  path=svg.find('{http://www.w3.org/2000/svg}path').attrib['d']
  for x,y,right,bottom,left in re.findall(r'M([\d.]+),([\d.]+)H([\d.]+)V([\d.]+)H([\d.]+)z',path):
   for py in range(round(float(y)*10),round(float(bottom)*10)):
    for px in range(round(float(x)*10),round(float(right)*10)):
     offset=(py*size+px)*4;pixels[offset:offset+3]=b'\0\0\0'
  payload=Path(td)/'qr-pixels.json';payload.write_text(json.dumps(dict(pixels=list(pixels),size=size)),encoding='utf-8')
  node=Path('C:/Users/dahun/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe')
  if node.exists():
   script="const fs=require('fs'),qr=require(process.argv[1]),p=JSON.parse(fs.readFileSync(process.argv[2]));const r=qr(new Uint8ClampedArray(p.pixels),p.size,p.size);process.stdout.write(r?r.data:'');"
   decoded=subprocess.check_output([str(node),'-e',script,str(Path(__file__).parent/'static/jsQR.js'),str(payload)],text=True)
   check('생성 QR 독립 판독 결과에 휴대폰 주소와 식권 코드 포함',decoded=='http://192.0.2.42:5002/admin/scan?code='+code)
  active=dict(menu_date='2026-10-06',meal_type='중식',description='새 식단',total_quantity='0',is_served='1')
  before=sql('SELECT * FROM menus');post(admin,'/admin/menus/save',**active)
  check('예약보다 적은 공급량 저장 거부',before==sql('SELECT * FROM menus'))
  active.update(total_quantity='100',is_served='0');post(admin,'/admin/menus/save',**active)
  check('예약 있는 식단 운영 중단 거부',before==sql('SELECT * FROM menus'))
  post(admin,f'/admin/reservations/{rid}/prepare');post(admin,'/admin/receive',ticket_code=code)
  check('QR 내용으로 정상 수령 처리',sql('SELECT status FROM reservations')[0][0]=='수령 완료')
  check('수령한 식권 QR 반환 차단',student.get(f'/ticket/{rid}/qr.svg').status_code==410)
  before=sql('SELECT * FROM reservations');post(admin,'/admin/receive',ticket_code=code)
  check('사용한 QR 재수령 차단',before==sql('SELECT * FROM reservations'))
 Path(__file__).with_name('QR_식단관리_검증결과.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
 print('QR/admin checks passed:',len(results))

if __name__=='__main__':run()
