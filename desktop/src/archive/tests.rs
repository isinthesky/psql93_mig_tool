use super::*;
use anyhow::bail;
use tempfile::{TempDir, tempdir};
use unicode_normalization::UnicodeNormalization;

const PHRASE: &str = "테스트용 아카이브";
const CSV: &[u8] = b"1,1704034800000,\"HELLO,\nNEXT\",0\n";
const PYTHON: &str = include_str!("python-v3.json");

fn python_archive() -> Result<TempDir> {
    let dir = tempdir()?;
    fs::create_dir(dir.path().join("partitions"))?;
    fs::write(dir.path().join("manifest.json"), PYTHON)?;
    fs::write(dir.path().join("partitions/point_history_240101.csv"), CSV)?;
    Ok(dir)
}

#[test]
fn python_windows_archive_imports_from_verified_copy() -> Result<()> {
    let dir = python_archive()?;
    let p = Partition::parse("point_history_240101")?;
    let mut archive = open(
        &dir.path().join("manifest.json"),
        &PHRASE.nfd().collect::<String>(),
        false,
    )?;
    assert_eq!(archive.list()?, vec![p]);
    assert_eq!(archive.rows(&p)?, 1);
    assert_eq!(archive.verify(&p, || Ok(()))?, 1);
    let (cols, rows, mut file) = archive.import(&p, || Ok(()))?;
    assert_eq!(cols[2].data_type, "character varying(32)");
    assert!(cols[2].nullable);
    assert!(!cols[0].nullable);
    assert_eq!(rows, 1);
    assert!(archive.export(&p, &cols, rows, CSV, || Ok(())).is_err());

    let mut modified = CSV.to_vec();
    modified[0] = b'2';
    fs::write(
        dir.path().join("partitions/point_history_240101.csv"),
        modified,
    )?;
    assert!(archive.import(&p, || Ok(())).is_err());
    assert!(archive.verify(&p, || Ok(())).is_err());
    let mut read = Vec::new();
    file.read_to_end(&mut read)?;
    assert_eq!(read, CSV);
    Ok(())
}

#[test]
fn signed_manifest_rejects_downgrade_tampering_and_unsafe_paths() -> Result<()> {
    let dir = python_archive()?;
    let path = dir.path().join("manifest.json");
    assert!(open(dir.path(), "", true).is_err());
    assert!(open(dir.path(), "잘못된 암호", false).is_err());
    for pointer in [
        "/version",
        "/auth",
        "/source/database",
        "/partitions/0/row_count",
    ] {
        let mut raw: Value = serde_json::from_str(PYTHON)?;
        *raw.pointer_mut(pointer).unwrap() = Value::Null;
        fs::write(&path, serde_json::to_vec(&raw)?)?;
        assert!(open(dir.path(), PHRASE, false).is_err());
        assert!(open(dir.path(), PHRASE, true).is_err());
    }
    let mut raw: Value = serde_json::from_str(PYTHON)?;
    let key = auth::verify(&raw, PHRASE)?;
    for path_value in [
        "../outside.csv",
        "/partitions/point_history_240101.csv",
        r"C:\outside.csv",
        "partitions/point_history_240102.csv",
    ] {
        raw["partitions"][0]["file_path"] = path_value.into();
        auth::sign(&mut raw, &key)?;
        fs::write(&path, serde_json::to_vec(&raw)?)?;
        assert!(open(dir.path(), PHRASE, false).is_err());
    }
    Ok(())
}

#[test]
fn short_reads_and_cancellation_never_publish_partial_data() -> Result<()> {
    let dir = python_archive()?;
    let mut writer = open(dir.path(), PHRASE, true)?;
    let first = Partition::parse("point_history_240101")?;
    let second = Partition::parse("point_history_240102")?;
    let (cols, ..) = writer.import(&first, || Ok(()))?;
    assert!(writer.import(&first, || bail!("cancelled")).is_err());
    assert!(writer.export(&second, &cols, 2, CSV, || Ok(())).is_err());
    assert!(
        writer
            .export(&second, &cols, 1, &CSV[..CSV.len() - 1], || Ok(()))
            .is_err()
    );
    struct Stopped;
    impl Read for Stopped {
        fn read(&mut self, _: &mut [u8]) -> std::io::Result<usize> {
            Err(std::io::Error::other("cancelled"))
        }
    }
    assert!(
        writer
            .export(&second, &cols, 1, CSV.chain(Stopped), || Ok(()))
            .is_err()
    );
    assert_eq!(
        fs::read_to_string(dir.path().join("manifest.json"))?,
        PYTHON
    );
    assert_eq!(fs::read_dir(dir.path().join("partitions"))?.count(), 1);
    assert_eq!(writer.list()?, vec![first]);

    let data = "1,1704121200000,\"글자\"\"따옴표,\n다음 줄\",0\n";
    let (left, right) = data.split_once("\"\"").unwrap();
    let left = format!("{left}\"");
    let right = format!("\"{right}");
    writer.export(
        &second,
        &cols,
        1,
        left.as_bytes().chain(right.as_bytes()),
        || Ok(()),
    )?;
    let reader = open(dir.path(), PHRASE, false)?;
    let (_, rows, mut file) = reader.import(&second, || Ok(()))?;
    let mut restored = String::new();
    file.read_to_string(&mut restored)?;
    assert_eq!(restored, data);
    assert_eq!(rows, 1);
    Ok(())
}

