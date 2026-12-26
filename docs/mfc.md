# PostgreSQL Migration Tool · MFC x64 1.5.6

Windows Server 2012 R2 GUI 환경을 대상으로 만든 별도 C++17 프로그램입니다. 현장 서버에서의 합격 판정은 아래 점검 후 내리세요. 기존 MFC 저장소를 그대로 사용합니다. Python과 Rust 앱의 작업 이력과 활성화 상태는 가져오지 않습니다.

## 실행과 안전 점검

1. `DBMigrationTool-MFC-Setup-1.5.6.exe`를 실행해 현재 사용자 계정에 설치합니다. 시작 메뉴의 DB Migration Tool MFC를 엽니다. ZIP은 압축을 풀어 같은 빌드의 `DBMTCore.dll`을 EXE 옆에 둔 상태에서 `DBMigrationTool-MFC.exe`를 직접 실행합니다. 실행에 Python, Qt, WebView2, Rust, PostgreSQL 클라이언트 설치가 필요 없습니다. DLL이 없거나 SHA-256이 일치하지 않으면 실행을 중단합니다. 이때 같은 설치본으로 재설치하세요.
2. 처음에는 연결 테스트와 탐색을 할 수 있습니다. 신규 이관·작업 재개·프로필 저장에는 하단에서 발급된 DBMT1 키를 등록합니다. 비밀번호와 파일 암호는 매번 입력합니다. 라이선스와 이력은 Windows DPAPI로 보호하며 프로필의 주소·사용자 이름은 로컬 DB에 평문으로 남습니다. 저장 위치는 `%LOCALAPPDATA%\DBMigrationTool-MFC\migration.sqlite`입니다.
3. DB 간 복사, 내보내기 또는 가져오기를 선택합니다. TLS 기본값은 libpq의 `verify-full`입니다. 서버 이름과 인증서가 맞아야 하며 신뢰할 CA를 `%APPDATA%\postgresql\root.crt`에 둡니다. TLS 체크를 해제하면 평문으로 전송합니다.
4. 날짜를 YYYY-MM-DD로 입력합니다. PH·PS는 일별, TH·ED·RT는 해당 월 전체를 포함합니다. 원본 탐색은 실제 행 수를 셉니다. 파일 탐색은 인증된 manifest의 행 수를 읽고 가져올 때 CSV의 SHA-256과 크기를 검사합니다.
5. 파티션 찾기를 누르고 선택 목록, 원본과 대상을 확인한 후 선택 이관을 실행합니다. 먼저 격리된 복제본에서 시험하세요. 원본에는 읽기 전용 연결을 사용합니다. 대상은 public 스키마에 상속 테이블, 키, 라우팅, partition_table_info를 생성할 권한이 필요합니다. 비어 있지 않은 파티션은 거부합니다. 지원 범위는 이 앱의 다섯 BMS 테이블 구조입니다.
6. 중지는 다음 처리 경계에서 적용됩니다. 연결·행 수 조회·잠금 대기 중에는 응답이 돌아올 때까지 기다릴 수 있습니다. 완료한 파티션은 유지됩니다. 이력에서 미완료 작업을 선택한 후 비밀번호를 다시 입력하고 재개합니다. 원본을 고정하고 동일 대상에 다른 프로그램으로 동시에 쓰지 마세요. 행 수 확인만으로 같은 크기의 내용 변경을 검출할 수 없습니다.
7. 대상 커밋과 로컬 기록 사이에 중단되면 대상과 마지막 완료 기록을 대조하세요. 충돌한 테이블을 자동 삭제하지 않습니다. 아카이브도 중단 후 `.dbmt-staging`이나 미등록 CSV가 남았다면 먼저 별도 보관하고 manifest와 비교하세요. v3 암호는 위변조 검사용입니다. CSV와 manifest는 평문이므로 저장 매체의 접근을 제한하세요.

## 폐쇄망과 라이선스 시각

DBMT1의 발급일부터 만료일 23시 59분 59초까지 한국 표준시(KST)로 사용할 수 있습니다. 등록·재등록, 등록된 앱 시작, 프로필 저장, 이관 시작·재개 때 확인합니다. 이미 진행 중인 복사는 날짜가 바뀌어도 중단하지 않습니다.

