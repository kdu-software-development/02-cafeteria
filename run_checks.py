"""Run isolated application checks without modifying the service database."""
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SUITES = (
    ('test_meal_windows.py', '새작업본_검증결과.json'),
    ('test_demo_mode.py', '시연모드_검증결과.json'),
    ('test_qr_admin.py', 'QR_식단관리_검증결과.json'),
    ('test_qr_links.py', 'QR_링크_검증결과.json'),
    ('test_reliability.py', '안정성_최적화_검증결과.json'),
)


def main():
    suites = []
    for script, report in SUITES:
        print(f'\n[{script}]', flush=True)
        count = 0
        try:
            result = subprocess.run([sys.executable, '-X', 'utf8', str(ROOT / script)],
                                    cwd=ROOT, timeout=180, check=False)
            passed = result.returncode == 0
            if passed:
                rows = json.loads((ROOT / report).read_text(encoding='utf-8'))
                rows = rows['결과'] if isinstance(rows, dict) else rows
                passed = bool(rows) and all(row.get('결과') == '통과' for row in rows)
                count = len(rows)
        except (subprocess.TimeoutExpired, OSError, ValueError, KeyError) as error:
            print(f'검증 실행 실패: {error}', flush=True)
            passed = False
        suites.append({'script': script, 'passed': passed, 'checks': count})
    report = {'checked_at': datetime.now(timezone.utc).isoformat(),
              'passed': all(suite['passed'] for suite in suites),
              'checks': sum(suite['checks'] for suite in suites), 'suites': suites}
    (ROOT / '전체_검증결과.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"\n전체 검증 {'통과' if report['passed'] else '실패'}: {report['checks']}항목", flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
