"""Phone-camera link -> login -> prefilled pickup; isolated database only."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch
from urllib.parse import urlsplit

import app as server
import config
from init_db import create_database
from qr_links import ticket_scan_url


def run():
    results = []
    def check(name, ok):
        assert ok, name
        results.append({'항목': name, '결과': '통과'})
    code = 'qr_link_test_123456789012'
    with patch('qr_links.get_interface_ip', return_value='192.0.2.42'):
        check('PC localhost QR이 휴대폰 LAN 주소를 사용', ticket_scan_url(code, 'http://127.0.0.1:5002/') == 'http://192.0.2.42:5002/admin/scan?code='+code)
        check('사용자 지정 포트 유지', ':5014/admin/scan?' in ticket_scan_url(code, 'http://localhost:5014/'))
    check('LAN 접속 주소 유지', ticket_scan_url(code, 'http://192.168.1.15:5002/').startswith('http://192.168.1.15:5002/'))
    check('설정한 공개 주소 우선', ticket_scan_url(code, 'http://localhost:5002/', 'https://dining.example.test') == 'https://dining.example.test/admin/scan?code='+code)
    for origin in ['javascript:alert(1)', 'https://user:password@example.test', 'https://example.test/?next=evil']:
        try:
            ticket_scan_url(code, origin)
            raise AssertionError(origin)
        except ValueError:
            check('잘못된 QR 기본 주소 거부 '+origin.split(':')[0], True)
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        config.DATABASE = str(Path(folder)/'test.db')
        config.DEMO_MODE = True
        server.app.config.update(DATABASE=config.DATABASE, TESTING=True)
        create_database()
        def post(client, path, **data):
            with client.session_transaction() as s: token=s['csrf_token']
            return client.post(path, data={'csrf_token':token, **data})
        def login(client, name='admin', password='Admin123!'):
            client.get('/login')
            return post(client, '/login', username=name, password=password)
        client=server.app.test_client()
        response=client.get('/admin/scan?code='+code)
        check('비로그인 QR 링크는 로그인으로 이동',response.status_code==302 and response.location=='/login')
        check('QR 링크 응답 캐시 및 외부 참조 차단','no-store' in response.headers['Cache-Control'] and response.headers['Referrer-Policy']=='no-referrer')
        response=login(client, password='wrong')
        check('비밀번호 실패해도 코드 유지',response.status_code==200)
        with client.session_transaction() as s:
            check('로그인 전 코드만 저장, 관리자 권한 없음',s.get('pending_ticket_code')==code and 'user_id' not in s)
        response=login(client)
        check('관리자 로그인 후 수령 영역으로 복귀',response.location=='/admin#receive')
        html=client.get(response.location).get_data(as_text=True)
        check('스캔한 코드가 HTML 입력란에 자동 입력',f'value="{code}"' in html)
        check('다음 일반 방문에서는 이전 코드 제거',f'value="{code}"' not in client.get('/admin').get_data(as_text=True))
        response=client.get('/admin/scan?code='+code)
        check('이미 로그인한 관리자는 바로 수령 영역 이동',response.location=='/admin#receive')
        check('로그인된 관리자 코드 자동 입력',f'value="{code}"' in client.get(response.location).get_data(as_text=True))
        check('잘못된 링크 코드 거부',client.get('/admin/scan?code=<script>').status_code==400)
        student=server.app.test_client()
        student.get('/admin/scan?code='+code)
        response=login(student,'0000001','Studnet123!')
        check('학생 로그인으로 관리자 접근 불가',response.location=='/student' and student.get('/admin/scan?code='+code).status_code==403)
        with closing(sqlite3.connect(config.DATABASE)) as db:
            mid=db.execute("SELECT id FROM menus WHERE menu_date='2026-10-06' AND meal_type='중식'").fetchone()[0]
        post(student,f'/reserve/{mid}')
        with closing(sqlite3.connect(config.DATABASE)) as db:
            rid,realcode=db.execute('SELECT r.id,t.code FROM reservations r JOIN tickets t ON t.reservation_id=r.id').fetchone()
        post(client,f'/admin/reservations/{rid}/prepare')
        for _ in range(2): client.get('/admin/scan?code='+realcode,follow_redirects=True)
        with closing(sqlite3.connect(config.DATABASE)) as db:
            check('링크 열기·반복 방문은 수령 상태를 바꾸지 않음',db.execute('SELECT status FROM reservations').fetchone()[0]=='준비 완료')
        check('CSRF 없이 수령 요청 거부',client.post('/admin/receive',data={'ticket_code':realcode}).status_code==400)
        post(client,'/admin/receive',ticket_code=realcode)
        with closing(sqlite3.connect(config.DATABASE)) as db:
            first=db.execute('SELECT status,received_at FROM reservations').fetchone()
            check('최종 POST 확인 후 수령 완료',first[0]=='수령 완료')
        client.get('/admin/scan?code='+realcode,follow_redirects=True)
        post(client,'/admin/receive',ticket_code=realcode)
        with closing(sqlite3.connect(config.DATABASE)) as db:
            check('사용한 링크로 재수령해도 상태·시각 유지',db.execute('SELECT status,received_at FROM reservations').fetchone()==first)
    Path(__file__).with_name('QR_링크_검증결과.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('QR link checks passed:',len(results))


if __name__=='__main__':
    run()
