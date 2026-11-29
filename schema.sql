-- schema.sql

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('student', 'admin')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_date TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    meal_type TEXT NOT NULL CHECK (meal_type IN ('조식', '중식')),
    is_served INTEGER NOT NULL DEFAULT 1 CHECK (is_served IN (0, 1)),
    source_url TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    cancel_deadline TEXT NOT NULL,
    total_quantity INTEGER NOT NULL CHECK (total_quantity >= 0),

    UNIQUE(menu_date, meal_type),

    CHECK (start_time < end_time)
);

CREATE TABLE IF NOT EXISTS reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    menu_id INTEGER NOT NULL,

    status TEXT NOT NULL DEFAULT '예약 완료'
        CHECK (status IN ('예약 완료', '준비 완료', '수령 완료', '취소')),

    quantity INTEGER NOT NULL DEFAULT 1
        CHECK (quantity = 1),

    created_at TEXT NOT NULL,
    cancelled_at TEXT,
    prepared_at TEXT,
    received_at TEXT,

    FOREIGN KEY (student_id) REFERENCES users(id),
    FOREIGN KEY (menu_id) REFERENCES menus(id)
);

-- 취소되지 않은 동일 학생/동일 메뉴의 예약은 하나만 존재하게 합니다.
-- 예약 완료/준비 완료/수령 완료를 모두 중복 예약으로 취급합니다.
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_student_menu
ON reservations(student_id, menu_id)
WHERE status <> '취소';

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reservation_id INTEGER NOT NULL UNIQUE,
    code TEXT NOT NULL UNIQUE,
    issued_at TEXT NOT NULL,

    FOREIGN KEY (reservation_id) REFERENCES reservations(id)
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    reservation_id INTEGER NOT NULL,
    event_type TEXT NOT NULL
        CHECK (event_type IN ('예약완료', '준비완료')),
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,

    FOREIGN KEY (student_id) REFERENCES users(id),
    FOREIGN KEY (reservation_id) REFERENCES reservations(id),

    -- 동일 예약의 동일 이벤트 알림 중복 생성 방지
    UNIQUE(reservation_id, event_type)
);

CREATE INDEX IF NOT EXISTS idx_menus_date
ON menus(menu_date);

CREATE INDEX IF NOT EXISTS idx_reservations_student
ON reservations(student_id);

CREATE INDEX IF NOT EXISTS idx_reservations_menu
ON reservations(menu_id);

CREATE INDEX IF NOT EXISTS idx_reservations_received_at
ON reservations(received_at);

CREATE INDEX IF NOT EXISTS idx_notifications_student
ON notifications(student_id);

-- Match the latest-notification ordering without sorting all student history.
CREATE INDEX IF NOT EXISTS idx_notifications_student_recent
ON notifications(student_id, created_at DESC, id DESC);
