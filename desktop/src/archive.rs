mod auth;
mod manifest;

use crate::{
    domain::Partition,
    schema::{self, Column},
};
use anyhow::{Context, Result, ensure};
use manifest::Manifest;
use memchr::memchr2_iter;
use ring::digest::{self, SHA256};
use serde::Deserialize;
use serde_json::Value;
use std::{
    fs::{self, File, OpenOptions},
    io::{ErrorKind, Read, Seek, Write},
    path::{Path, PathBuf},
};
use tempfile::NamedTempFile;

const MAX_MANIFEST: u64 = 64 * 1024 * 1024;

pub struct Archive {
    dir: PathBuf,
    manifest: Manifest,
}

#[derive(Deserialize, PartialEq)]
struct Fingerprint {
    row_count: u64,
    bytes_written: u64,
    checksum_sha256: String,
}

fn copy_csv(
    mut reader: impl Read,
    mut writer: impl Write,
    mut check: impl FnMut() -> Result<()>,
) -> Result<Fingerprint> {
    let mut digest = digest::Context::new(&SHA256);
    let mut buf = vec![0; 256 * 1024];
    let (mut rows, mut bytes) = (0, 0);
    let (mut quoted, mut terminated) = (false, true);
    loop {
        check()?;
        let len = reader.read(&mut buf)?;
        if len == 0 {
            break;
        }
        let chunk = &buf[..len];
        for i in memchr2_iter(b'"', b'\n', chunk) {
            if chunk[i] == b'"' {
                quoted = !quoted;
            } else if !quoted {
                rows += 1;
            }
        }
        terminated = chunk.last() == Some(&b'\n');
        writer.write_all(chunk)?;
        digest.update(chunk);
        bytes += len as u64;
    }
    ensure!(
        !quoted && terminated,
        "COPY CSV가 완전한 행으로 끝나지 않았습니다."
    );
    Ok(Fingerprint {
        row_count: rows,
        bytes_written: bytes,
        checksum_sha256: hex::encode(digest.finish()),
    })
}

fn regular_file(path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(meta) => {
            ensure!(
                meta.is_file(),
                "아카이브에 일반 파일이 아닌 항목이 있습니다."
            );
            Ok(true)
        }
        Err(err) if err.kind() == ErrorKind::NotFound => Ok(false),
        Err(err) => Err(err.into()),
    }
}

fn read_manifest(dir: &Path) -> Result<Option<Value>> {
    let path = dir.join("manifest.json");
    if !regular_file(&path)? {
        ensure!(
            !regular_file(&dir.join("manifest.json.bak"))?,
            "manifest.json이 없습니다. 백업 복구가 필요합니다."
        );
        return Ok(None);
    }
    let mut bytes = Vec::new();
    File::open(path)?
        .take(MAX_MANIFEST + 1)
        .read_to_end(&mut bytes)?;
    ensure!(
        bytes.len() as u64 <= MAX_MANIFEST,
        "아카이브 목록 크기가 제한을 초과했습니다."
    );
    Ok(Some(serde_json::from_slice(&bytes)?))
}

fn data_dir(dir: &Path, create: bool) -> Result<PathBuf> {
    let data = dir.join("partitions");
    if create && !data.try_exists()? {
        fs::create_dir_all(&data)?;
    }
    ensure!(
        fs::symlink_metadata(&data)?.is_dir() && data.canonicalize()? == data,
        "파티션 폴더에 링크를 사용할 수 없습니다."
    );
    Ok(data)
}

fn sync_dir(_dir: &Path) -> Result<()> {
    #[cfg(unix)]
    File::open(_dir)?.sync_all()?;
    Ok(())
}

fn save_manifest(dir: &Path, name: &str, value: &Value) -> Result<()> {
    let mut temp = NamedTempFile::new_in(dir)?;
    serde_json::to_writer(&mut temp, value)?;
    ensure!(
        temp.as_file().metadata()?.len() <= MAX_MANIFEST,
        "아카이브 목록 크기가 제한을 초과했습니다."
    );
    temp.as_file().sync_all()?;
    temp.persist(dir.join(name))?;
    sync_dir(dir)
}

pub fn open(path: &Path, passphrase: &str, export: bool) -> Result<Archive> {
    ensure!(!passphrase.trim().is_empty(), "아카이브 암호를 입력하세요.");
    ensure!(path.is_absolute(), "아카이브 절대 경로가 필요합니다.");
    let dir = if path.ends_with("manifest.json") {
        path.parent().context("아카이브 폴더가 없습니다.")?
    } else {
        path
    };
    if export {
        fs::create_dir_all(dir)?;
    }
    let dir = dir.canonicalize()?;
    let manifest = match read_manifest(&dir)? {
        Some(raw) => Manifest::load(raw, passphrase, export)?,
        None => {
            ensure!(export, "manifest.json 파일이 없습니다.");
            Manifest::new(passphrase)?
        }
    };
    data_dir(&dir, export)?;
    Ok(Archive { dir, manifest })
}

