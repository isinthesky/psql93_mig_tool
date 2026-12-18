import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = {
    "aarch64-apple-darwin": "39c306985e1d67920c8445f50f88a96074284810bba1dcce01588666c403a360",
    "x86_64-pc-windows-msvc": "881a14904030abc388598d204cf140b7a6700da533724583ea520278360de56a",
}
APP = "db-migration-desktop"
CRATE = APP.replace("-", "_")
WINDOWS = os.name == "nt"
SUFFIX = ".exe" if WINDOWS else ""


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def toolchain(environment: dict[str, str]) -> tuple[str, Path]:
    rust = subprocess.check_output(["rustc", "-Vv"], env=environment, text=True)
    host = next(
        line.removeprefix("host: ")
        for line in rust.splitlines()
        if line.startswith("host: ")
    )
    require(
        host in MANIFESTS and "release: 1.100.0" in rust.splitlines(),
        "Rust 1.100.0 및 지원 호스트가 필요합니다.",
    )
    home = Path(environment["LYRA_HOME"]).resolve(strict=True)
    manifest = home / "MANIFEST.json"
    require(
        digest(manifest) == MANIFESTS[host], "Lyra 0.3.0 배포판이 일치하지 않습니다."
    )
    for entry in json.loads(manifest.read_bytes())["binaries"]:
        binary = home / "bin" / entry["name"]
        require(
            digest(binary) == entry["sha256"], f"Lyra 도구 해시 불일치 · {binary.name}"
        )
    llvm = Path(environment["LYRA_LLVM_BIN"]).resolve(strict=True)
    sdk = json.loads((llvm.parent / ".lyra-llvm-sdk.json").read_bytes())
    require(
        sdk["complete"] and sdk["identity"]["version"] == "23.1.6",
        "패치된 LLVM 23.1.6 SDK가 필요합니다.",
    )
    llc = "llc" + SUFFIX
    require(
        digest(llvm / llc) == sdk["outputs"][str(Path("bin") / llc)],
        "LLVM llc 해시 불일치",
    )
    return host, home / "bin" / ("lyra" + SUFFIX)


def statistics(output: str) -> dict[str, int]:
    constants = re.findall(r"Blinded (\d+) constant operand", output)
    functions = re.findall(r"Renamed (\d+) function", output)
    blocks = re.findall(r"Shuffled (\d+) block", output)
    require(
        len(constants) == len(functions) == len(blocks) == 1,
        "앱의 Lyra 변환 로그를 확인할 수 없습니다.",
    )
    require(
        int(constants[0]) > 0 and int(blocks[0]) > 0,
        "상수 또는 블록 변환이 적용되지 않았습니다.",
    )
    return {
        "constants": int(constants[0]),
        "blocks": int(blocks[0]),
        "renamed_functions": int(functions[0]),
    }


def transformations(work: Path) -> dict[str, int]:
    logs = list(work.glob(f".lyra-*/obf/{CRATE}.link-codegen.stdout"))
    require(
        len(logs) == 1,
        "앱 변환 기록이 없습니다. Windows에서는 DBMT_BUILD_ROOT 경로를 줄이세요.",
    )
    log = logs[0]
    linker = (log.parent / "lyra_linker.log").read_text(encoding="utf-8")
    require(
        f"{CRATE}.obf.o' (crate={CRATE})" in linker
        and "summary: replaced 1 object(s)" in linker,
        "앱에 변환한 오브젝트를 연결한 기록이 없습니다.",
    )
    return statistics(log.read_text(encoding="utf-8"))


