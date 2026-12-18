use std::fs;
use std::io::ErrorKind;
use std::path::PathBuf;

use anyhow::{Context, Result, anyhow, ensure};
use chrono::{DateTime, FixedOffset, Local, NaiveDate, Utc};
use data_encoding::BASE32_NOPAD;
use ring::signature::{ED25519, UnparsedPublicKey};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tempfile::NamedTempFile;

const PUBLIC_KEY: &str = "NIVHG532XSXX7YERKROEOP3SKSP5VNODHIJ7URFKQ43Y747KR5DQ";

#[derive(Clone, Serialize)]
pub struct License {
    pub status: String,
    pub message: String,
    pub restricted: bool,
    pub expires: Option<String>,
    pub machine_id: String,
}

impl License {
    fn new(machine: &str, status: &str, message: &str, expires: Option<NaiveDate>) -> Self {
        Self {
            status: status.to_owned(),
            message: message.to_owned(),
            restricted: !matches!(status, "valid" | "expiring"),
            expires: expires.map(|date| date.to_string()),
            machine_id: machine.to_owned(),
        }
    }

    fn dated(machine: &str, today: NaiveDate, expires: NaiveDate) -> Self {
        let (status, message) = match (expires - today).num_days() {
            ..0 => ("expired", "라이선스가 만료되었습니다."),
            0 => ("expiring", "라이선스가 오늘 만료됩니다."),
            1..=30 => ("expiring", "라이선스 만료일까지 30일 이내입니다."),
            _ => ("valid", "라이선스가 유효합니다."),
        };
        Self::new(machine, status, message, Some(expires))
    }

    fn failed() -> Self {
        Self::new(
            "",
            "check_failed",
            "라이선스 정보를 확인할 수 없습니다.",
            None,
        )
    }
}

#[derive(Deserialize, Serialize)]
struct Payload {
    v: u8,
    cust: String,
    iss: NaiveDate,
    exp: NaiveDate,
    lic: String,
}

fn verify(key: &str, public_key: &str) -> Result<Payload> {
    ensure!(key.len() <= 16 * 1024, "라이선스가 너무 깁니다.");
    let normalized: String = key
        .chars()
        .filter(|c| c.is_alphanumeric())
        .map(|c| c.to_ascii_uppercase())
        .collect();
    let body = normalized
        .strip_prefix("DBMT1")
        .context("라이선스 형식 오류")?;
    let sig_len = BASE32_NOPAD.encode_len(64);
    ensure!(
        body.is_ascii() && body.len() > sig_len,
        "라이선스 길이 또는 문자 오류"
    );
    let (payload, signature) = body.split_at(body.len() - sig_len);
    let raw = BASE32_NOPAD.decode(payload.as_bytes())?;
    let signature = BASE32_NOPAD.decode(signature.as_bytes())?;
    let public = BASE32_NOPAD.decode(public_key.as_bytes())?;
    UnparsedPublicKey::new(&ED25519, public)
        .verify(&raw, &signature)
        .map_err(|_| anyhow!("라이선스 서명 오류"))?;
    let payload: Payload = serde_json::from_slice(&raw)?;
    ensure!(payload.v == 1, "지원하지 않는 라이선스 버전");
    Ok(payload)
}

#[derive(Serialize, Deserialize)]
struct Activation {
    key: String,
    machine: String,
    last_seen: DateTime<Utc>,
}

struct Store<'a> {
    directory: PathBuf,
    machine: String,
    public_key: &'a str,
}

