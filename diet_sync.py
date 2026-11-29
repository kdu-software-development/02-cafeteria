"""양주 학생식당 공식 HTML을 날짜·조식·중식별로 읽고 저장합니다."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen
from time_utils import KST
import config


class DietParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.dates = []
        self.rows = []
        self.row = []
        self.cell = None
        self.depth = 0
        self.active = False
        self.campus_selected = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'table' and 'tbl-type01' in attrs.get('class', '').split():
            self.active = True
        if not self.active:
            return
        if tag == 'tr':
            self.row = []
        if tag in ('td', 'th'):
            self.cell = []
            stamp = attrs.get('id', '')
            if stamp.startswith('calDay'):
                self.dates.append(date.fromisoformat(stamp[6:].replace('.', '-')).isoformat())
        if tag == 'br' and self.cell is not None:
            self.cell.append('\n')

    def handle_data(self, value):
        if self.active and self.cell is not None:
            self.cell.append(value)

    def handle_endtag(self, tag):
        if not self.active:
            return
        if tag in ('td', 'th') and self.cell is not None:
            lines = [' '.join(x.split()) for x in ''.join(self.cell).splitlines()]
            self.row.append('\n'.join(x for x in lines if x))
            self.cell = None
        if tag == 'tr' and self.row:
            self.rows.append(self.row)
        if tag == 'table':
            self.active = False


def parse_diet(html):
    caption = re.search(r'<caption[^>]*>(.*?)</caption>', html, re.S)
    if not caption or '메트로폴캠퍼스(경기도 양주)' not in caption.group(1):
        raise ValueError('양주 학생식당 식단인지 확인할 수 없습니다.')
    parser = DietParser()
    parser.feed(html)
    if len(set(parser.dates)) != 5:
        raise ValueError('공식 식단 날짜 5개를 읽을 수 없습니다. 기존 식단을 유지합니다.')
    meals = {}
    for row in parser.rows:
        if row[0] in config.MEAL_WINDOWS:
            if len(row) != 6:
                raise ValueError('공식 식단 열 구조가 변경되었습니다.')
            meals[row[0]] = row[1:]
    if set(meals) != set(config.MEAL_WINDOWS):
        raise ValueError('조식과 중식 행을 모두 읽을 수 없습니다.')
    result = []
    for meal, values in meals.items():
        for stamp, description in zip(parser.dates, values):
            closed = not description or any(x in description.replace(' ', '') for x in ['운영안함', '공휴일', '휴일', '휴무', '미운영', '한글날', '추석', '설날'])
            result.append({'menu_date': stamp, 'meal_type': meal, 'description': description or '식단 미등록', 'is_served': not closed})
    return result


def fetch_diet():
    req = Request(config.DIET_SOURCE_URL, headers={'User-Agent': 'Mozilla/5.0'})
    with urlopen(req, timeout=20) as response:
        content = response.read(2 * 1024 * 1024 + 1)
        if len(content) > 2 * 1024 * 1024:
            raise ValueError('식단 응답 크기가 너무 큽니다.')
        html = content.decode('utf-8')
    return parse_diet(html)


def store_diet(db, rows, fetched_at=None):
    """Merge official rows while preserving manually edited or already reserved meals."""
    stamp = fetched_at or datetime.now(KST).isoformat(timespec='seconds')
    rows = list(rows)
    seen = set()
    for row in rows:
        key = (date.fromisoformat(row['menu_date']).isoformat(), row['meal_type'])
        if key in seen or key[1] not in config.RESERVATION_WINDOWS:
            raise ValueError('식단 날짜·식사 구분이 중복되거나 올바르지 않습니다.')
        seen.add(key)
        if (not isinstance(row['description'], str) or len(row['description']) > 3000
                or row['is_served'] not in (True, False, 0, 1)
                or (row['is_served'] and not row['description'].strip())):
            raise ValueError('식단 내용 또는 운영 정보가 올바르지 않습니다.')
    result = {'inserted': 0, 'updated': 0, 'kept_manual': 0, 'kept_reserved': 0}
    for row in rows:
        old = db.execute('SELECT id,source_url,is_served,total_quantity FROM menus WHERE menu_date=? AND meal_type=?',
                         (row['menu_date'], row['meal_type'])).fetchone()
        if old and not old[1]:
            result['kept_manual'] += 1
            continue
        if old and db.execute("SELECT 1 FROM reservations WHERE menu_id=? AND status<>'취소' LIMIT 1", (old[0],)).fetchone():
            result['kept_reserved'] += 1
            continue
        start, end = config.RESERVATION_WINDOWS[row['meal_type']]
        served = int(row['is_served'])
        if not served:
            quantity = 0
        elif old and old[2]:
            quantity = old[3]
        else:
            quantity = config.DEMO_MEAL_QUANTITY
        db.execute('''INSERT INTO menus(menu_date,name,description,meal_type,is_served,source_url,fetched_at,start_time,end_time,cancel_deadline,total_quantity)
            VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(menu_date,meal_type) DO UPDATE SET
            name=excluded.name, description=excluded.description,is_served=excluded.is_served,
            source_url=excluded.source_url,fetched_at=excluded.fetched_at,
            start_time=excluded.start_time,end_time=excluded.end_time,cancel_deadline=excluded.cancel_deadline,
            total_quantity=excluded.total_quantity''',
            (row['menu_date'], row['meal_type']+' 식단', row['description'], row['meal_type'], served,
             row.get('source_url', config.DIET_SOURCE_URL), stamp, start, end, end, quantity))
        result['updated' if old else 'inserted'] += 1
    return result


def sync(html_path=None):
    rows = parse_diet(Path(html_path).read_text(encoding='utf-8-sig')) if html_path else fetch_diet()
    with closing(sqlite3.connect(config.DATABASE)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        store_diet(db, rows)
    return rows


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='양주 학생식당 공식 식단 갱신')
    parser.add_argument('--html', help='공식 식단 페이지에서 저장한 HTML 파일')
    args = parser.parse_args()
    try:
        rows = sync(args.html)
    except Exception as exc:
        raise SystemExit('식단 갱신 실패. 기존 식단을 유지합니다: ' + str(exc))
    print('양주 학생식당 공식 식단 갱신:', len(rows), '건', min(x['menu_date'] for x in rows), '~', max(x['menu_date'] for x in rows))
