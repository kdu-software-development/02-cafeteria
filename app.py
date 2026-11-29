# app.py

import os
import secrets
import sqlite3
import hmac
from datetime import datetime, date, time, timedelta
from functools import wraps
from time_utils import KST

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from werkzeug.security import check_password_hash

import config
from qr_links import ticket_scan_url, valid_ticket_code

app = Flask(__name__)

# Flask 세션 서명 및 CSRF 토큰 등에 사용하는 설정
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["DATABASE"] = config.DATABASE

# 개발 환경에서도 세션 쿠키의 기본 보안 옵션을 적용합니다.
app.config["SESSION_COOKIE_NAME"] = "kdu_dining_session"
app.config["SESSION_COOKIE_PATH"] = "/"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = False
# 로컬 HTTP 테스트를 위해 Secure는 False입니다.
# HTTPS 환경에서는 True로 변경해야 합니다.

app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 3600
from asset_utils import asset_url
app.jinja_env.globals["asset_url"] = asset_url

# ---------------------------------------------------------
# 시간 관련 함수
# ---------------------------------------------------------

def now_kst():
    """현재 한국 시간의 timezone-aware datetime을 반환합니다."""
    return datetime.now(KST)

def now_kst_text():
    """현재 한국 시간을 DB 저장용 문자열로 반환합니다."""
    return now_kst().replace(tzinfo=None).isoformat(timespec="seconds")

def parse_menu_datetime(menu_date, menu_time):
    """메뉴 날짜와 HH:MM 문자열을 한국 시간 기준 datetime으로 변환합니다."""
    d = date.fromisoformat(menu_date)
    t = time.fromisoformat(menu_time)
    return datetime.combine(d, t)

def format_datetime(value):
    """DB에 저장된 날짜시간 문자열을 화면에 보기 좋게 표시합니다."""
    if not value:
        return "-"

    try:
        dt = datetime.fromisoformat(value)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return value

app.jinja_env.filters["datetime"] = format_datetime

# ---------------------------------------------------------
# DB 관련 함수
# ---------------------------------------------------------

def get_db():
    """현재 요청에서 사용할 SQLite 연결을 생성하거나 재사용합니다."""
    if "db" not in g:
        g.db = sqlite3.connect(
            app.config["DATABASE"],
            timeout=10,
        )
        g.db.row_factory = sqlite3.Row

        # 외래키를 반드시 활성화합니다.
        g.db.execute("PRAGMA foreign_keys = ON")

        # 동시에 여러 요청이 들어왔을 때 잠시 기다립니다.
        g.db.execute("PRAGMA busy_timeout = 10000")

    return g.db

@app.teardown_appcontext
def close_db(exception=None):
    """요청이 끝나면 SQLite 연결을 닫습니다."""
    db = g.pop("db", None)

    if db is not None:
        db.close()

def begin_write_transaction():
    """예약 등 중요한 변경 작업을 위해 즉시 쓰기 트랜잭션을 시작합니다."""
    get_db().execute("BEGIN IMMEDIATE")

# ---------------------------------------------------------
# 인증 / 권한 관련 함수
# ---------------------------------------------------------

def login_required(view):
    """로그인한 사용자만 접근할 수 있도록 검사하는 데코레이터입니다."""

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session:
            flash("로그인이 필요합니다.")
            return redirect(url_for("login"))

        return view(*args, **kwargs)

    return wrapped_view

def role_required(role):
    """특정 역할만 접근할 수 있도록 검사하는 데코레이터를 생성합니다."""

    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            if "user_id" not in session:
                flash("로그인이 필요합니다.")
                return redirect(url_for("login"))

            if session.get("role") != role:
                abort(403)

            return view(*args, **kwargs)

        return wrapped_view

    return decorator

def current_user():
    """현재 로그인한 사용자 정보를 반환합니다."""
    if "user_id" not in session:
        return None

    return get_db().execute(
        """
        SELECT id, username, role
        FROM users
        WHERE id = ?
        """,
        (session["user_id"],),
    ).fetchone()

# ---------------------------------------------------------
# CSRF 관련 함수
# ---------------------------------------------------------

def get_csrf_token():
    """세션에 CSRF 토큰이 없으면 새로 생성하여 반환합니다."""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)

    return session["csrf_token"]

@app.context_processor
def inject_csrf_token():
    """모든 Jinja 템플릿에서 CSRF 토큰을 사용할 수 있게 합니다."""
    return {"csrf_token": get_csrf_token(), "demo_mode": config.DEMO_MODE}

