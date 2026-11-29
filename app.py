"""학식 사전예약 웹서비스. 시간·소유자·상태 검증은 서버에서 수행한다."""
import os
import secrets
import sqlite3
from datetime import timedelta
from functools import wraps
from pathlib import Path
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash
from database import connect, init_database, seed_demo, now_kst, stamp

STATUS = {'reserved':'예약 완료','prepared':'준비 완료','received':'수령 완료','cancelled':'취소'}

class RuleError(Exception):
    pass

def create_app(config=None):
    app = Flask(__name__)
    app.config.update(DATABASE=str(Path(__file__).with_name('cafeteria.db')),
                      SECRET_KEY=os.environ.get('CAFETERIA_SECRET_KEY'),
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                      MAX_CONTENT_LENGTH=65536, CONGESTION_WINDOW_MINUTES=10,
                      CONGESTION_LOW=3, CONGESTION_HIGH=7, NOW=now_kst)
    if config:
        app.config.update(config)
    if not app.config['SECRET_KEY']:
        # 로컬 실행을 위한 지속 세션 키. 제출 압축에는 포함하지 않는다.
        keyfile = Path(app.config['DATABASE']).with_suffix('.secret')
        if not keyfile.exists():
            keyfile.parent.mkdir(parents=True, exist_ok=True)
            keyfile.write_text(secrets.token_hex(32), encoding='ascii')
        app.config['SECRET_KEY'] = keyfile.read_text(encoding='ascii')
    w,l,h = (app.config[k] for k in ['CONGESTION_WINDOW_MINUTES','CONGESTION_LOW','CONGESTION_HIGH'])
    if not isinstance(w,(int,float)) or w<=0 or not isinstance(l,int) or not isinstance(h,int) or not 0<=l<h:
        raise ValueError('혼잡도 기준은 W > 0, 0 ≤ L < H 정수로 설정하세요.')
    init_database(app.config['DATABASE'])

    def db():
        if 'db' not in g:
            g.db=connect(app.config['DATABASE'])
        return g.db

    @app.teardown_appcontext
    def close_db(error=None):
        connection=g.pop('db',None)
        if connection:
            connection.close()

    @app.before_request
    def authenticate():
        g.user=db().execute('SELECT * FROM users WHERE id=?',(session['user_id'],)).fetchone() if 'user_id' in session else None
        if 'csrf' not in session:
            session['csrf']=secrets.token_urlsafe(24)
        if request.method=='POST' and not secrets.compare_digest(session['csrf'], request.form.get('csrf','')):
            abort(400, description='요청이 만료되었습니다. 화면을 새로고침하고 다시 시도하세요.')

    def role_required(role):
        def decorate(fn):
            @wraps(fn)
            def wrapped(*args,**kwargs):
                if not g.user:
                    return redirect(url_for('login'))
                if g.user['role']!=role:
                    abort(403,description='이 기능에 접근할 권한이 없습니다.')
                return fn(*args,**kwargs)
            return wrapped
        return decorate

    def time_now():
        return app.config['NOW']()

    def notify(connection,rid,event,message,at):
        # 수신자는 요청값이 아니라 예약 소유자로 결정한다.
        uid=connection.execute('SELECT user_id FROM reservations WHERE id=?',(rid,)).fetchone()['user_id']
        connection.execute('INSERT INTO notifications(user_id,reservation_id,event_type,message,created_at) VALUES(?,?,?,?,?)',
                           (uid,rid,event,message,at))

    def atomic(action):
        connection=db()
        try:
            # 마지막 수량 조회부터 저장까지 다른 쓰기 요청과 직렬화한다.
            connection.execute('BEGIN IMMEDIATE')
            result=action(connection)
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise

    def do_action(action,success,destination):
        try:
            result=atomic(action)
            flash(success,'success')
            return redirect(result or destination)
        except RuleError as exc:
            flash(str(exc),'error')
        except sqlite3.Error:
            app.logger.exception('DB 처리 실패: 전체 변경 취소')
            flash('저장 중 오류가 발생하여 전체 처리를 취소했습니다. 다시 확인해 주세요.','error')
        return redirect(destination)

    def congestion():
        at=time_now();begin=at-timedelta(minutes=app.config['CONGESTION_WINDOW_MINUTES'])
        count=db().execute("SELECT COUNT(*) FROM reservations WHERE status='received' AND received_at>=? AND received_at<=?",(stamp(begin),stamp(at))).fetchone()[0]
        label='여유' if count<=app.config['CONGESTION_LOW'] else '보통' if count<=app.config['CONGESTION_HIGH'] else '혼잡'
        return {'count':count,'label':label,'window':app.config['CONGESTION_WINDOW_MINUTES']}

    @app.context_processor
    def common():
        return dict(status_labels=STATUS, csrf=session.get('csrf',''), current_user=g.get('user'))

    @app.route('/')
    def index():
        if not g.user:
            return redirect(url_for('login'))
        return redirect(url_for('admin' if g.user['role']=='admin' else 'menus'))

    @app.route('/login',methods=['GET','POST'])
    def login():
        """FR-01: 등록 계정의 비밀번호 해시를 확인하고 세션을 발급한다."""
        if request.method=='POST':
            user=db().execute('SELECT * FROM users WHERE login_id=?',(request.form.get('login_id','').strip(),)).fetchone()
            if user and check_password_hash(user['password_hash'], request.form.get('password','')):
                session.clear();session.update(user_id=user['id'],csrf=secrets.token_urlsafe(24))
                return redirect(url_for('index'))
            flash('학번·계정 또는 비밀번호가 올바르지 않습니다.','error')
        return render_template('login.html',title='로그인')

    @app.post('/logout')
    def logout():
        session.clear()
        return redirect(url_for('login'))

    @app.get('/menus')
    @role_required('student')
    def menus():
        """FR-02·FR-10: 오늘 메뉴의 잔여 수량과 수령 기록 기준 예상값 표시."""
        at=stamp(time_now());today=time_now().date().isoformat()
        rows=db().execute("SELECT m.*,m.reservation_capacity-(SELECT COUNT(*) FROM reservations r WHERE r.menu_id=m.id AND r.status!='cancelled') remaining FROM menus m WHERE meal_date=? ORDER BY m.id",(today,)).fetchall()
        return render_template('menus.html',title='오늘의 메뉴',menus=rows,at=at,today=today,congestion=congestion())

    @app.post('/reserve/<int:menu_id>')
    @role_required('student')
    def reserve(menu_id):
        """FR-03·FR-05·FR-09: 시간→중복→수량 검증 후 예약·식권·알림 저장."""
        def action(connection):
            menu=connection.execute('SELECT * FROM menus WHERE id=?',(menu_id,)).fetchone()
            if not menu:raise RuleError('존재하지 않는 메뉴입니다.')
            at=stamp(time_now())
            if not menu['reservation_open_at']<=at<menu['reservation_close_at']:
                raise RuleError('예약 가능 시간이 아닙니다.')
            if connection.execute("SELECT 1 FROM reservations WHERE user_id=? AND menu_id=? AND status!='cancelled'",(g.user['id'],menu_id)).fetchone():
                raise RuleError('동일 메뉴에 중복 예약할 수 없습니다.')
            used=connection.execute("SELECT COUNT(*) FROM reservations WHERE menu_id=? AND status!='cancelled'",(menu_id,)).fetchone()[0]
            if used>=menu['reservation_capacity']:raise RuleError('예약 수량이 마감되었습니다.')
            rid=connection.execute("INSERT INTO reservations(user_id,menu_id,status,reserved_at) VALUES(?,?,'reserved',?)",(g.user['id'],menu_id,at)).lastrowid
            connection.execute('INSERT INTO tickets(reservation_id,ticket_code,issued_at) VALUES(?,?,?)',(rid,secrets.token_hex(8).upper(),at))
            notify(connection,rid,'reservation_completed',menu['name']+' 예약 완료',at)
            return url_for('ticket',rid=rid)
        return do_action(action,'예약이 완료되었습니다.',url_for('menus'))

    @app.get('/history')
    @role_required('student')
    def history():
        """FR-06: 로그인한 학생 자신의 현재·과거 예약을 조회한다."""
        rows=db().execute('SELECT r.*,m.name,m.meal_date,m.cancel_close_at FROM reservations r JOIN menus m ON m.id=r.menu_id WHERE r.user_id=? ORDER BY r.id DESC',(g.user['id'],)).fetchall()
        return render_template('history.html',title='예약 내역',reservations=rows,at=stamp(time_now()))

    @app.post('/cancel/<int:rid>')
    @role_required('student')
    def cancel(rid):
        """FR-04: 본인 예약의 상태와 마감 시각을 검증하고 취소한다."""
        def action(connection):
            row=connection.execute('SELECT r.*,m.cancel_close_at FROM reservations r JOIN menus m ON m.id=r.menu_id WHERE r.id=?',(rid,)).fetchone()
            if not row or row['user_id']!=g.user['id']:raise RuleError('본인 예약만 취소할 수 있습니다.')
            if row['status'] not in ['reserved','prepared']:raise RuleError('이미 취소되었거나 수령 완료되어 취소할 수 없습니다.')
            at=stamp(time_now())
            if at>=row['cancel_close_at']:raise RuleError('취소 가능 시간이 아닙니다.')
            connection.execute("UPDATE reservations SET status='cancelled',cancelled_at=? WHERE id=?",(at,rid))
        return do_action(action,'예약이 취소되었습니다.',url_for('history'))

    @app.get('/ticket/<int:rid>')
    @role_required('student')
    def ticket(rid):
        """FR-05: 본인의 예약 식권만 표시하고 취소·사용 상태도 함께 안내."""
        row=db().execute('SELECT r.*,m.name,m.meal_date,t.ticket_code,t.issued_at FROM reservations r JOIN menus m ON m.id=r.menu_id JOIN tickets t ON t.reservation_id=r.id WHERE r.id=? AND r.user_id=?',(rid,g.user['id'])).fetchone()
        if not row:abort(404,description='조회할 수 있는 본인 식권이 없습니다.')
        return render_template('ticket.html',title='예약 식권',ticket=row)

    @app.get('/notifications')
    @role_required('student')
    def notifications():
        """FR-09: 현재 로그인 학생에게만 예약·준비 이벤트 알림을 표시한다."""
        rows=db().execute('SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC',(g.user['id'],)).fetchall()
        return render_template('notifications.html',title='알림함',notifications=rows)

    @app.get('/admin')
    @role_required('admin')
    def admin():
        """FR-07: 날짜·메뉴별 유효 예약 인원·수량과 준비·수령 상태 조회."""
        date=request.args.get('date',time_now().date().isoformat())
        rows=db().execute('SELECT r.*,m.name,m.meal_date,u.login_id FROM reservations r JOIN menus m ON m.id=r.menu_id JOIN users u ON u.id=r.user_id WHERE m.meal_date=? ORDER BY m.id,r.id',(date,)).fetchall()
        totals=db().execute("SELECT m.id,m.name,m.reservation_capacity,COUNT(CASE WHEN r.status!='cancelled' THEN r.id END) active,COUNT(DISTINCT CASE WHEN r.status!='cancelled' THEN r.user_id END) students,COUNT(CASE WHEN r.status='prepared' THEN r.id END) prepared,COUNT(CASE WHEN r.status='received' THEN r.id END) received FROM menus m LEFT JOIN reservations r ON r.menu_id=m.id WHERE m.meal_date=? GROUP BY m.id ORDER BY m.id",(date,)).fetchall()
        return render_template('admin.html',title='관리자 예약 현황',date=date,reservations=rows,totals=totals)

    @app.post('/prepare/<int:rid>')
    @role_required('admin')
    def prepare(rid):
        """FR-08·FR-09: 예약 완료만 준비 완료로 변경하고 학생 알림 저장."""
        def action(connection):
            row=connection.execute('SELECT r.*,m.name FROM reservations r JOIN menus m ON m.id=r.menu_id WHERE r.id=?',(rid,)).fetchone()
            if not row or row['status']!='reserved':raise RuleError('예약 완료 상태만 준비 완료 처리할 수 있습니다. 상태는 변경하지 않았습니다.')
            at=stamp(time_now())
            connection.execute("UPDATE reservations SET status='prepared',prepared_at=? WHERE id=?",(at,rid))
            notify(connection,rid,'meal_prepared',row['name']+' 준비 완료 · 식권을 제시해 주세요.',at)
        return do_action(action,'준비 완료 처리와 알림 생성을 완료했습니다.',url_for('admin'))

    def find_ticket(code):
        return db().execute('SELECT r.*,m.name,m.meal_date,u.login_id,t.ticket_code FROM tickets t JOIN reservations r ON r.id=t.reservation_id JOIN menus m ON m.id=r.menu_id JOIN users u ON u.id=r.user_id WHERE t.ticket_code=?',(code,)).fetchone()

    @app.route('/admin/ticket',methods=['GET','POST'])
    @role_required('admin')
    def check_ticket():
        """FR-08: 제시 식권 조회 결과와 사용 가능 상태를 관리자에게 표시."""
        row=None
        if request.method=='POST':
            row=find_ticket(request.form.get('ticket_code','').strip().upper())
            if not row:flash('존재하지 않는 식권입니다. 수령 처리를 거부합니다.','error')
            elif row['status']=='cancelled':flash('취소된 예약의 식권입니다. 수령 처리를 거부합니다.','error')
            elif row['status']=='received':flash('이미 사용된 식권입니다. 중복 수령을 거부합니다.','error')
        return render_template('check_ticket.html',title='식권 확인 및 수령 처리',ticket=row)

    @app.post('/receive')
    @role_required('admin')
    def receive():
        """FR-08: 취소·중복 수령을 차단하고 수령 시각을 한 번 기록한다."""
        code=request.form.get('ticket_code','').strip().upper()
        def action(connection):
            row=find_ticket(code)
            if not row:raise RuleError('존재하지 않는 식권입니다. 수령 처리를 거부합니다.')
            if row['status']=='cancelled':raise RuleError('유효하지 않은 예약 식권입니다. 수령 처리를 거부합니다.')
            if row['status']=='received':raise RuleError('이미 사용된 식권입니다. 중복 수령을 거부합니다.')
            if row['status'] not in ['reserved','prepared']:raise RuleError('유효하지 않은 예약입니다.')
            connection.execute("UPDATE reservations SET status='received',received_at=? WHERE id=?",(stamp(time_now()),row['id']))
        return do_action(action,'수령 완료 처리했습니다. 학생에게 식사를 전달해 주세요.',url_for('check_ticket'))

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def error(exc):
        return render_template('error.html',title='요청 안내',message=exc.description),exc.code

    app.congestion=congestion
    return app

if __name__=='__main__':
    app=create_app()
    seed_demo(app.config['DATABASE'])
    app.run(host=os.environ.get('CAFETERIA_HOST','127.0.0.1'),port=int(os.environ.get('CAFETERIA_PORT','5000')),debug=False)
