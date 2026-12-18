use super::{Fingerprint, auth};
use crate::{
    domain::{Kind, Partition},
    schema::{self, Column},
};
use anyhow::{Context, Result, bail, ensure};
use chrono::Local;
use ring::hmac;
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::BTreeMap;

const FORMAT: &str = "psql93-migration-archive";

pub(super) struct Manifest {
    pub raw: Value,
    pub entries: BTreeMap<String, Fingerprint>,
    pub writer: Option<hmac::Key>,
}

fn timestamp() -> String {
    Local::now()
        .naive_local()
        .format("%Y-%m-%dT%H:%M:%S%.6f")
        .to_string()
}

#[derive(Deserialize)]
struct ArchiveColumn {
    name: String,
    data_type: String,
    is_nullable: String,
    character_maximum_length: Option<u32>,
}

impl ArchiveColumn {
    fn decode(self) -> Result<Column> {
        let nullable = match self.is_nullable.as_str() {
            "YES" => true,
            "NO" => false,
            _ => bail!("잘못된 컬럼 NULL 허용 값입니다."),
        };
        let data_type = match self.character_maximum_length {
            None => self.data_type,
            Some(n) if matches!(self.data_type.as_str(), "character" | "character varying") => {
                format!("{}({n})", self.data_type)
            }
            Some(_) => bail!("문자열 이외 컬럼에 길이가 지정되었습니다."),
        };
        Ok(Column {
            name: self.name,
            data_type,
            nullable,
        })
    }
}

fn encode_column(col: &Column) -> Result<Value> {
    let (data_type, length) = if let Some((base, size)) = col.data_type.split_once('(') {
        ensure!(
            matches!(base, "character" | "character varying"),
            "v3에서 지원하지 않는 컬럼 타입입니다."
        );
        (
            base,
            Some(
                size.strip_suffix(')')
                    .context("컬럼 길이 형식 오류")?
                    .parse::<u32>()?,
            ),
        )
    } else {
        (col.data_type.as_str(), None)
    };
    Ok(json!({
        "name":col.name, "data_type":data_type, "character_maximum_length":length,
        "is_nullable":if col.nullable {"YES"} else {"NO"}, "column_default":null
    }))
}

impl Manifest {
    pub fn new(passphrase: &str) -> Result<Self> {
        let (auth, key) = auth::create(passphrase)?;
        let now = timestamp();
        let raw = json!({
            "format":FORMAT, "version":3, "revision":0, "created_at":now, "updated_at":now,
            "source":{"kind":"postgres"}, "target":{"kind":"file"},
            "parent_tables":{}, "partitions":[], "auth":auth
        });
        Ok(Self {
            raw,
            writer: Some(key),
            entries: BTreeMap::new(),
        })
    }

    pub fn load(raw: Value, passphrase: &str, export: bool) -> Result<Self> {
        ensure!(
            raw["format"] == FORMAT && raw["version"] == 3,
            "인증된 v3 아카이브만 지원합니다."
        );
        let key = auth::verify(&raw, passphrase)?;
        ensure!(
            raw["parent_tables"].is_object() && raw["revision"].is_u64(),
            "아카이브 메타데이터가 올바르지 않습니다."
        );
        let mut entries = BTreeMap::new();
        for item in raw["partitions"].as_array().context("아카이브 목록 누락")? {
            let name = item["partition_name"]
                .as_str()
                .context("파티션 이름 누락")?;
            let p = Partition::parse(name)?;
            ensure!(
                p.name() == name
                    && item["table_type"] == p.kind.code()
                    && item["parent_table"] == p.kind.table(),
                "파티션 정보 불일치: {name}"
            );
            ensure!(
                item["columns"] == json!(p.kind.columns()),
                "COPY 컬럼 불일치: {name}"
            );
            let path = item["file_path"]
                .as_str()
                .context("파티션 파일 경로 누락")?;
            ensure!(
                path.replace('\\', "/") == format!("partitions/{name}.csv"),
                "파티션 경로 오류: {name}"
            );
            let (start, end) = p.bounds();
            ensure!(
                item["from_timestamp"] == start && item["to_timestamp"] == end,
                "아카이브의 한국 시간 범위가 올바르지 않습니다."
            );
            let fingerprint: Fingerprint = serde_json::from_value(item.clone())?;
            ensure!(
                fingerprint.row_count <= fingerprint.bytes_written,
                "파티션 크기보다 행 수가 많습니다: {name}"
            );
            ensure!(
                hex::decode(&fingerprint.checksum_sha256)?.len() == 32,
                "체크섬 형식 오류: {name}"
            );
            ensure!(
                entries.insert(name.into(), fingerprint).is_none(),
                "중복 파티션: {name}"
            );
        }
        Ok(Self {
            raw,
            entries,
            writer: export.then_some(key),
        })
    }

    pub fn columns(&self, p: &Partition) -> Result<Vec<Column>> {
        let parent = &self.raw["parent_tables"][p.kind.table()];
        ensure!(
            parent["table_name"] == p.kind.table() && parent["table_type"] == p.kind.code(),
            "아카이브 부모 테이블 불일치"
        );
        let columns: Vec<ArchiveColumn> = serde_json::from_value(parent["columns"].clone())?;
        let mut columns = columns
            .into_iter()
            .map(ArchiveColumn::decode)
            .collect::<Result<Vec<_>>>()?;
        columns.sort_by_key(|col| p.kind.columns().iter().position(|name| *name == col.name));
        schema::validate(p.kind, &columns)?;
        Ok(columns)
    }

    pub fn append(&self, p: &Partition, columns: &[Column], data: &Fingerprint) -> Result<Value> {
        let key = self.writer.as_ref().context("읽기 전용 아카이브입니다.")?;
        let mut next = self.raw.clone();
        let parent = p.kind.table();
        if next["parent_tables"].get(parent).is_some() {
            ensure!(
                self.columns(p)? == columns,
                "기존 부모 테이블과 컬럼이 다릅니다."
            );
        } else {
            let encoded = columns
                .iter()
                .map(encode_column)
                .collect::<Result<Vec<_>>>()?;
            next["parent_tables"][parent] = json!({
                "table_type":p.kind.code(),"table_name":parent,"date_column":"issued_date",
                "date_is_timestamp":p.kind == Kind::ED,"columns":encoded
            });
        }
        let now = timestamp();
        let (start, end) = p.bounds();
        let name = p.name();
        next["partitions"].as_array_mut().context("파티션 목록 누락")?.push(json!({
            "partition_name":name,"table_type":p.kind.code(),"parent_table":parent,
            "row_count":data.row_count,"file_path":format!("partitions/{name}.csv"),
            "columns":p.kind.columns(),"from_timestamp":start,"to_timestamp":end,
            "bytes_written":data.bytes_written,"exported_at":now,"copy_method":"FILE_ARCHIVE_EXPORT",
            "checksum_sha256":data.checksum_sha256,"verified_at":now,"entry_version":1
        }));
        next["revision"] = self.raw["revision"]
            .as_u64()
            .and_then(|n| n.checked_add(1))
            .context("아카이브 revision 범위 초과")?
            .into();
        next["updated_at"] = now.into();
        auth::sign(&mut next, key)?;
        Ok(next)
    }
}
