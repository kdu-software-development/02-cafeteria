"""FR-01~FR-10의 SQLite 구조, 연결 및 개발용 자료 초기화."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from werkzeug.security import generate_password_hash

KST = timezone(timedelta(hours=9))

def now_kst():
    return datetime.now(KST).replace(tzinfo=None, microsecond=0)

def stamp(value):
    return value.replace(microsecond=0).isoformat(sep=' ')

def connect(path):
    db = sqlite3.connect(str(path), timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    db.execute('PRAGMA busy_timeout = 15000')
    return db

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, login_id TEXT NOT NULL UNIQUE,
 password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('student','admin'))
);
CREATE TABLE IF NOT EXISTS menus (
 id INTEGER PRIMARY KEY, meal_date TEXT NOT NULL, name TEXT NOT NULL,
 reservation_capacity INTEGER NOT NULL CHECK(reservation_capacity >= 0),
 reservation_open_at TEXT NOT NULL, reservation_close_at TEXT NOT NULL,
 cancel_close_at TEXT NOT NULL,
 CHECK(reservation_open_at < reservation_close_at)
);
CREATE TABLE IF NOT EXISTS reservations (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 menu_id INTEGER NOT NULL REFERENCES menus(id),
 status TEXT NOT NULL CHECK(status IN ('reserved','prepared','received','cancelled')),
 reserved_at TEXT NOT NULL, prepared_at TEXT, received_at TEXT, cancelled_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS unique_active_reservation
 ON reservations(user_id,menu_id) WHERE status != 'cancelled';
CREATE INDEX IF NOT EXISTS received_time_index ON reservations(received_at);
CREATE TABLE IF NOT EXISTS tickets (
 id INTEGER PRIMARY KEY, reservation_id INTEGER NOT NULL UNIQUE REFERENCES reservations(id),
 ticket_code TEXT NOT NULL UNIQUE, issued_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 reservation_id INTEGER NOT NULL REFERENCES reservations(id),
 event_type TEXT NOT NULL CHECK(event_type IN ('reservation_completed','meal_prepared')),
 message TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(reservation_id,event_type)
);
'''

def init_database(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        db.executescript(SCHEMA)

def seed_demo(path, at=None):
    """실제 운영 기준이 아닌 개발용 계정과 당일 메뉴. 기존 데이터는 지우지 않는다."""
    at = at or now_kst()
    start = at.replace(hour=0, minute=0, second=0)
    end = start + timedelta(days=1)
    with closing(connect(path)) as db, db:
        for login, role in [('0000001','student'),('0000002','student'),('admin','admin')]:
            db.execute('INSERT OR IGNORE INTO users(login_id,password_hash,role) VALUES(?,?,?)',
                       (login, generate_password_hash('demo1234!'), role))
        if not db.execute('SELECT 1 FROM menus WHERE meal_date=?',(at.date().isoformat(),)).fetchone():
            for name in ['제육볶음 정식','두부덮밥']:
                db.execute('INSERT INTO menus(meal_date,name,reservation_capacity,reservation_open_at,reservation_close_at,cancel_close_at) VALUES(?,?,?,?,?,?)',
                           (at.date().isoformat(), name, 20, stamp(start), stamp(end), stamp(end)))

if __name__ == '__main__':
    path = Path(__file__).with_name('cafeteria.db')
    init_database(path)
    seed_demo(path)
    print('개발용 DB 준비 완료:', path)


