# 측정 기기

`whisperlite sysinfo` 결과를 기기마다 남깁니다. 기기 간 비교(검증 지표 ④)와 Docker·직접 실행 비교(⑥)의 근거가 됩니다.

| 담당 | 기기 | OS | CPU (물리/논리 코어) | RAM | Docker 메모리 할당 | 비고 |
|---|---|---|---|---|---|---|
| curydev | 자작 데스크톱 (ASRock A520M-ITX/ac) | Windows 11 Education 26200, Docker Desktop 4.98 (WSL2) | AMD Ryzen 7 5700X3D (8/16) | 16GB | 7.7GB (WSL2 기본값: RAM의 50%) | 노트북 아님. `WHISPERLITE_HOST=amd-5700x3d-desktop`, 스레드 8. 직접 실행: Python 3.10.20 venv(Docker와 같은 패키지 버전), whisper.cpp f92e1e4d(Docker와 같은 커밋)를 MSVC 2022 /arch:AVX2 + OpenMP로 빌드, ffmpeg 9.0.2(Docker는 4.4), 측정 중 Docker Desktop·WSL 끔. |
| curydev | MacBook Air 13 (M3, 2024, Mac15,12) | macOS 27.0.1 (medium은 27.2), Colima 0.10.3 + Docker 29.9.2 | Apple M3 (8/8, 성능 4 + 효율 4) | 8GB | 6GB (Colima VM, 8 CPU) | 노트북, 팬 없음. `WHISPERLITE_HOST=macbookair-m3`, 스레드 8. 직접 실행: Python 3.10.22 venv(Docker와 같은 패키지 버전), whisper.cpp 482279b8를 macOS 기본 설정(Accelerate)으로 빌드, 측정 중 Colima 끔. |
| parkchanhee200438 | 노트북 | 미기재 | Intel Core i5-10210U (4/8) | 8GB | 미기재 | 결과의 호스트 이름 `DESKTOP-0111OH2`, 스레드 4. Docker만 측정. 메모리 부족으로 medium 제외(tiny~small 15개). |
| zoon318 | LG gram 16 (노트북) | 미기재 (Windows인지 WSL인지 미기재) | Intel Core i5-10210U (4/8) | 미기재 | 해당 없음 | 결과의 호스트 이름 `lg-gram16`, 스레드 4. Docker 없이 직접 실행. faster-whisper 6개 조합(tiny~small × FP32/INT8)만 50문장으로 측정(PR #4). 패키지 버전 미기재. |
| zoon318 | 데스크톱 | WSL2 (Windows 버전 미기재) | AMD Ryzen 5 5600X (6/12) | 미기재 | 해당 없음 | 결과의 호스트 이름 `desktop-8afclth`, 스레드 6. WSL2 안에서 직접 실행. faster-whisper 8개는 처음에 PyAV `metadata_errors` 오류로 실패해, PyAV를 `av<15`로 낮춘 뒤 다시 측정(PR #2). 패키지 버전 미기재. |