- **서버 기준**은 HTTPS로 `https://license.lgetech.co.kr/lgetech-license/healthz`에 직접 접속해 받은 Date와 Windows의 경과 시간을 사용합니다. 키, 고객명, DB 설정은 전송하지 않습니다. 서버에서 키 취소 여부를 조회하는 기능은 없습니다.
- **서버 추정**은 같은 실행 중 서버와 연결이 끊겨 마지막 서버 시각부터 경과한 시간을 적용한 상태입니다. 검증할 때마다 이전 조회 성공 후 5분, 실패 후 1분이 지났으면 다시 접속합니다.
- **오프라인**은 서버 시각을 받지 못한 상태입니다. 처음부터 폐쇄망이어도 등록할 수 있으며 정기 접속 기한은 없습니다. Windows 시각이 저장한 시각보다 이르면 차단합니다. 직전 기준이 서버이고 PC가 5분 이내로 느리면 저장한 서버 시각을 유지합니다. 만료일은 연장되지 않습니다.

시각 기록은 기존 등록의 마지막 시각에서 이어지며 Windows 계정의 DPAPI로 보호해 키와 별도로 같은 SQLite DB에 저장합니다. 만료 확인과 재등록에도 유지합니다. PC 시각이 정확한지 점검한 뒤 다시 시도하세요. 잘못된 미래 시각이 저장되면 정상 시각으로 복구하고 서버에 연결해 재검증해야 할 수 있습니다. 서버와 5분 넘게 차이가 나거나 역행으로 차단되면 오류 로그를 확인하세요.

완전 폐쇄망에서 첫 등록 시각의 정확성, 시계 정지, 로컬 기록 삭제·과거 백업 복원은 독립적으로 판별할 수 없습니다. 현장 내부 시간 동기화와 Windows 시각 변경 권한 관리도 권장합니다.

## 오류 로그

작업이 끝나면 **작업 이력 → 오류 로그**를 엽니다. 최근 500건을 최신순으로 표시합니다. 행을 선택하면 발생 시각(PC 현지 시각), 작업 단계, 해당 파티션, 오류 원인과 제공된 오류 코드를 확인할 수 있습니다. **상세 복사**로 선택한 내용을 복사합니다. 사용자가 요청한 정상 중지는 작업 이력에만 남습니다.

![오류 로그 대화상자](mfc-errors.png)

프로필 저장·삭제, DB 연결과 탐색, 이관·파일 작업, 라이선스 등록, 이력 저장 실패를 기록합니다. 비밀번호와 키, SQL 원문, 데이터 행은 기록하지 않습니다. 대상 커밋 직후 완료 기록 저장에 실패한 경우 대상의 실제 행 수를 확인한 후 재개하세요.

로그는 이력 DB와 별도로 `%LOCALAPPDATA%\DBMigrationTool-MFC\errors.jsonl`에 저장합니다. 1 MiB에 이르면 다음 기록 시 `errors.previous.jsonl`로 교체하며 이전 파일 한 개를 보관합니다. 로그 파일 쓰기까지 실패하면 현재 실행 중에만 조회할 수 있으므로 종료 전에 상세 내용을 복사하세요.

## 이관 DLL과 빌드 검증

MFC 실행 파일이 화면, 오류 로그, DPAPI와 SQLite 저장을 담당합니다. DB 연결, 파티션 탐색, COPY, v3 파일 처리와 DBMT1 서명 검증은 `DBMTCore.dll`에서 수행합니다. 공개 함수 `dbmt_execute_v1`은 UTF-8 문자열과 진행·중지·이력 콜백을 사용합니다. 콜백에 전달된 포인터는 호출 중에만 유효합니다.

빌드 PC에 Lyra 0.3.0 Windows x64와 대응하는 LLVM 23 SDK를 준비합니다. `build-core.ps1`이 도구 해시를 확인합니다. JSON 템플릿 컴파일에 필요한 스택을 확보하기 위해 빌드 폴더에 복사한 clang-cl에만 16 MiB를 지정합니다. LLVM IR에 Lyra의 심볼명 변경, 상수 변환, 블록 재배치, 문자열 암호화를 적용하고 변환 건수와 DLL 해시를 `build\protection.json`에 남깁니다. 변환 대상은 도구가 지원하는 코드와 문자열에 한정됩니다. 난독화와 해시 대조만으로 위변조를 모두 방지할 수 없습니다.

## 개발 PC에서 빌드

VS 2022 C++ Build Tools, v143 x64 MFC 구성 요소, Windows SDK, Git, vcpkg가 필요합니다. 빌드한 vcpkg 커밋은 `69ec07cccbefc8b3b475a35d0c356557d9a55f58`입니다. 빌드 도구는 현장 서버에 설치하지 않습니다.

