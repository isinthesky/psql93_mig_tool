use anyhow::{Context, Result, anyhow, ensure};
use ring::{
    hmac, pbkdf2,
    rand::{SecureRandom, SystemRandom},
};
use serde_json::{Value, json};
use std::num::NonZeroU32;
use unicode_normalization::UnicodeNormalization;

const DOMAIN: &[u8] = b"psql93-migration-archive/manifest/hmac-sha256/v1\0";

fn derive(auth: &Value, passphrase: &str) -> Result<hmac::Key> {
    ensure!(
        auth["scheme"] == "hmac-sha256" && auth["kdf"] == "pbkdf2-sha256",
        "인증된 v3 아카이브만 지원합니다."
    );
    let rounds = auth["iterations"]
        .as_u64()
        .filter(|n| (1_000..=10_000_000).contains(n))
        .and_then(|n| NonZeroU32::new(n as u32))
        .context("아카이브 키 반복 횟수가 잘못되었습니다.")?;
    let salt = hex::decode(auth["salt"].as_str().context("아카이브 salt 누락")?)?;
    ensure!(salt.len() >= 16, "아카이브 salt 길이가 짧습니다.");
    let mut key = [0; 32];
    pbkdf2::derive(
        pbkdf2::PBKDF2_HMAC_SHA256,
        rounds,
        &salt,
        passphrase.nfc().collect::<String>().as_bytes(),
        &mut key,
    );
    Ok(hmac::Key::new(hmac::HMAC_SHA256, &key))
}

fn key_check(key: &hmac::Key) -> String {
    hex::encode(&hmac::sign(key, b"psql93-migration-archive/key-check/v1").as_ref()[..16])
}

pub(super) fn create(passphrase: &str) -> Result<(Value, hmac::Key)> {
    let mut salt = [0; 16];
    SystemRandom::new()
        .fill(&mut salt)
        .map_err(|_| anyhow!("아카이브 salt 생성 실패"))?;
    let mut auth = json!({
        "scheme":"hmac-sha256","kdf":"pbkdf2-sha256","iterations":600_000,
        "salt":hex::encode(salt)
    });
    let key = derive(&auth, passphrase)?;
    auth["key_check"] = key_check(&key).into();
    Ok((auth, key))
}

fn canonical(doc: &Value) -> Result<Vec<u8>> {
    let mut body = doc.clone();
    body["auth"]
        .as_object_mut()
        .context("아카이브 인증 정보 누락")?
        .remove("mac");
    body.sort_all_objects();
    let mut bytes = DOMAIN.to_vec();
    serde_json::to_writer(&mut bytes, &body)?;
    Ok(bytes)
}

pub(super) fn verify(doc: &Value, passphrase: &str) -> Result<hmac::Key> {
    let key = derive(&doc["auth"], passphrase)?;
    let mac = hex::decode(
        doc["auth"]["mac"]
            .as_str()
            .context("아카이브 인증 코드 누락")?,
    )?;
    hmac::verify(&key, &canonical(doc)?, &mac)
        .map_err(|_| anyhow!("아카이브 암호가 다르거나 manifest가 변경되었습니다."))?;
    if let Some(check) = doc["auth"].get("key_check") {
        ensure!(
            *check == key_check(&key),
            "아카이브 키 확인값이 잘못되었습니다."
        );
    }
    Ok(key)
}

pub(super) fn sign(doc: &mut Value, key: &hmac::Key) -> Result<()> {
    doc["auth"]["mac"] = hex::encode(hmac::sign(key, &canonical(doc)?).as_ref()).into();
    Ok(())
}
