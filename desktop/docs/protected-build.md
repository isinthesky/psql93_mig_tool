# Rust 시험판 난독화 빌드

일반 빌드와 분리한 선택 작업이다. 앱의 Rust 실행 파일에 [Lyra v0.3.0](https://github.com/hakaioffsec/lyra/releases/tag/v0.3.0)을 적용한다. 정적 HTML·JavaScript, 번들 리소스, 외부 라이브러리 전체를 난독화하는 작업은 범위에서 제외했다. 라이선스의 서명 검증과 기기 바인딩은 기존 [license.rs](../src/license.rs)가 담당한다. 빌드에 고객 키나 서버 자격 증명이 필요하지 않다.

## 준비

1. 해당 호스트용 Lyra 0.3.0 배포 압축 파일을 공식 릴리스의 SHA-256과 대조한 뒤 압축을 푼다. `LYRA_HOME`은 `MANIFEST.json`이 있는 디렉터리다. 스크립트가 배포판별 매니페스트 해시와 그 안에 기록된 도구들의 해시를 검사한다.
2. [해당 버전의 준비 절차](https://github.com/hakaioffsec/lyra/blob/v0.3.0/README.md)에 따라 Rust 1.100.0과 전용 LLVM 23.1.6 SDK를 준비한다. 배포판의 `scripts/build_llvm.py`로 기존 LLVM과 분리된 디렉터리에 패치한 SDK를 만든다. `LYRA_LLVM_BIN`을 그 안의 `bin`으로 지정한다. SDK의 완료 여부·버전과 로컬 메타데이터에 기록된 `llc` 해시를 대조하므로 SDK의 출처는 별도로 확인한다.
3. 패키징에는 Python 3.11 이상과 호스트용 [Tauri 빌드 환경](../README.md#빌드)이 필요하다. macOS에서는 npm의 Tauri CLI 2.13.1, Windows에서는 cargo-tauri 2.12.3과 7-Zip으로 검증했다. 앱 실행 시 이 도구들은 필요 없다.

## 실행

`desktop/`에서 실행한다. 예시의 디렉터리는 실제 도구 경로로 바꾼다. 일반 빌드와 테스트는 기존대로 `make qa`를 쓴다.

### macOS Apple Silicon

```sh
export LYRA_HOME="$HOME/tools/lyra-v0.3.0-aarch64-apple-darwin"
export LYRA_LLVM_BIN="$HOME/tools/lyra-llvm-23.1.6/bin"
export SDKROOT="$(xcrun --sdk macosx --show-sdk-path)"
make package-protected
```

`make qa-protected`로 도구 설치 없이 패키징 검증 규칙을 테스트할 수 있다. Python 실행 경로는 `PYTHON=python3.13` 등으로 지정한다. LLVM이 외부 Z3에 의존하면 `llc --version`에서 해당 라이브러리를 찾는지 확인한다. 전용 LLVM 전체를 동적 라이브러리 검색 경로에 넣으면 rustc의 LLVM과 충돌할 수 있다.

### Windows x64

Visual Studio 2022의 x64 개발자 명령 프롬프트에서 실행한다. 7-Zip이 기본 위치나 PATH에 없으면 `SEVEN_ZIP`에 실행 파일 경로를 지정한다.

```bat
set "LYRA_HOME=%USERPROFILE%\tools\lyra-v0.3.0-x86_64-pc-windows-msvc"
set "LYRA_LLVM_BIN=%USERPROFILE%\tools\lyra-llvm-23.1.6\bin"
python -B -X utf8 -m unittest discover -s scripts -p test_build_protected.py
python -B -X utf8 scripts\build_protected.py
```

Cargo가 긴 명령행을 `@cargo-argfile`로 전달하면 이 버전의 Lyra가 대상 크레이트를 놓치고 일반 컴파일만 수행할 수 있다. 실제 앱에서 이 현상을 확인했다. Windows는 기본적으로 사용자 홈 바로 아래에 짧은 임시 경로를 만든다. 변환 기록이 없으면 `DBMT_BUILD_ROOT`를 쓰기 가능한 짧은 전용 디렉터리로 지정한 뒤 재실행한다.

## 패키지 승인 기준

- 임시 디렉터리 안에서 Cargo 출력과 Lyra의 중간 파일을 관리한다. `cargo fetch --locked` 후 Cargo는 오프라인으로 동작한다. 잠금 파일이 바뀌면 중단한다.
- `--shuffle-blocks`와 `--constant-blind` 양쪽의 변환 수가 양수여야 한다. 앱 전용 콜백 기록과 링커의 앱 오브젝트 교체 기록을 확인한다. `--opaque-symbols`도 요청하며 실제 함수명 변경 수를 기록한다. [인라인 어셈블리 관련 조건](https://github.com/hakaioffsec/lyra/blob/v0.3.0/src/obfuscator/opaque_symbols.rs#L253-L277) 때문에 이 앱의 양쪽 빌드에서 함수명 변경은 0건이었다. Cargo의 심볼 제거는 별도로 지정한다.
- `tauri bundle --no-binary-patching`으로 다시 컴파일하지 않고 묶는다. Windows는 설치본에서 추출한 EXE, macOS는 로컬 서명 전 앱의 실행 파일이 Lyra 출력과 같은지 대조한다. Mac은 서명한 뒤 `codesign --verify --strict`를 실행한다. 시험판은 Windows 배포 서명과 Apple Developer ID 서명·공증을 거치지 않았다.
- 성공 시 `target/protected/<패키지 SHA-256>/`에 패키지와 JSON을 함께 게시한다. `lyra_output_sha256`은 Lyra 출력, `packaged_binary_sha256`은 최종 실행 파일, `package_sha256`은 ZIP 또는 NSIS 파일에 해당한다. 검증 실패 시 일반 빌드로 대체하지 않는다. 변환 수와 해시는 빌드마다 달라질 수 있다.

수동 검증은 패키지를 추출해 실행하고 단기 키 등록 후 재시작 시 제한 해제 상태, 격리된 DB 간 복사와 작업 이력, 원본·대상의 정렬된 전체 행 해시를 확인한다. 시험 키는 재배포하지 않는다. 실제 적용 범위와 미검증 항목은 작업 기록에 남긴다. 도구와 SDK는 패키지에 포함하지 않는다. 배포 전 [Lyra 라이선스 예외](https://github.com/hakaioffsec/lyra/blob/v0.3.0/LICENSE-EXCEPTION.md)와 앱 의존성의 조건을 확인한다.