@app.before_request
def diagnose_mobile_auth():
    if not config.AUTH_DIAGNOSTICS or not request.path.startswith("/admin") or "user_id" in session:
        return
    cookie = request.cookies.get(app.config["SESSION_COOKIE_NAME"])
    reason = "cookie_missing"
    if cookie:
        try:
            serializer = app.session_interface.get_signing_serializer(app)
            payload = serializer.loads(cookie, max_age=int(app.permanent_session_lifetime.total_seconds()))
            reason = "cookie_valid_without_login" if "user_id" not in payload else "cookie_valid_session_missing"
        except Exception as error:
            reason = "cookie_invalid_" + type(error).__name__
    print("[AUTH-DIAG] ip=" + str(request.remote_addr) + " reason=" + reason + " browser=" + request.user_agent.string, flush=True)

@app.before_request
def protect_post_requests():
    """모든 POST 요청에 CSRF 토큰이 있는지 검증합니다."""
    # Static assets never create or refresh an anonymous session.
    if request.endpoint == "static":
        return
    # 먼저 토큰이 존재하도록 합니다.
    get_csrf_token()

    if request.method != "POST":
        return

    sent_token = request.form.get("csrf_token", "")
    saved_token = session.get("csrf_token", "")

    if not sent_token or not saved_token:
        abort(400, description="CSRF 토큰이 없습니다.")

    if not hmac.compare_digest(sent_token, saved_token):
        abort(400, description="잘못된 CSRF 토큰입니다.")

# ---------------------------------------------------------
# 알림 관련 함수
# ---------------------------------------------------------

