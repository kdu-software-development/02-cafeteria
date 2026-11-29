# init_db.py

import os
import sqlite3
from datetime import date, datetime
from time_utils import KST

from werkzeug.security import generate_password_hash

import config


def get_now_text():
    """현재 한국 시간을 DB 저장용 문자열로 반환합니다."""
    return datetime.now(KST).replace(tzinfo=None).isoformat(timespec="seconds")

def create_database():
    """DB 파일과 테이블을 만들고 개발용 데이터를 삽입합니다."""

    os.makedirs(
        os.path.dirname(config.DATABASE),
        exist_ok=True,
    )

    db = sqlite3.connect(config.DATABASE)

    try:
        db.execute("PRAGMA foreign_keys = ON")

        with open(
            os.path.join(os.path.dirname(__file__), "schema.sql"),
            "r",
            encoding="utf-8",
        ) as file:
            schema = file.read()

        db.executescript(schema)

        now_text = get_now_text()

        # -------------------------------------------------
        # 개발용 테스트 계정
        # -------------------------------------------------

        # Preserve IDs and existing password hashes. Hash only when creating/migrating a user.
        for old, number, password in [('student1','0000001','Studnet123!'),('student2','0000002','Student123!')]:
            old_row = db.execute("SELECT id FROM users WHERE username=? AND role='student'", (old,)).fetchone()
            target = db.execute('SELECT id FROM users WHERE username=?', (number,)).fetchone()
            if old_row and not target:
                db.execute('UPDATE users SET username=?,password_hash=? WHERE id=?',
                           (number, generate_password_hash(password), old_row[0]))
        for username, password, role in [('0000001','Studnet123!','student'),
                                         ('0000002','Student123!','student'),
                                         ('admin','Admin123!','admin')]:
            if not db.execute('SELECT 1 FROM users WHERE username=?', (username,)).fetchone():
                db.execute('INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)',
                           (username,generate_password_hash(password),role,now_text))

        # 공식 식단은 실제 게시 날짜 그대로 넣습니다. 오늘 날짜로 옮기지 않습니다.
        from pathlib import Path
        import json
        from diet_sync import store_diet
        columns = {row[1] for row in db.execute('PRAGMA table_info(menus)')}
        if 'meal_type' not in columns:
            raise RuntimeError('이전 DB 형식입니다. 새 작업본은 별도 DB 경로로 실행하세요.')
        snapshot = json.loads((Path(__file__).parent/'data'/'official_diet.json').read_text(encoding='utf-8'))
        existing = set(db.execute('SELECT menu_date,meal_type FROM menus'))
        missing = [r for r in snapshot['rows'] if (r['menu_date'],r['meal_type']) not in existing]
        store_diet(db, missing, snapshot['fetched_at'])
        for meal, (start, end) in config.RESERVATION_WINDOWS.items():
            db.execute('UPDATE menus SET start_time=?, end_time=?, cancel_deadline=? WHERE meal_type=? AND (start_time<>? OR end_time<>? OR cancel_deadline<>?)', (start, end, end, meal, start, end, end))

        db.commit()

        # SQLite 동시 읽기/쓰기 환경을 고려하여 WAL 모드를 사용합니다.
        db.execute("PRAGMA journal_mode = WAL")

        print("DB 초기화가 완료되었습니다.")
        print(f"DB 위치: {config.DATABASE}")
        print()
        print("개발용 테스트 계정")
        print("학생1 : 0000001 / Studnet123!")
        print("학생2 : 0000002 / Student123!")
        print("관리자 : admin    / Admin123!")

    finally:
        db.close()

if __name__ == "__main__":
    create_database()
