"""Regression checks for caching, safe diet sync, pagination and QR pickup context."""
from contextlib import closing
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch
from zoneinfo import ZoneInfoNotFoundError

from flask import Flask
import app as server
import config
from asset_utils import asset_url
from diet_sync import store_diet
from init_db import create_database
from time_utils import school_timezone


def run():
    results=[]
    def check(name, ok):
        assert ok, name
        results.append({'항목':name,'결과':'통과'})
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
        config.DATABASE=str(Path(temp)/'test.db')
        config.DEMO_MODE=True
        server.app.config.update(DATABASE=config.DATABASE, TESTING=True)
        create_database()
        with patch('init_db.generate_password_hash', side_effect=AssertionError('Existing passwords must not be rehashed')):
            create_database()
        check('서버 재시작 시 기존 계정 비밀번호 해시 재생성 없음', True)
        def sql(query,args=()):
            with closing(sqlite3.connect(config.DATABASE)) as db,db:
                return db.execute(query,args).fetchall()
        def post(c,url,**data):
            with c.session_transaction() as s:token=s['csrf_token']
            return c.post(url,data={'csrf_token':token,**data},follow_redirects=True)
        def login(username,password):
            c=server.app.test_client();c.get('/login');post(c,'/login',username=username,password=password);return c
        def sync(rows):
            with closing(sqlite3.connect(config.DATABASE)) as db,db:
                db.execute('BEGIN IMMEDIATE');return store_diet(db,rows)
        def diet(stamp, text='공식 식단', served=True):
            return {'menu_date':stamp,'meal_type':'중식','description':text,'is_served':served}
        student=login('0000001','Studnet123!');admin=login('admin','Admin123!')
        # No anonymous sessions or cookies are created by images/scripts.
        c=server.app.test_client()
        response=c.get('/static/app.js')
        check('정적 파일 요청에 세션 쿠키 생성 없음','Set-Cookie' not in response.headers)
        with server.app.test_request_context(): static_url=asset_url('app.js')
        response=c.get(static_url)
        check('버전된 정적 파일은 장기 캐시','immutable' in response.headers['Cache-Control'])
        check('정적 파일 ETag 재검증 304',c.get(static_url,headers={'If-None-Match':response.headers['ETag']}).status_code==304)
        check('학생 개인 화면 캐시 금지','no-store' in student.get('/student').headers['Cache-Control'])
        response=c.get('/login')
        check('공통 응답 MIME·참조 보호',response.headers.get('X-Content-Type-Options')=='nosniff' and response.headers.get('Referrer-Policy')=='no-referrer')
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as assets:
            f=Path(assets)/'test.css';f.write_text('one',encoding='utf-8')
            with Flask('asset_test',static_folder=assets).test_request_context():
                first=asset_url('test.css');f.write_text('changed',encoding='utf-8');second=asset_url('test.css')
                check('내용 변경 시 정적 파일 URL 자동 변경',first!=second)
        # Explicitly edited meals remain the administrator's source of truth.
        post(admin,'/admin/menus/save',menu_date='2026-11-01',meal_type='중식',description='직접 등록 메뉴',total_quantity='37',is_served='1')
        before=sql("SELECT * FROM menus WHERE menu_date='2026-11-01'")
        result=sync([diet('2026-11-01')])
        check('공식 갱신이 관리자 식단과 수량을 덮어쓰지 않음',before==sql("SELECT * FROM menus WHERE menu_date='2026-11-01'") and result['kept_manual']==1)
        mid=sql("SELECT id FROM menus WHERE menu_date='2026-10-07' AND meal_type='중식'")[0][0]
        post(student,f'/reserve/{mid}')
        rid,code=sql('SELECT r.id,t.code FROM reservations r JOIN tickets t ON r.id=t.reservation_id')[0]
        before=sql('SELECT * FROM menus WHERE id=?',(mid,))
        result=sync([diet('2026-10-07','휴무',False)])
        check('예약된 식단의 자동 변경·운영 중단 방지',result['kept_reserved']==1 and before==sql('SELECT * FROM menus WHERE id=?',(mid,)))
        sync([diet('2026-11-02','휴무',False)])
        sync([diet('2026-11-02','재운영 식단',True)])
        check('공식 휴무 후 재운영 시 기본 공급량 복원',sql("SELECT total_quantity FROM menus WHERE menu_date='2026-11-02'")[0][0]==config.DEMO_MEAL_QUANTITY)
        before=sql('SELECT * FROM menus')
        try:sync([diet('2026-11-03'),diet('2026-11-04','',True)])
        except ValueError:pass
        check('잘못된 가져오기 묶음 전체 보존',before==sql('SELECT * FROM menus'))
        # The scanned future meal is visible and can be prepared on this same screen.
        html=admin.get('/admin/scan?code='+code,follow_redirects=True).get_data(as_text=True)
        check('스캔 식권 날짜의 관리자 현황 표시','value="2026-10-07"' in html)
        check('식권 학번·메뉴·준비 상태 확인 카드','data-ticket-preview' in html and '0000001' in html and '아직 준비 대기' in html)
        html=post(admin,f'/admin/reservations/{rid}/prepare',return_ticket_code=code).get_data(as_text=True)
        check('QR 확인 카드에서 준비 처리 후 코드 유지',f'value="{code}"' in html and '수령 가능한 식권' in html)
        post(admin,'/admin/receive',ticket_code=code)
        check('확인한 식권 수령 완료',sql('SELECT status FROM reservations WHERE id=?',(rid,))[0][0]=='수령 완료')
        html=admin.get('/admin/scan?code='+code,follow_redirects=True).get_data(as_text=True)
        check('사용한 QR에 재수령 불가 안내','이미 수령한 식권' in html and 'id="receive-submit"' in html)
        response=post(student,f'/reserve/{mid}')
        check('예약 실패 뒤 선택 날짜 유지','value="2026-10-07"' in response.get_data(as_text=True))
        # Valid ISO date extremes must not raise arithmetic overflow.
        check('최소 날짜 조회 500 방지',student.get('/student?date=0001-01-01').status_code==200)
        check('최대 날짜 조회 500 방지',student.get('/student?date=9999-12-31').status_code==200)
        student_id=sql("SELECT id FROM users WHERE username='0000001'")[0][0]
        for i in range(25):
            sql("INSERT INTO reservations(student_id,menu_id,status,created_at) VALUES(?,?,'취소',?)",(student_id,mid,f'2026-10-06T12:00:{i:02}'))
        first=student.get('/reservations').get_data(as_text=True)
        second=student.get('/reservations?page=2').get_data(as_text=True)
        check('예약 내역 20건 단위 페이지 분할',first.count('class="reservation-card panel"')==20 and second.count('class="reservation-card panel"')==6)
        check('잘못된 페이지 값 400',student.get('/reservations?page=bad').status_code==400)
        check('사용한 QR 410 한글 오류 안내','이미 사용한 식권' in student.get(f'/ticket/{rid}/qr.svg').get_data(as_text=True))
        check('과도한 요청 크기 제한',admin.post('/admin/menus/save',data={'description':'x'*70000}).status_code==413)
        with patch('time_utils.ZoneInfo',side_effect=ZoneInfoNotFoundError('tzdata absent')):
            check('Windows tzdata 미설치에도 KST 실행',school_timezone().utcoffset(datetime(2026,10,6))==timedelta(hours=9))
        check('최근 알림 조회 인덱스 존재',bool(sql("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_notifications_student_recent'")))
    Path(__file__).with_name('안정성_최적화_검증결과.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Reliability checks passed:',len(results))


if __name__=='__main__':run()