def create_notification(db, student_id, reservation_id, event_type, message):
    """예약 이벤트에 대한 인앱 알림을 생성합니다.

    UNIQUE(reservation_id, event_type) 제약 때문에
    동일 예약의 동일 이벤트 알림은 한 번만 생성됩니다.
    """
    db.execute(
        """
        INSERT INTO notifications
            (student_id, reservation_id, event_type, message, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            student_id,
            reservation_id,
            event_type,
            message,
            now_kst_text(),
        ),
    )

# ---------------------------------------------------------
# 혼잡도 관련 함수
# ---------------------------------------------------------

def get_crowding():
    """최근 수령 완료 건수를 기준으로 예상 혼잡도를 계산합니다.

    실제 식당 내부 사람 수를 측정하는 기능이 아닙니다.
    """
    current = now_kst().replace(tzinfo=None)
    start = current - timedelta(minutes=config.CROWD_WINDOW_MINUTES)

    start_text = start.isoformat(timespec="seconds")
    end_text = current.isoformat(timespec="seconds")

    row = get_db().execute(
        """
        SELECT COUNT(*) AS count
        FROM reservations
        WHERE status = '수령 완료'
          AND received_at >= ?
          AND received_at <= ?
        """,
        (start_text, end_text),
    ).fetchone()

    count = row["count"]

    if count <= config.CROWD_LOW:
        level = "여유"
    elif count <= config.CROWD_HIGH:
        level = "보통"
    else:
        level = "혼잡"

    return {
        "count": count,
        "level": level,
        "window": config.CROWD_WINDOW_MINUTES,
        "low": config.CROWD_LOW,
        "high": config.CROWD_HIGH,
    }

# ---------------------------------------------------------
# 기본 페이지
# ---------------------------------------------------------

@app.get("/")
def index():
    """로그인 상태와 역할에 따라 적절한 첫 화면으로 이동합니다."""
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") == "admin":
        return redirect(url_for("admin_dashboard"))

    return redirect(url_for("student_dashboard"))

# ---------------------------------------------------------
# 로그인 / 로그아웃
# ---------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():
    """등록된 학생 또는 관리자의 로그인을 처리합니다."""

    if request.method == "GET":
        return render_template("login.html")

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    if not username or not password:
        flash("아이디와 비밀번호를 입력하세요.")
        return render_template("login.html")

    user = get_db().execute(
        """
        SELECT id, username, password_hash, role
        FROM users
        WHERE username = ?
        """,
        (username,),
    ).fetchone()

    if user is None or not check_password_hash(
        user["password_hash"],
        password,
    ):
        flash("아이디 또는 비밀번호가 올바르지 않습니다.")
        return render_template("login.html")

    # Preserve only a validated scanned code across login; it never grants permission.
    scanned_code = session.get("pending_ticket_code", "")
    # 로그인 성공 시 기존 세션 정보를 제거하여 세션 고정 공격을 줄입니다.
    session.clear()

    session.permanent = True
    session["user_id"] = user["id"]
    session["username"] = user["username"]
    session["role"] = user["role"]

    # 로그인 전 CSRF 토큰을 새 세션에 다시 설정합니다.
    # 이후 요청에서 다시 검증할 수 있도록 합니다.
    session["csrf_token"] = secrets.token_urlsafe(32)

    flash("로그인되었습니다.")

    if user["role"] == "admin":
        if valid_ticket_code(scanned_code):
            session["scanned_ticket_code"] = scanned_code
            return redirect(url_for("admin_dashboard", _anchor="receive"))
        return redirect(url_for("admin_dashboard"))

    return redirect(url_for("student_dashboard"))

@app.post("/logout")
@login_required
def logout():
    """로그아웃하고 세션을 삭제합니다."""
    session.clear()
    flash("로그아웃되었습니다.")
    return redirect(url_for("login"))

# ---------------------------------------------------------
# 학생 - 오늘의 메뉴
# ---------------------------------------------------------

@app.get("/student")
@role_required("student")
def student_dashboard():
    """학생에게 오늘의 메뉴, 예약 가능 상태, 잔여 수량, 알림을 보여줍니다."""
    today = request.args.get('date', now_kst().date().isoformat())
    try:
        selected_day = date.fromisoformat(today)
    except ValueError:
        abort(400)

    menus = get_db().execute(
        """
        SELECT
            m.*,
            COALESCE(
                SUM(
                    CASE
                        WHEN r.status <> '취소' THEN r.quantity
                        ELSE 0
                    END
                ),
                0
            ) AS reserved_quantity
        FROM menus m
        LEFT JOIN reservations r
            ON r.menu_id = m.id
        WHERE m.menu_date = ?
        GROUP BY m.id
        ORDER BY m.start_time
        """,
        (today,),
    ).fetchall()

    current = now_kst().replace(tzinfo=None)
    own_reservations = {
        row["menu_id"]: row for row in get_db().execute(
            "SELECT r.id, r.menu_id, r.status FROM reservations r JOIN menus m ON m.id=r.menu_id WHERE r.student_id=? AND r.status <> '취소' AND m.menu_date=?",
            (session["user_id"], today),
        ).fetchall()
    }
    menu_list = []

    for menu in menus:
        start = parse_menu_datetime(
            menu["menu_date"],
            config.RESERVATION_WINDOWS[menu["meal_type"]][0],
        )
        end = parse_menu_datetime(
            menu["menu_date"],
            config.RESERVATION_WINDOWS[menu["meal_type"]][1],
        )

        remaining = max(
            0,
            menu["total_quantity"] - menu["reserved_quantity"],
        )

        is_time_available = config.DEMO_MODE or start <= current < end
        is_available = bool(menu["is_served"]) and is_time_available and remaining > 0 and menu["id"] not in own_reservations

        menu_list.append(
            {
                "menu": menu,
                "remaining": remaining,
                "is_time_available": is_time_available,
                "is_available": is_available,
                "own_reservation_id": own_reservations[menu["id"]]["id"] if menu["id"] in own_reservations else None,
                "own_status": own_reservations[menu["id"]]["status"] if menu["id"] in own_reservations else None,
                "is_before_start": current < start,
            }
        )

    notifications = get_db().execute(
        """
        SELECT n.*, r.status AS reservation_status
        FROM notifications n
        JOIN reservations r
            ON r.id = n.reservation_id
        WHERE n.student_id = ?
        ORDER BY n.created_at DESC, n.id DESC
        LIMIT 20
        """,
        (session["user_id"],),
    ).fetchall()

    return render_template(
        "student.html",
        menus=menu_list,
        notifications=notifications,
        crowd=get_crowding(),
        now=current,
        selected_date=today,
        previous_date=(selected_day-timedelta(days=1)).isoformat() if selected_day > date.min else None,
        next_date=(selected_day+timedelta(days=1)).isoformat() if selected_day < date.max else None,
        source_url=config.DIET_SOURCE_URL,
        meal_windows=config.RESERVATION_WINDOWS,
    )

# ---------------------------------------------------------
# 학생 - 예약
# ---------------------------------------------------------

@app.post("/reserve/<int:menu_id>")
@role_required("student")
def reserve(menu_id):
    """메뉴 예약을 수행합니다.

    예약 시간 → 중복 예약 → 잔여 수량 순서로 검증합니다.
    예약, 식권, 예약 완료 알림을 하나의 DB 트랜잭션으로 처리합니다.
    """
    db = get_db()
    student_id = session["user_id"]
    return_date = now_kst().date().isoformat()

    try:
        # 동시 예약 요청에서 같은 수량을 동시에 사용하는 것을 막습니다.
        begin_write_transaction()

        menu = db.execute(
            """
            SELECT *
            FROM menus
            WHERE id = ?
            """,
            (menu_id,),
        ).fetchone()

        if menu is None:
            raise ValueError("존재하지 않는 메뉴입니다.")
        return_date = menu["menu_date"]
        if not menu["is_served"]:
            raise ValueError("운영하지 않는 식단은 예약할 수 없습니다.")

        current = now_kst().replace(tzinfo=None)

        start = parse_menu_datetime(
            menu["menu_date"],
            config.RESERVATION_WINDOWS[menu["meal_type"]][0],
        )
        end = parse_menu_datetime(
            menu["menu_date"],
            config.RESERVATION_WINDOWS[menu["meal_type"]][1],
        )

        # 1. 예약 가능 시간 검증
        if not config.DEMO_MODE and not (start <= current < end):
            raise ValueError(
                "현재는 해당 메뉴의 예약 가능 시간이 아닙니다."
            )

        # 2. 동일 학생·동일 메뉴의 취소되지 않은 예약 검증
        duplicate = db.execute(
            """
            SELECT id, status
            FROM reservations
            WHERE student_id = ?
              AND menu_id = ?
              AND status <> '취소'
            LIMIT 1
            """,
            (student_id, menu_id),
        ).fetchone()

        if duplicate:
            raise ValueError(
                "이미 해당 메뉴에 취소되지 않은 예약이 있습니다."
            )

        # 3. 잔여 수량 검증
        quantity_row = db.execute(
            """
            SELECT COALESCE(SUM(quantity), 0) AS reserved_quantity
            FROM reservations
            WHERE menu_id = ?
              AND status <> '취소'
            """,
            (menu_id,),
        ).fetchone()

        reserved_quantity = quantity_row["reserved_quantity"]
        remaining = menu["total_quantity"] - reserved_quantity

        if remaining <= 0:
            raise ValueError("예약 가능한 잔여 수량이 없습니다.")

        created_at = now_kst_text()

        # 예약 저장
        cursor = db.execute(
            """
            INSERT INTO reservations
                (
                    student_id,
                    menu_id,
                    status,
                    quantity,
                    created_at
                )
            VALUES (?, ?, '예약 완료', 1, ?)
            """,
            (
                student_id,
                menu_id,
                created_at,
            ),
        )

        reservation_id = cursor.lastrowid

        # 고유 식권 발급
        ticket_code = secrets.token_urlsafe(18)

        db.execute(
            """
            INSERT INTO tickets
                (reservation_id, code, issued_at)
            VALUES (?, ?, ?)
            """,
            (
                reservation_id,
                ticket_code,
                created_at,
            ),
        )

        # 예약 완료 알림 생성
        create_notification(
            db,
            student_id,
            reservation_id,
            "예약완료",
            f"{menu['name']} 예약이 완료되었습니다.",
        )

        # 예약 + 식권 + 알림을 한꺼번에 확정
        db.commit()

        flash("예약이 완료되었습니다.")
        return redirect(
            url_for(
                "ticket",
                reservation_id=reservation_id,
            )
        )

    except ValueError as exc:
        # 사용자에게 알려줄 검증 실패
        db.rollback()
        flash(str(exc))
        return redirect(url_for("student_dashboard", date=return_date))

    except sqlite3.IntegrityError:
        # UNIQUE 등의 DB 제약도 전체 작업을 롤백합니다.
        db.rollback()
        flash("예약 처리 중 중복 또는 데이터 오류가 발생했습니다.")
        return redirect(url_for("student_dashboard", date=return_date))

    except Exception:
        # 예상하지 못한 오류가 발생하면 전체 작업을 취소합니다.
        db.rollback()
        app.logger.exception("예약 처리 오류")
        flash("예약 처리 중 오류가 발생했습니다.")
        return redirect(url_for("student_dashboard", date=return_date))

# ---------------------------------------------------------
# 학생 - 예약 내역
# ---------------------------------------------------------

@app.get("/reservations")
@role_required("student")
def reservations():
    """로그인한 학생 본인의 예약 내역만 조회합니다."""
    try:
        page = max(1, int(request.args.get('page', '1')))
    except ValueError:
        abort(400)
    total = get_db().execute('SELECT COUNT(*) FROM reservations WHERE student_id=?', (session['user_id'],)).fetchone()[0]
    pages = max(1, (total + 19) // 20)
    page = min(page, pages)
    current = now_kst().replace(tzinfo=None)
    rows = get_db().execute(
        """
        SELECT
            r.*,
            m.menu_date,
            m.name AS menu_name,
            m.start_time,
            m.end_time,
            m.cancel_deadline,
            t.code AS ticket_code
        FROM reservations r
        JOIN menus m
            ON m.id = r.menu_id
        LEFT JOIN tickets t
            ON t.reservation_id = r.id
        WHERE r.student_id = ?
        ORDER BY m.menu_date DESC, r.created_at DESC, r.id DESC
        LIMIT 20 OFFSET ?
        """,
        (session["user_id"], (page - 1) * 20),
    ).fetchall()

    return render_template(
        "reservations.html",
        reservations=rows,
        page=page, pages=pages, total=total,
        can_cancel={row["id"]: row["status"] in ("예약 완료", "준비 완료")
                    and (config.DEMO_MODE or current < parse_menu_datetime(row["menu_date"], row["cancel_deadline"]))
                    for row in rows},
    )

# ---------------------------------------------------------
# 학생 - 예약 취소
# ---------------------------------------------------------

@app.post("/reservations/<int:reservation_id>/cancel")
@role_required("student")
def cancel_reservation(reservation_id):
    """본인 예약의 취소 가능 여부를 확인하고 취소합니다."""

    db = get_db()

    try:
        begin_write_transaction()

        reservation = db.execute(
            """
            SELECT
                r.*,
                m.name AS menu_name,
                m.menu_date,
                m.cancel_deadline
            FROM reservations r
            JOIN menus m
                ON m.id = r.menu_id
            WHERE r.id = ?
              AND r.student_id = ?
            """,
            (
                reservation_id,
                session["user_id"],
            ),
        ).fetchone()

        # 예약 소유자 확인
        if reservation is None:
            raise ValueError("본인의 예약만 취소할 수 있습니다.")

        # 현재 상태 확인
        if reservation["status"] not in ("예약 완료", "준비 완료"):
            raise ValueError(
                "현재 상태에서는 예약을 취소할 수 없습니다."
            )

        current = now_kst().replace(tzinfo=None)

        cancel_deadline = parse_menu_datetime(
            reservation["menu_date"],
            reservation["cancel_deadline"],
        )

        # '마감 시각 이전'만 허용합니다.
        # 정확히 마감 시각인 경우에도 취소할 수 없습니다.
        if not config.DEMO_MODE and current >= cancel_deadline:
            raise ValueError("예약 취소 마감 시간이 지났습니다.")

        db.execute(
            """
            UPDATE reservations
            SET status = '취소',
                cancelled_at = ?
            WHERE id = ?
              AND student_id = ?
              AND status IN ('예약 완료', '준비 완료')
            """,
            (
                now_kst_text(),
                reservation_id,
                session["user_id"],
            ),
        )

        db.commit()

        # 요구사항상 취소 시 별도 인앱 알림은 만들지 않습니다.
        flash("예약이 취소되었습니다.")

    except ValueError as exc:
        db.rollback()
        flash(str(exc))

    except Exception:
        db.rollback()
        app.logger.exception("예약 취소 오류")
        flash("예약 취소 중 오류가 발생했습니다.")

    return redirect(url_for("reservations"))

# ---------------------------------------------------------
# 학생 - 식권
# ---------------------------------------------------------

@app.get("/ticket/<int:reservation_id>")
@role_required("student")
def ticket(reservation_id):
    """로그인한 학생이 본인의 식권만 조회할 수 있도록 합니다."""
    row = get_db().execute(
        """
        SELECT
            r.*,
            m.menu_date,
            m.name AS menu_name,
            m.description AS menu_description,
            m.meal_type,
            m.cancel_deadline,
            u.username AS student_number,
            m.start_time,
            m.end_time,
            t.code AS ticket_code,
            t.issued_at
        FROM reservations r
        JOIN menus m
            ON m.id = r.menu_id
        JOIN users u ON u.id = r.student_id
        JOIN tickets t
            ON t.reservation_id = r.id
        WHERE r.id = ?
          AND r.student_id = ?
        """,
        (
            reservation_id,
            session["user_id"],
        ),
    ).fetchone()

    if row is None:
        abort(404)

    return render_template(
        "ticket.html",
        reservation=row,
    )

# ---------------------------------------------------------
# 관리자 - 예약 현황
# ---------------------------------------------------------

def find_ticket_details(code):
    if not valid_ticket_code(code):
        return None
    return get_db().execute("""
        SELECT r.id, r.status, r.prepared_at, r.received_at,
               u.username, m.menu_date, m.name AS menu_name, m.meal_type
        FROM tickets t JOIN reservations r ON r.id=t.reservation_id
        JOIN users u ON u.id=r.student_id JOIN menus m ON m.id=r.menu_id
        WHERE t.code=?
    """, (code,)).fetchone()


@app.get("/admin")
@role_required("admin")
def admin_dashboard():
    """관리자가 날짜와 메뉴별 예약 현황을 확인합니다."""

    scanned_code = session.pop('scanned_ticket_code', '')
    scanned_ticket = find_ticket_details(scanned_code)
    selected_date = request.args.get(
        "date",
        now_kst().date().isoformat(),
    )

    if scanned_ticket:
        selected_date = scanned_ticket['menu_date']

    # HTML date 입력값 형식이 맞지 않으면 오늘로 복구합니다.
    try:
        date.fromisoformat(selected_date)
    except ValueError:
        selected_date = now_kst().date().isoformat()

    menus = get_db().execute(
        """
        SELECT
            m.*,
            COALESCE(
                SUM(
                    CASE
                        WHEN r.status <> '취소'
                        THEN r.quantity
                        ELSE 0
                    END
                ),
                0
            ) AS reserved_quantity,
            COALESCE(
                SUM(
                    CASE
                        WHEN r.status = '예약 완료'
                        THEN 1
                        ELSE 0
                    END
                ),
                0
            ) AS reservation_completed_count,
            COALESCE(
                SUM(
                    CASE
                        WHEN r.status = '준비 완료'
                        THEN 1
                        ELSE 0
                    END
                ),
                0
            ) AS prepared_count,
            COALESCE(
                SUM(
                    CASE
                        WHEN r.status = '수령 완료'
                        THEN 1
                        ELSE 0
                    END
                ),
                0
            ) AS received_count,
            COALESCE(
                SUM(
                    CASE
                        WHEN r.status = '취소'
                        THEN 1
                        ELSE 0
                    END
                ),
                0
            ) AS cancelled_count
        FROM menus m
        LEFT JOIN reservations r
            ON r.menu_id = m.id
        WHERE m.menu_date = ?
        GROUP BY m.id
        ORDER BY m.start_time
        """,
        (selected_date,),
    ).fetchall()

    reservations_for_date = get_db().execute(
        """
        SELECT
            r.*,
            u.username,
            m.menu_date,
            m.name AS menu_name,
            t.code AS ticket_code
        FROM reservations r
        JOIN users u
            ON u.id = r.student_id
        JOIN menus m
            ON m.id = r.menu_id
        LEFT JOIN tickets t
            ON t.reservation_id = r.id
        WHERE m.menu_date = ?
        ORDER BY m.name, r.created_at
        """,
        (selected_date,),
    ).fetchall()

    return render_template(
        "admin.html",
        selected_date=selected_date,
        menus=menus,
        reservations=reservations_for_date,
        scanned_ticket_code=scanned_code,
        scanned_ticket=scanned_ticket,
    )

# ---------------------------------------------------------
# 관리자 - 준비 완료
# ---------------------------------------------------------

@app.get('/ticket/<int:reservation_id>/qr.svg')
@role_required('student')
def ticket_qr(reservation_id):
    row = get_db().execute("SELECT t.code, r.status FROM tickets t JOIN reservations r ON r.id=t.reservation_id WHERE r.id=? AND r.student_id=?", (reservation_id, session['user_id'])).fetchone()
    if row is None:
        abort(404)
    if row['status'] in ('취소', '수령 완료'):
        abort(410)
    from qr_ticket import make_ticket_qr
    scan_url = ticket_scan_url(row['code'], request.host_url, config.PUBLIC_URL)
    response = Response(make_ticket_qr(scan_url), mimetype='image/svg+xml')
    response.headers['Cache-Control'] = 'no-store, private'
    return response


@app.get('/admin/scan')
def scan_ticket_link():
    """Opening a QR link only fills the admin form; pickup still requires a POST."""
    code = request.args.get('code', '')
    if not valid_ticket_code(code):
        abort(400)
    if 'user_id' not in session:
        session['pending_ticket_code'] = code
        flash('식권 QR을 읽었습니다. 관리자 로그인 후 코드가 자동 입력됩니다.')
        return redirect(url_for('login'))
    if session.get('role') != 'admin':
        abort(403)
    session['scanned_ticket_code'] = code
    return redirect(url_for('admin_dashboard', _anchor='receive'))


@app.after_request
def protect_scan_response(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    if request.endpoint == 'static':
        if request.args.get('v'):
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    else:
        response.headers['Cache-Control'] = 'no-store, private'
    return response


@app.get('/admin/menus')
@role_required('admin')
def manage_menus():
    selected = request.args.get('date', now_kst().date().isoformat())
    try:
        selected = date.fromisoformat(selected).isoformat()
    except ValueError:
        abort(400)
    menus = get_db().execute("SELECT m.*, (SELECT coalesce(sum(r.quantity),0) FROM reservations r WHERE r.menu_id=m.id AND r.status<>'취소') AS active_quantity FROM menus m WHERE m.menu_date=? ORDER BY m.start_time", (selected,)).fetchall()
    edit = request.args.get('edit')
    editing = None
    if edit:
        editing = next((m for m in menus if str(m['id']) == edit), None)
        if editing is None:
            abort(404)
    return render_template('admin_menus.html', selected_date=selected, menus=menus, editing=editing)


@app.post('/admin/menus/save')
@role_required('admin')
def save_menu():
    db = get_db()
    selected = request.form.get('menu_date', '')
    try:
        selected = date.fromisoformat(selected).isoformat()
        meal = request.form.get('meal_type', '')
        if meal not in config.RESERVATION_WINDOWS:
            raise ValueError('조식 또는 중식을 선택하세요.')
        description = request.form.get('description', '').strip()
        served = request.form.get('is_served') == '1'
        quantity = int(request.form.get('total_quantity', ''))
        if quantity < 0 or quantity > 10000:
            raise ValueError('수량은 0~10000 사이로 입력하세요.')
        if len(description) > 3000 or (served and not description):
            raise ValueError('운영하는 식단은 음식 목록을 3000자 이내로 입력하세요.')
        begin_write_transaction()
        old = db.execute('SELECT id FROM menus WHERE menu_date=? AND meal_type=?', (selected,meal)).fetchone()
        active = db.execute("SELECT coalesce(sum(quantity),0) FROM reservations WHERE menu_id=? AND status<>'취소'", (old['id'],)).fetchone()[0] if old else 0
        if quantity < active or (not served and active):
            raise ValueError('유효한 예약이 있습니다. 예약 수량보다 공급량을 줄이거나 운영을 중단할 수 없습니다.')
        start, end = config.RESERVATION_WINDOWS[meal]
        values = (meal+' 식단', description if served else '운영안함', int(served), '', now_kst().isoformat(timespec='seconds'), start, end, end, quantity if served else 0)
        if old:
            db.execute('UPDATE menus SET name=?,description=?,is_served=?,source_url=?,fetched_at=?,start_time=?,end_time=?,cancel_deadline=?,total_quantity=? WHERE id=?', (*values,old['id']))
        else:
            db.execute('INSERT INTO menus(name,description,is_served,source_url,fetched_at,start_time,end_time,cancel_deadline,total_quantity,menu_date,meal_type) VALUES(?,?,?,?,?,?,?,?,?,?,?)', (*values,selected,meal))
        db.commit()
        flash('식단을 저장했습니다. 학생 화면에 바로 반영됩니다.')
    except (ValueError, TypeError) as exc:
        db.rollback()
        flash('식단 저장 실패: '+str(exc))
    return redirect(url_for('manage_menus', date=selected if len(selected)==10 else now_kst().date().isoformat()))


@app.post('/admin/diet/sync')
@role_required('admin')
def sync_official_diet():
    from diet_sync import fetch_diet, store_diet
    try:
        rows = fetch_diet()
        db = get_db()
        begin_write_transaction()
        summary = store_diet(db, rows)
        db.commit()
        flash(f"공식 식단 갱신: 신규 {summary['inserted']}건, 수정 {summary['updated']}건. "
              f"관리자 수정 {summary['kept_manual']}건과 예약된 식단 {summary['kept_reserved']}건은 유지했습니다.")
    except Exception:
        get_db().rollback()
        flash('공식 식단을 가져오지 못했습니다. 기존 식단을 유지합니다.')
    return redirect(url_for('manage_menus'))


@app.post("/admin/reservations/<int:reservation_id>/prepare")
@role_required("admin")
def prepare_reservation(reservation_id):
    """예약 완료 상태의 예약을 준비 완료 상태로 변경합니다.

    상태 변경과 준비 완료 알림 생성을 하나의 트랜잭션으로 처리합니다.
    """

    db = get_db()
    return_date = now_kst().date().isoformat()

    try:
        begin_write_transaction()

        reservation = db.execute(
            """
            SELECT
                r.*,
                m.name AS menu_name,
                m.menu_date
            FROM reservations r
            JOIN menus m
                ON m.id = r.menu_id
            WHERE r.id = ?
            """,
            (reservation_id,),
        ).fetchone()

        if reservation is None:
            raise ValueError("존재하지 않는 예약입니다.")

        return_date = reservation["menu_date"]
        if reservation["status"] != "예약 완료":
            raise ValueError(
                "예약 완료 상태인 예약만 준비 완료 처리할 수 있습니다."
            )

        prepared_at = now_kst_text()

        db.execute(
            """
            UPDATE reservations
            SET status = '준비 완료',
                prepared_at = ?
            WHERE id = ?
              AND status = '예약 완료'
            """,
            (
                prepared_at,
                reservation_id,
            ),
        )

        create_notification(
            db,
            reservation["student_id"],
            reservation_id,
            "준비완료",
            f"{reservation['menu_name']} 준비가 완료되었습니다.",
        )

        db.commit()

        flash("준비 완료 처리되었습니다.")

    except ValueError as exc:
        db.rollback()
        flash(str(exc))

    except sqlite3.IntegrityError:
        db.rollback()
        flash("준비 완료 알림 중복 또는 데이터 오류가 발생했습니다.")

    except Exception:
        db.rollback()
        app.logger.exception("준비 완료 처리 오류")
        flash("준비 완료 처리 중 오류가 발생했습니다.")

    scanned_code = request.form.get('return_ticket_code', '')
    scanned_ticket = find_ticket_details(scanned_code)
    if scanned_ticket and scanned_ticket['id'] == reservation_id:
        session['scanned_ticket_code'] = scanned_code
        return redirect(url_for('admin_dashboard', _anchor='receive'))
    return redirect(url_for('admin_dashboard', date=return_date))

# ---------------------------------------------------------
# 관리자 - 수령 완료
# ---------------------------------------------------------

@app.post("/admin/receive")
@role_required("admin")
def receive_ticket():
    """관리자가 식권 코드를 확인하고 수령 완료 처리합니다.

    검증 순서:
    1. 식권 존재 여부
    2. 연결된 예약의 유효 상태
    3. 이미 수령 완료되었는지
    """

    code = request.form.get("ticket_code", "").strip()

    if not code:
        flash("식권 코드를 입력하세요.")
        return redirect(url_for("admin_dashboard", _anchor="receive"))

    db = get_db()

    try:
        begin_write_transaction()

        # 1. 식권 존재 여부 확인
        ticket_row = db.execute(
            """
            SELECT
                t.id AS ticket_id,
                t.code,
                r.id AS reservation_id,
                r.student_id,
                r.status,
                r.received_at
            FROM tickets t
            LEFT JOIN reservations r
                ON r.id = t.reservation_id
            WHERE t.code = ?
            """,
            (code,),
        ).fetchone()

        if ticket_row is None:
            raise ValueError("존재하지 않는 식권입니다.")

        # 연결 예약이 없으면 유효하지 않은 식권입니다.
        if ticket_row["reservation_id"] is None:
            raise ValueError("연결된 예약이 없는 식권입니다.")

        # 2. 예약 상태 확인
        if ticket_row["status"] == "취소":
            raise ValueError("취소된 식권은 사용할 수 없습니다.")

        if ticket_row["status"] not in ("준비 완료", "예약 완료"):
            if ticket_row["status"] == "수령 완료":
                # 아래의 3번 검증에서 별도로 처리할 수 있지만
                # 요구사항의 검증 순서를 명확하게 하기 위해 상태를 확인합니다.
                pass
            else:
                raise ValueError("현재 수령할 수 없는 예약입니다.")

        # 3. 이미 수령 완료인지 확인
        if ticket_row["status"] == "수령 완료":
            raise ValueError("이미 사용된 식권입니다.")

        received_at = now_kst_text()

        # 준비 완료된 식권만 실제 수령 처리합니다.
        if ticket_row["status"] != "준비 완료":
            raise ValueError(
                "아직 준비 완료되지 않은 예약입니다."
            )

        # 조건을 다시 WHERE에 넣어 중복 요청에서도 한 번만 변경되게 합니다.
        cursor = db.execute(
            """
            UPDATE reservations
            SET status = '수령 완료',
                received_at = ?
            WHERE id = ?
              AND status = '준비 완료'
            """,
            (
                received_at,
                ticket_row["reservation_id"],
            ),
        )

        if cursor.rowcount != 1:
            raise ValueError(
                "이미 처리되었거나 수령할 수 없는 예약입니다."
            )

        db.commit()

        flash("수령 완료 처리되었습니다.")

    except ValueError as exc:
        db.rollback()
        flash(str(exc))

    except Exception:
        db.rollback()
        app.logger.exception("수령 처리 오류")
        flash("수령 처리 중 오류가 발생했습니다.")

    checked = find_ticket_details(code)
    if checked and checked['status'] != '수령 완료':
        session['scanned_ticket_code'] = code
    return redirect(url_for('admin_dashboard', date=checked['menu_date'] if checked else None, _anchor='receive'))

# ---------------------------------------------------------
# 개발 실행
# ---------------------------------------------------------


@app.template_filter("status_class")
def status_class(value):
    """한글 예약 상태를 공백 없는 화면 스타일 코드로 변환합니다."""
    return {"예약 완료": "reserved", "준비 완료": "prepared", "수령 완료": "received", "취소": "cancelled"}.get(value, "neutral")

@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(405)
@app.errorhandler(410)
@app.errorhandler(413)
@app.errorhandler(500)
def friendly_error(error):
    """오류 코드를 유지하면서 한글 안내와 복귀 경로를 제공합니다."""
    messages = {400: "요청을 확인할 수 없습니다. 화면을 새로 열고 다시 시도해 주세요.",
                403: "이 화면에 접근할 권한이 없습니다.",
                404: "요청한 페이지 또는 본인의 식권을 찾을 수 없습니다.",
                405: "화면의 버튼을 이용해 요청해 주세요.",
                410: "취소되었거나 이미 사용한 식권입니다.",
                413: "입력한 내용이 너무 큽니다. 음식 목록과 입력 내용을 줄여 주세요.",
                500: "처리 중 문제가 발생했습니다. 잠시 후 다시 시도해 주세요."}
    return render_template("error.html", code=error.code, message=messages[error.code]), error.code


if __name__ == "__main__":
    from init_db import create_database
    create_database()
    # 개발용 서버입니다.
    # 실제 서비스에서는 Flask 개발 서버를 사용하지 않습니다.
    app.run(
        host="0.0.0.0",
        port=config.PORT,
        debug=False,
    )
