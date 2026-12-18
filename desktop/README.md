# DB Migration Tool Rust

PostgreSQL 일별·월별 테이블을 옮기는 Windows 및 macOS용 Tauri 2 앱입니다. [구조 검토와 기존 앱 차이](docs/transition.md)를 확인한 후 복제한 테스트 DB에서 먼저 검증하세요.

### Windows 2.0.1 설치

LGeTech 라이선스 콘솔의 [프로그램 다운로드](https://license.lgetech.co.kr/lgetech-license/admin/downloads)에서 **DB Migration Tool 2.0.1**을 받습니다. 설치 파일의 SHA-256을 콘솔과 대조하세요. 설치 후 **DB Migration Tool Rust**를 열고 우측 상단 **라이선스**에서 DBMT1 키를 등록합니다.

1.x와 별도로 설치되며 기존 프로필, 라이선스 등록 상태, 이력을 자동으로 가져오지 않습니다. 이전 작업은 시작한 버전에서 완료하세요. 두 앱에서 같은 대상에 동시에 쓰지 마세요.

![연결 설정 화면 예시. 제한 모드에서는 연결 테스트와 탐색, 기존 작업 재개가 가능합니다.](docs/setup.png)

## 개발 실행

저장소의 `desktop/`에서 실행합니다. Rust 2024 edition을 사용합니다. Windows 빌드에는 MSVC 빌드 도구와 WebView2, macOS에는 Xcode 명령줄 도구와 시스템 WebKit이 필요합니다. 앱은 정적 화면을 바이너리에 포함합니다. Python, Qt, Node 서버, PostgreSQL 클라이언트 도구를 설치하지 않고 실행할 수 있습니다. 빌드에는 저장소에 있는 기존 앱 아이콘, 테스트에는 공용 DBMT1 벡터가 필요합니다.

```sh
cargo run --locked
```

## 사용 순서

1. 우측 상단에서 발급받은 DBMT1 키를 등록합니다. 라이선스가 없거나 검증에 실패해도 연결 테스트, 탐색과 Rust판에서 중단된 작업 재개는 가능합니다.
2. 프로필 이름과 이관 방식을 선택하고 DB 주소, 포트, DB 이름과 사용자를 입력합니다. TLS는 기본으로 켜져 있으며 운영체제가 신뢰하는 인증서와 호스트명을 확인합니다. 끄면 평문으로 연결합니다. 프로필은 선택적으로 저장할 수 있습니다.
3. 파일 방식은 폴더와 아카이브 암호가 필요합니다. 인증된 v3만 허용합니다. 암호는 변조 검사용입니다. CSV와 manifest는 평문이므로 폴더와 이동 매체의 열람 권한을 제한하세요. 가져올 때는 가장 큰 파티션 파일 크기 이상의 임시 공간을 확보하세요.
4. 날짜와 테이블 유형을 정해 **파티션 찾기**를 누릅니다. 월별 유형은 기간과 겹치는 달 전체를 포함합니다. DB에서는 정확한 행 수를 세므로 탐색 시간이 길어질 수 있습니다. 파일은 인증된 목록의 행 수를 표시하고 실행할 때 파일을 검증합니다.
5. 검색된 파티션은 기본으로 모두 선택됩니다. 실행 전 목록, 원본과 대상을 확인하세요. 빈 대상 또는 신규 파티션에만 적재합니다. 이미 행이 있거나 아카이브 항목이 존재하면 해당 작업을 멈춥니다. 자동 삭제나 덮어쓰기는 없습니다.
6. **중지** 후 **작업 이력**에서 미완료 작업을 선택해 재개합니다. 프로필을 고쳐도 기존 이력의 주소와 계획은 유지됩니다. 비밀번호와 파일 암호는 매번 다시 입력합니다. 완료한 파티션은 행 수를 재확인하고 나머지를 파티션 처음부터 처리합니다.

대상 커밋 직후 로컬 이력 저장 전에 비정상 종료되면 대상에 이미 데이터가 있을 수 있습니다. 재개가 충돌로 멈추면 이력의 마지막 완료 파티션과 대상 데이터를 대조하고, 검증된 항목을 제외한 새 계획을 수립하세요. 같은 행 수만으로 값이 동일하다고 판단할 수 없습니다.

## 빌드

Tauri CLI 2를 사용합니다. 아래는 각각의 OS에서 실행합니다. 기존 앱의 버전이나 설치 경로를 변경하지 않습니다.

```sh
# Windows x64
cargo tauri build --bundles nsis -- --locked
# macOS
make package-mac
```

결과는 `target/release/bundle/nsis/`와 `target/release/bundle/macos/`에 생성됩니다. macOS는 로컬 검증용 ad hoc 서명만 합니다. Windows 배포 서명과 macOS 공증은 적용하지 않았습니다.

Lyra를 적용할 때는 [난독화 빌드와 검증](docs/protected-build.md)에 따라 별도로 `make package-protected`를 실행합니다. 변환된 코드가 앱에 연결됐는지 확인하고 패키지와 SHA-256 검증 기록을 `target/protected/`에 함께 저장합니다.

## 검증

`make qa`로 포맷, Clippy, 기본 테스트, 빌드를 실행합니다. PostgreSQL 통합 테스트 네 건은 일반 테스트에서 제외하므로 별도로 실행합니다. 스크립트가 루프백에 일회용 클러스터 두 개를 생성하고 종료 시 정리합니다. 실DB 접속 정보가 필요 없습니다.

```sh
# macOS, 기본값은 pg_config --bindir
make qa
make qa-db
# 별도로 설치한 9.3 원본과 16 대상 예시
PG_SOURCE_BIN=/path/to/9.3/bin PG_TARGET_BIN=/path/to/16/bin make qa-db

# UI 모의 IPC 테스트 (Node 20 이상)
cd tests-ui
npm ci
npx playwright install chromium webkit
cd ..
make qa-ui
```

```powershell
# Windows PowerShell
cargo fmt --check
cargo clippy --release --locked --all-targets -- -D warnings
cargo test --release --locked
.\scripts\test-postgres.ps1
```

Windows 검증 스크립트의 기본 경로는 `C:\Program Files\PostgreSQL\16\bin`입니다. 필요하면 `-PostgresBin`으로 변경합니다.

현장 검증용 기능은 기본 빌드에서 제외합니다. 별도 실행 조건과 결과는 [NAS 이관 검증](docs/nas-verification.md)에 기록했습니다.