impl Archive {
    pub fn identity(&self) -> Result<String> {
        let mac = self.manifest.raw["auth"]["mac"]
            .as_str()
            .context("아카이브 인증 정보가 없습니다.")?;
        Ok(hex::encode(digest::digest(&SHA256, mac.as_bytes())))
    }

    pub fn list(&self) -> Result<Vec<Partition>> {
        self.manifest
            .entries
            .keys()
            .map(|name| Partition::parse(name))
            .collect()
    }

    fn fingerprint(&self, p: &Partition) -> Result<&Fingerprint> {
        self.manifest
            .entries
            .get(&p.name())
            .context("아카이브에 파티션이 없습니다.")
    }

    pub fn rows(&self, p: &Partition) -> Result<u64> {
        Ok(self.fingerprint(p)?.row_count)
    }

    fn verify_into(
        &self,
        p: &Partition,
        writer: impl Write,
        check: impl FnMut() -> Result<()>,
    ) -> Result<(Vec<Column>, u64)> {
        let expected = self.fingerprint(p)?;
        let columns = self.manifest.columns(p)?;
        let path = data_dir(&self.dir, false)?.join(format!("{}.csv", p.name()));
        ensure!(regular_file(&path)?, "파티션 파일이 없습니다.");
        let file = File::open(path)?;
        ensure!(
            file.metadata()?.len() == expected.bytes_written,
            "파티션 파일 크기 불일치"
        );
        let actual = copy_csv(file, writer, check)?;
        ensure!(actual == *expected, "파티션 파일 행 수 또는 SHA-256 불일치");
        Ok((columns, actual.row_count))
    }

    pub fn verify(&self, p: &Partition, check: impl FnMut() -> Result<()>) -> Result<u64> {
        let (_, rows) = self.verify_into(p, std::io::sink(), check)?;
        Ok(rows)
    }

    pub fn import(
        &self,
        p: &Partition,
        check: impl FnMut() -> Result<()>,
    ) -> Result<(Vec<Column>, u64, File)> {
        let mut verified = tempfile::tempfile()?;
        let (columns, rows) = self.verify_into(p, &mut verified, check)?;
        verified.rewind()?;
        Ok((columns, rows, verified))
    }

    pub fn export(
        &mut self,
        p: &Partition,
        columns: &[Column],
        rows: u64,
        reader: impl Read,
        mut check: impl FnMut() -> Result<()>,
    ) -> Result<()> {
        ensure!(self.manifest.writer.is_some(), "읽기 전용 아카이브입니다.");
        let name = p.name();
        ensure!(
            !self.manifest.entries.contains_key(&name),
            "기존 파티션은 덮어쓸 수 없습니다: {name}"
        );
        schema::validate(p.kind, columns)?;

        let folder = data_dir(&self.dir, false)?;
        let mut temp = NamedTempFile::new_in(&folder)?;
        let data = copy_csv(reader, &mut temp, &mut check)?;
        ensure!(data.row_count == rows, "COPY 행 수 불일치: {name}");
        temp.as_file().sync_all()?;
        let next = self.manifest.append(p, columns, &data)?;

        let lock_path = self.dir.join(".manifest.lock");
        regular_file(&lock_path)?;
        let lock = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(lock_path)?;
        lock.try_lock()
            .context("다른 작업이 아카이브를 저장 중입니다.")?;
        let current = read_manifest(&self.dir)?;
        let previous = self.manifest.raw["auth"]
            .get("mac")
            .map(|_| &self.manifest.raw);
        ensure!(
            current.as_ref() == previous,
            "다른 작업이 아카이브를 변경했습니다. 다시 열어 주세요."
        );
        let dest = data_dir(&self.dir, false)?.join(format!("{name}.csv"));
        let reuse = regular_file(&dest)?;
        if reuse {
            let orphan = copy_csv(File::open(&dest)?, std::io::sink(), &mut check)?;
            ensure!(orphan == data, "이미 다른 파일이 있습니다: {name}");
        }
        check()?;
        if let Some(raw) = previous {
            regular_file(&self.dir.join("manifest.json.bak"))?;
            save_manifest(&self.dir, "manifest.json.bak", raw)?;
        }
        if !reuse {
            check()?;
            temp.persist_noclobber(dest)?;
            sync_dir(&folder)?;
        }
        check()?;
        save_manifest(&self.dir, "manifest.json", &next)?;
        self.manifest.raw = next;
        self.manifest.entries.insert(name, data);
        Ok(())
    }
}

#[cfg(test)]
mod tests;