#[test]
fn stale_writer_and_unrelated_existing_files_are_never_overwritten() -> Result<()> {
    let dir = python_archive()?;
    let first = Partition::parse("point_history_240101")?;
    let second = Partition::parse("point_history_240102")?;
    let third = Partition::parse("point_history_240103")?;
    let mut writer = open(dir.path(), PHRASE, true)?;
    let mut other = open(dir.path(), PHRASE, true)?;
    let (cols, ..) = writer.import(&first, || Ok(()))?;
    let path = dir.path().join("partitions/point_history_240102.csv");
    fs::write(&path, b"orphan\n")?;
    assert!(writer.export(&second, &cols, 1, CSV, || Ok(())).is_err());
    assert_eq!(fs::read(&path)?, b"orphan\n");
    assert!(!dir.path().join("manifest.json.bak").exists());

    fs::write(&path, CSV)?;
    let lock = File::create(dir.path().join(".manifest.lock"))?;
    lock.try_lock()?;
    assert!(writer.export(&second, &cols, 1, CSV, || Ok(())).is_err());
    drop(lock);
    writer.export(&second, &cols, 1, CSV, || Ok(()))?;
    assert!(writer.export(&second, &cols, 1, CSV, || Ok(())).is_err());
    assert!(other.export(&third, &cols, 1, CSV, || Ok(())).is_err());
    assert!(
        !dir.path()
            .join("partitions/point_history_240103.csv")
            .exists()
    );
    assert_eq!(
        open(dir.path(), PHRASE, false)?.list()?,
        vec![first, second]
    );
    let backup: Value = serde_json::from_slice(&fs::read(dir.path().join("manifest.json.bak"))?)?;
    assert_eq!(backup, serde_json::from_str::<Value>(PYTHON)?);
    Ok(())
}

#[test]
fn new_archive_roundtrip_is_authenticated_and_accepts_empty_partition() -> Result<()> {
    let sample = python_archive()?;
    let p = Partition::parse("point_history_240101")?;
    let (cols, ..) = open(sample.path(), PHRASE, false)?.import(&p, || Ok(()))?;
    let dir = tempdir()?;
    open(dir.path(), PHRASE, true)?.export(&p, &cols, 0, std::io::empty(), || Ok(()))?;
    let raw = fs::read_to_string(dir.path().join("manifest.json"))?;
    assert!(!raw.contains(PHRASE));
    let doc: Value = serde_json::from_str(&raw)?;
    assert_eq!(doc["auth"]["iterations"], 600_000);
    assert_eq!(doc["revision"], 1);
    assert_eq!(doc["partitions"][0]["entry_version"], 1);
    let reader = open(dir.path(), PHRASE, false)?;
    let (loaded, rows, file) = reader.import(&p, || Ok(()))?;
    assert_eq!(loaded, cols);
    assert_eq!(rows, 0);
    assert_eq!(file.metadata()?.len(), 0);
    Ok(())
}

#[cfg(unix)]
#[test]
fn symlinks_cannot_redirect_partition_reads_or_writes() -> Result<()> {
    use std::os::unix::fs::symlink;
    let dir = python_archive()?;
    let outside = tempdir()?;
    let csv = dir.path().join("partitions/point_history_240101.csv");
    let dest = outside.path().join("outside.csv");
    fs::rename(&csv, &dest)?;
    symlink(&dest, &csv)?;
    let archive = open(dir.path(), PHRASE, false)?;
    let p = Partition::parse("point_history_240101")?;
    assert!(archive.import(&p, || Ok(())).is_err());
    fs::remove_file(csv)?;
    fs::remove_dir(dir.path().join("partitions"))?;
    symlink(outside.path(), dir.path().join("partitions"))?;
    assert!(open(dir.path(), PHRASE, true).is_err());
    Ok(())
}

#[test]
fn cancellation_before_manifest_publication_allows_verified_retry() -> Result<()> {
    let dir = python_archive()?;
    let first = Partition::parse("point_history_240101")?;
    let second = Partition::parse("point_history_240102")?;
    let mut writer = open(dir.path(), PHRASE, true)?;
    let (cols, ..) = writer.import(&first, || Ok(()))?;
    let path = dir.path().join("partitions/point_history_240102.csv");
    let result = writer.export(&second, &cols, 1, CSV, || {
        ensure!(!path.exists(), "cancelled");
        Ok(())
    });
    assert!(result.is_err());
    assert_eq!(open(dir.path(), PHRASE, false)?.list()?, vec![first]);
    let mut retry = open(dir.path(), PHRASE, true)?;
    retry.export(&second, &cols, 1, CSV, || Ok(()))?;
    assert_eq!(
        open(dir.path(), PHRASE, false)?.verify(&second, || Ok(()))?,
        1
    );
    Ok(())
}