impl Store<'_> {
    fn read(&self) -> Result<Option<Activation>> {
        match fs::read(self.directory.join("activation.json")) {
            Ok(bytes) => serde_json::from_slice(&bytes)
                .map(Some)
                .map_err(|_| anyhow!("라이선스 저장 파일이 손상되었습니다.")),
            Err(e) if e.kind() == ErrorKind::NotFound => Ok(None),
            Err(e) => Err(e.into()),
        }
    }

    fn save(&self, activation: &Activation) -> Result<()> {
        fs::create_dir_all(&self.directory)?;
        let mut file = NamedTempFile::new_in(&self.directory)?;
        serde_json::to_writer(&mut file, activation)?;
        file.as_file().sync_all()?;
        file.persist(self.directory.join("activation.json"))?;
        Ok(())
    }

    fn inspect(&self, now: DateTime<FixedOffset>) -> Result<License> {
        let Some(mut record) = self.read()? else {
            return Ok(License::new(
                &self.machine,
                "missing",
                "라이선스가 등록되지 않았습니다.",
                None,
            ));
        };
        let Ok(payload) = verify(&record.key, self.public_key) else {
            return Ok(License::new(
                &self.machine,
                "invalid",
                "라이선스 키가 올바르지 않습니다.",
                None,
            ));
        };
        if record.machine != self.machine {
            return Ok(License::new(
                &self.machine,
                "wrong_machine",
                "다른 PC에서 활성화된 라이선스입니다.",
                Some(payload.exp),
            ));
        }
        if now < record.last_seen {
            return Ok(License::new(
                &self.machine,
                "expired",
                "시스템 시각을 확인해 주세요.",
                Some(payload.exp),
            ));
        }
        record.last_seen = now.to_utc();
        self.save(&record)?;
        Ok(License::dated(&self.machine, now.date_naive(), payload.exp))
    }

    fn register(&self, key: &str, now: DateTime<FixedOffset>) -> Result<License> {
        let payload = verify(key, self.public_key)
            .map_err(|_| anyhow!("라이선스 키 형식이나 서명을 확인해 주세요."))?;
        let license = License::dated(&self.machine, now.date_naive(), payload.exp);
        ensure!(!license.restricted, "만료된 라이선스는 등록할 수 없습니다.");
        if let Some(current) = self.read()? {
            ensure!(now >= current.last_seen, "시스템 시각을 확인해 주세요.");
        }
        self.save(&Activation {
            key: key.trim().to_owned(),
            machine: self.machine.clone(),
            last_seen: now.to_utc(),
        })?;
        Ok(license)
    }
}

fn local_store() -> Result<Store<'static>> {
    let material = machine_material()?;
    ensure!(!material.is_empty(), "PC 식별자가 없습니다.");
    Ok(Store {
        directory: dirs::data_dir()
            .context("사용자 데이터 경로 오류")?
            .join("DBMigrationTool-Rust"),
        machine: hex::encode(&Sha256::digest(material.as_bytes())[..8]),
        public_key: PUBLIC_KEY,
    })
}

fn check_at(store: Result<Store>, now: DateTime<FixedOffset>) -> License {
    store
        .and_then(|store| store.inspect(now))
        .unwrap_or_else(|_| License::failed())
}

pub fn check() -> License {
    check_at(local_store(), Local::now().fixed_offset())
}

pub fn register(key: &str) -> Result<License> {
    local_store()
        .context("이 PC의 라이선스 저장소를 열 수 없습니다.")?
        .register(key, Local::now().fixed_offset())
}

#[cfg(windows)]
fn machine_material() -> Result<String> {
    use std::ptr::null_mut;
    use windows_sys::Win32::Storage::FileSystem::GetVolumeInformationW;
    use windows_sys::core::w;
    use winreg::{
        RegKey,
        enums::{HKEY_LOCAL_MACHINE, KEY_READ, KEY_WOW64_64KEY},
    };

    let guid: String = RegKey::predef(HKEY_LOCAL_MACHINE)
        .open_subkey_with_flags(
            r"SOFTWARE\Microsoft\Cryptography",
            KEY_READ | KEY_WOW64_64KEY,
        )?
        .get_value("MachineGuid")?;
    ensure!(!guid.is_empty(), "PC 식별자 오류");
    let mut serial = 0;
    let ok = unsafe {
        GetVolumeInformationW(
            w!("C:\\"),
            null_mut(),
            0,
            &mut serial,
            null_mut(),
            null_mut(),
            null_mut(),
            0,
        )
    };
    ensure!(ok != 0, "시스템 볼륨 식별자 오류");
    Ok(format!("{guid}|{serial}"))
}

#[cfg(target_os = "macos")]
fn machine_material() -> Result<String> {
    let output = std::process::Command::new("/usr/sbin/ioreg")
        .args(["-rd1", "-c", "IOPlatformExpertDevice"])
        .output()?;
    ensure!(output.status.success(), "PC 식별자 조회 실패");
    let text = std::str::from_utf8(&output.stdout)?;
    let uuid = text
        .lines()
        .find_map(|line| line.split_once("\"IOPlatformUUID\" = \""))
        .and_then(|(_, id)| id.strip_suffix('"'))
        .context("PC 식별자 없음")?;
    Ok(uuid.to_owned())
}

