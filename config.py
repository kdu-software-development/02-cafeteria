"""과제용 운영값과 실행 설정. 실제 학교 식당 운영값이 아닙니다."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
MEAL_WINDOWS = {"조식": ("09:00", "10:00"), "중식": ("12:00", "13:20")}
# 예약은 식사 종료 20분 전 마감합니다. 취소도 예약 마감 시각 전까지 허용합니다.
RESERVATION_WINDOWS = {"조식": ("09:00", "09:40"), "중식": ("12:00", "13:00")}
# 과제 시연 모드: 날짜·시간 제한만 해제합니다. 0으로 설정하면 정상 운영 규칙 적용.
DEMO_MODE = os.environ.get("CAFETERIA_DEMO_MODE", "1") == "1"
DEMO_MEAL_QUANTITY = 100
DIET_SOURCE_URL = "https://www.kduniv.ac.kr/kor/CMS/DietMenuMgr/list.do?mCode=MN183&searchDietCategory=6"
RESERVATION_START = "12:00"
RESERVATION_END = "13:00"
CANCEL_DEADLINE = "13:00"
CROWD_WINDOW_MINUTES = 30
CROWD_LOW = 2
CROWD_HIGH = 5
TIMEZONE = "Asia/Seoul"
DATABASE = os.environ.get("CAFETERIA_DATABASE", str(BASE_DIR / "instance/cafeteria.db"))
AUTH_DIAGNOSTICS = os.environ.get("CAFETERIA_AUTH_DIAGNOSTICS", "0") == "1"
PORT = int(os.environ.get("CAFETERIA_PORT", "5002"))
# Optional origin override, e.g. http://192.0.2.42:5002; otherwise detect the LAN address.
PUBLIC_URL = os.environ.get("CAFETERIA_PUBLIC_URL", "").strip().rstrip("/")

def load_secret():
    """공개된 고정 키 대신 PC마다 생성한 세션 서명 키를 재사용합니다."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = BASE_DIR / "instance/.secret_key"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    return path.read_text(encoding="utf-8").strip()

SECRET_KEY = load_secret()
