# 교내 학식 사전 예약 서비스

2회차 실제 제출본의 학생 예약, QR 식권, 관리자 수령 처리, 관리자 메뉴 관리 및 공식 식단 연동을 담았습니다.

```powershell
python -m pip install -r requirements.txt
python app.py
```

로컬 주소는 http://127.0.0.1:5002/ 입니다. 자세한 실행 방법은 [README.txt](README.txt), 설계는 [핵심 기능 플로우차트](docs/flowcharts/)에서 확인할 수 있습니다.

공개 배포에는 시연용 계정과 DB를 사용합니다. 무료 인스턴스의 예약은 재시작 시 초기화될 수 있습니다.