#[cfg(not(any(windows, target_os = "macos")))]
fn machine_material() -> Result<String> {
    Ok(fs::read_to_string("/etc/machine-id")?.trim().to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;
    use tempfile::tempdir;

    const VECTORS: &str =
        include_str!("../../db_migration_tool/tests/licensing/fixtures/dbmt1_vectors.json");

    fn vectors() -> Value {
        serde_json::from_str(VECTORS).unwrap()
    }

    fn test_store<'a>(directory: &std::path::Path, vectors: &'a Value) -> Store<'a> {
        Store {
            directory: directory.to_owned(),
            machine: "pc-a".to_owned(),
            public_key: vectors["public_key_b32"].as_str().unwrap(),
        }
    }

    fn time(date: &str) -> DateTime<FixedOffset> {
        format!("{date}T00:00:00+09:00").parse().unwrap()
    }

    #[test]
    fn issuer_vectors_match_and_test_signatures_never_work_in_production() {
        let vectors = vectors();
        let issuer = vectors["public_key_b32"].as_str().unwrap();
        let valid = vectors["valid"].as_array().unwrap();
        for case in valid {
            let key = case["key"].as_str().unwrap();
            let payload = verify(key, issuer).unwrap();
            assert_eq!(serde_json::to_value(payload).unwrap(), case["expected"]);
            assert!(verify(key, PUBLIC_KEY).is_err());
        }
        for case in vectors["accepted_variants"].as_array().unwrap() {
            let original = valid.iter().find(|v| v["name"] == case["of"]).unwrap();
            let payload = verify(case["key"].as_str().unwrap(), issuer).unwrap();
            assert_eq!(serde_json::to_value(payload).unwrap(), original["expected"]);
        }
        for case in vectors["rejected"].as_array().unwrap() {
            assert!(
                verify(case["key"].as_str().unwrap(), issuer).is_err(),
                "{}",
                case["name"]
            );
        }
    }

    #[test]
    fn invalid_renewal_preserves_the_current_key_through_its_last_local_day() {
        let tmp = tempdir().unwrap();
        let vectors = vectors();
        let store = test_store(tmp.path(), &vectors);
        let key = vectors["valid"][0]["key"].as_str().unwrap();
        let today = time("2026-11-30");
        let missing = store.inspect(today).unwrap();
        assert_eq!(missing.status, "missing");
        assert!(missing.restricted);
        let valid = store.register(key, today).unwrap();
        assert_eq!(valid.status, "valid");
        assert!(!valid.restricted);
        assert!(!serde_json::to_string(&valid).unwrap().contains(key));
        assert!(store.register("잘못된 키", today).is_err());
        assert!(
            store
                .register(vectors["valid"][2]["key"].as_str().unwrap(), today)
                .is_err()
        );
        let restored = test_store(tmp.path(), &vectors);
        let soon = restored.inspect(time("2026-12-01")).unwrap();
        assert_eq!(soon.status, "expiring");
        assert_eq!(soon.expires.as_deref(), Some("2026-12-31"));
        assert!(!restored.inspect(time("2026-12-31")).unwrap().restricted);
        let expired = restored.inspect(time("2027-01-01")).unwrap();
        assert_eq!(expired.status, "expired");
        assert!(expired.restricted);
    }

    #[test]
    fn copied_activation_and_repeated_clock_rollback_remain_restricted() {
        let tmp = tempdir().unwrap();
        let vectors = vectors();
        let mut store = test_store(tmp.path(), &vectors);
        let key = vectors["valid"][0]["key"].as_str().unwrap();
        let today = time("2026-09-01");
        let past = time("2026-08-30");
        store.register(key, today).unwrap();
        for _ in 0..2 {
            assert!(store.inspect(past).unwrap().restricted);
            assert!(store.register(key, past).is_err());
        }
        assert!(!store.inspect(today).unwrap().restricted);
        store.machine = "pc-b".into();
        let copied = store.inspect(time("2027-01-01")).unwrap();
        assert_eq!(copied.status, "wrong_machine");
        assert!(copied.restricted);
        assert!(!store.register(key, today).unwrap().restricted);
        assert_eq!(store.inspect(today).unwrap().machine_id, "pc-b");
    }

    #[test]
    fn corrupt_activation_and_io_failures_leave_recovery_available_only() {
        let tmp = tempdir().unwrap();
        let vectors = vectors();
        let path = tmp.path().join("activation.json");
        let now = time("2026-08-01");
        let check = || check_at(Ok(test_store(tmp.path(), &vectors)), now);
        fs::write(
            &path,
            r#"{"key":"DBMT1-INVALID","machine":"other","last_seen":"2026-09-01T00:00:00Z"}"#,
        )
        .unwrap();
        assert_eq!(check().status, "invalid");
        assert!(check().restricted);
        fs::write(&path, "bad json").unwrap();
        assert!(check().restricted);
        fs::remove_file(&path).unwrap();
        fs::create_dir(path).unwrap();
        assert_eq!(check().status, "check_failed");
        assert!(check().restricted);
        assert!(check_at(Err(anyhow!("PC 식별자 오류")), now).restricted);
    }
}