```bat
git clone https://github.com/microsoft/vcpkg.git C:\tools\dbmt-vcpkg
git -C C:\tools\dbmt-vcpkg checkout 69ec07cccbefc8b3b475a35d0c356557d9a55f58
call C:\tools\dbmt-vcpkg\bootstrap-vcpkg.bat -disableMetrics
cd mfc
set "LYRA_HOME=C:\tools\lyra-v0.3.0-x86_64-pc-windows-msvc"
set "LYRA_LLVM_BIN=C:\tools\lyra-sdk\bin"
build.cmd C:\tools\dbmt-vcpkg
```

`build\DBMigrationTool-MFC.exe`와 `build\DBMTCore.dll`, `build\exports.txt`, `build\imports.txt`를 확인합니다. Visual Studio에서 솔루션을 열 때는 VCPKG_ROOT를 같은 경로로 설정하세요. 배포 시 프로젝트 LICENSE와 libpq, SQLite, OpenSSL, nlohmann-json의 고지문을 포함합니다.

## 검증

- REA CLI와 Python 3이 설치된 검증 PC에서 `python3 verify-rea.py <빌드 폴더>`를 실행합니다. EXE, DLL, protection.json이 필요합니다. REA의 `inspect-artifact`로 두 파일의 PE 형식과 SHA-256을 확인하고 DLL은 빌드 기록과 대조합니다. 결과는 각 파일 옆의 `.rea.json`에 저장됩니다. 이 결과와 중간 IR은 배포하지 않습니다.
- 설치 파일 생성 후 기존 설치가 없는 Windows 테스트 계정에서 `.\test-installer.ps1`로 설치·실행·DLL 누락과 변조 거부·복구·제거를 확인합니다.

- Windows에서 PostgreSQL 16 개발 도구가 기본 경로에 있으면 `build.cmd C:\tools\dbmt-vcpkg test`로 임시 루프백 클러스터에서 테스트합니다. 운영 주소를 입력할 필요가 없습니다.
- macOS에서 PostgreSQL 개발 헤더, OpenSSL 3, SQLite, nlohmann-json을 사용해 common.cpp, storage.cpp, domain.cpp, errors.cpp, migration.cpp, archive.cpp, tests.cpp를 C++17로 컴파일합니다. `PG_SOURCE_BIN=/path/to/9.3/bin PG_TARGET_BIN=/path/to/16/bin bash integration.sh /absolute/path/to/tests`로 일회용 두 클러스터를 띄웁니다.
- 현장 서버에서는 `start "" /wait DBMigrationTool-MFC.exe /smoke` 실행 후 다음 줄에 `echo %ERRORLEVEL%`을 입력합니다. 0은 별도 smoke 폴더에서 대화상자 생성, 초기 컨트롤과 종료를 확인한 결과입니다. 실제 앱을 열어 글꼴·해상도, TLS, 라이선스 등록, 복제본 COPY와 중지·재개까지 별도 확인하세요. 실패 시 OS 빌드, EXE SHA-256, 팝업의 DLL·함수명만 기록합니다. 접속 비밀번호와 키는 기록하지 않습니다.

## 2026-12-26 검증 범위

![Windows 11에서 실행한 MFC 초기 화면](mfc.png)

- my-wsl-01 Windows 11 x64에서 MSVC Release 빌드, 시작과 종료, 격리 PostgreSQL 16.13 간 이관과 재개, 파일 왕복을 확인했습니다. DLL의 공개 함수는 dbmt_execute_v1 한 개입니다.
- macOS의 격리 PostgreSQL 9.3.25 → 16.15에서 동일한 C++ 엔진의 다섯 유형 COPY, 행 수, 중복 적재 차단, 중단 후 재개, v3 왕복과 손상 파일 거부, 트리거 동작을 확인했습니다.
- Server 2012 R2 실기, 현장 인증서, 실제 DBMT1 키 등록과 운영 DB 이관은 검증하지 않았습니다. DLL 목록만으로 구형 Windows의 모든 API 호환성을 확정할 수 없습니다. libpq 18.4 빌드의 Windows 대상 헤더는 0x0A00입니다. 앱 프로젝트는 0x0603과 하위 시스템 6.03을 지정합니다.
- 설치본과 ZIP을 만들려면 한국어 언어 파일을 포함한 Inno Setup 6을 설치하고 빌드 후 PowerShell에서 `.\package.ps1 C:\tools\dbmt-vcpkg`로 실행합니다.