def bundle(
    host: str, release: Path, environment: dict[str, str], work: Path, binary_hash: str
) -> tuple[Path, str]:
    if WINDOWS:
        cli = ["cargo", "tauri"]
    else:
        cli = [
            "npm",
            "exec",
            "--yes",
            "--package",
            "@tauri-apps/cli@2.13.1",
            "--",
            "tauri",
        ]
    kind = "nsis" if WINDOWS else "app"
    subprocess.run(
        [
            *cli,
            "bundle",
            "--target",
            host,
            "--bundles",
            kind,
            "--ci",
            "--no-binary-patching",
            "--no-sign",
        ],
        env=environment,
        cwd=ROOT,
        check=True,
    )
    if WINDOWS:
        (installer,) = (release / "bundle/nsis").glob("*-setup.exe")
        extractor = (
            environment.get("SEVEN_ZIP")
            or shutil.which("7z")
            or shutil.which("7z.exe", path=r"C:\Program Files\7-Zip")
        )
        require(bool(extractor), "설치본 검증에 7-Zip이 필요합니다.")
        extracted = work / "extracted"
        subprocess.run(
            [extractor, "x", str(installer), f"-o{extracted}", "-y"], check=True
        )
        (exe,) = extracted.rglob(APP + SUFFIX)
        require(digest(exe) == binary_hash, "설치본 실행 파일이 Lyra 출력과 다릅니다.")
        return installer, binary_hash
    (app,) = (release / "bundle/macos").glob("*.app")
    exe = app / "Contents/MacOS" / APP
    require(digest(exe) == binary_hash, "앱 실행 파일이 Lyra 출력과 다릅니다.")
    subprocess.run(
        ["codesign", "--force", "--sign", "-", "--timestamp=none", app], check=True
    )
    subprocess.run(["codesign", "--verify", "--strict", app], check=True)
    archive = work / "app.zip"
    subprocess.run(
        ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, archive],
        check=True,
    )
    return archive, digest(exe)


def publish(package: Path, report: dict, destination: Path) -> Path:
    destination.mkdir(exist_ok=True, parents=True)
    name = f"DBMigrationTool-Rust-{report['version']}-Lyra-{report['host']}"
    folder = destination / report["package_sha256"]
    with tempfile.TemporaryDirectory(dir=destination) as staging:
        ready = Path(staging) / "ready"
        ready.mkdir()
        artifact = ready / (name + package.suffix)
        shutil.copyfile(package, artifact)
        require(digest(artifact) == report["package_sha256"], "패키지 복사 검증 실패")
        metadata = artifact.with_suffix(".json")
        metadata.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        if folder.exists():
            require(
                digest(folder / artifact.name) == report["package_sha256"]
                and (folder / metadata.name).read_bytes() == metadata.read_bytes(),
                "기존 패키지 또는 검증 기록이 일치하지 않습니다.",
            )
        else:
            ready.rename(folder)
        return folder / artifact.name


def main() -> None:
    env = dict(
        os.environ, RUSTUP_TOOLCHAIN="1.100.0", CARGO_PROFILE_RELEASE_STRIP="symbols"
    )
    host, lyra = toolchain(env)
    lock = digest(ROOT / "Cargo.lock")
    version = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))[
        "package"
    ]["version"]
    parent = env.get("DBMT_BUILD_ROOT") or (Path.home() if WINDOWS else None)
    with tempfile.TemporaryDirectory(prefix="db", dir=parent) as folder:
        work = Path(folder).resolve()
        target = work / "p"
        env.update(
            TMP=str(work),
            TEMP=str(work),
            TMPDIR=str(work),
            CARGO_TARGET_DIR=str(target),
            CARGO_BUILD_BUILD_DIR=str(target),
        )
        subprocess.run(["cargo", "fetch", "--locked"], env=env, cwd=ROOT, check=True)
        env["CARGO_NET_OFFLINE"] = "true"
        output = work / ("protected" + SUFFIX)
        command = [
            lyra,
            "--keep-temps",
            "--project",
            ".",
            "--bin",
            APP,
            "--features",
            "tauri/custom-protocol",
            "--shuffle-blocks",
            "--constant-blind",
            "--opaque-symbols",
            "--output",
            output,
        ]
        subprocess.run(command, env=env, cwd=ROOT, check=True)
        stats = transformations(work)
        binary_hash = digest(output)
        release = target / host / "release"
        require(
            digest(release / (APP + SUFFIX)) == binary_hash,
            "보호 빌드 결과가 일치하지 않습니다.",
        )
        package, packaged_binary = bundle(host, release, env, work, binary_hash)
        require(digest(ROOT / "Cargo.lock") == lock, "의존성 잠금 파일이 변경됐습니다.")
        report = {
            "version": version,
            "host": host,
            "lyra": "0.3.0",
            "cargo_lock_sha256": lock,
            "lyra_output_sha256": binary_hash,
            "packaged_binary_sha256": packaged_binary,
            "package_sha256": digest(package),
            **stats,
        }
        print(publish(package, report, ROOT / "target/protected"))


if __name__ == "__main__":
    main()
