use crate::domain::{Profile, Run, Status};
use anyhow::{Context, Result, ensure};
use chrono::Utc;
use rusqlite::{Connection, params};
use sha2::{Digest, Sha256};
use std::path::Path;

pub struct Store(Connection);

fn plan_hash(run: &Run) -> Result<Vec<u8>> {
    let plan = (
        &run.id,
        &run.profile,
        &run.scope,
        &run.selected,
        &run.archive_id,
    );
    Ok(Sha256::digest(serde_json::to_vec(&plan)?).to_vec())
}

struct Record {
    id: String,
    body: String,
    plan_hash: Vec<u8>,
    checksum: Vec<u8>,
}

impl Record {
    fn read(row: &rusqlite::Row<'_>) -> rusqlite::Result<Self> {
        Ok(Self {
            id: row.get(0)?,
            body: row.get(1)?,
            plan_hash: row.get(2)?,
            checksum: row.get(3)?,
        })
    }

    fn valid(&self, run: &Run) -> Result<bool> {
        Ok(run.id == self.id
            && self.plan_hash == plan_hash(run)?
            && self.checksum == Sha256::digest(self.body.as_bytes()).as_slice())
    }
}

impl Store {
    pub fn open(path: &Path) -> Result<Self> {
        let db = Connection::open(path)?;
        db.execute_batch(
            "CREATE TABLE IF NOT EXISTS profiles(name TEXT PRIMARY KEY, body TEXT NOT NULL);
             CREATE TABLE IF NOT EXISTS runs(
                 id TEXT PRIMARY KEY, updated TEXT NOT NULL, body TEXT NOT NULL,
                 plan_hash BLOB NOT NULL, checksum BLOB NOT NULL
             );",
        )?;
        let store = Self(db);
        for mut run in store.history()? {
            if run.status == Status::Running {
                run.status = Status::Stopped;
                run.message = "앱 종료로 중단됐습니다. 마지막 대상 커밋 여부를 확인하세요.".into();
                store.save(&mut run)?;
            }
        }
        Ok(store)
    }

    pub fn profiles(&self) -> Result<Vec<Profile>> {
        let mut statement = self.0.prepare("SELECT body FROM profiles ORDER BY name")?;
        let rows = statement.query_map([], |row| row.get::<_, String>(0))?;
        let mut profiles = Vec::new();
        for row in rows {
            // 읽을 수 없는 행은 건너뛰고 unreadable()이 개수를 알린다.
            if let Ok(profile) = serde_json::from_str(&row?) {
                profiles.push(profile);
            }
        }
        Ok(profiles)
    }

    pub fn save_profile(&self, profile: &Profile) -> Result<()> {
        profile.validate()?;
        self.0.execute("INSERT INTO profiles VALUES (?1,?2) ON CONFLICT(name) DO UPDATE SET body=excluded.body",
                        params![profile.name,serde_json::to_string(profile)?])?;
        Ok(())
    }

    pub fn delete_profile(&self, name: &str) -> Result<()> {
        self.0
            .execute("DELETE FROM profiles WHERE name=?1", [name])?;
        Ok(())
    }

    pub fn history(&self) -> Result<Vec<Run>> {
        let mut query = self
            .0
            .prepare("SELECT id, body, plan_hash, checksum FROM runs ORDER BY updated DESC")?;
        let rows = query.query_map([], Record::read)?;
        let mut history = Vec::new();
        for row in rows {
            let record = row?;
            // 읽을 수 없는 행 하나가 나머지 이력과 앱 시작을 막지 않게 한다.
            let Ok(mut run) = serde_json::from_str::<Run>(&record.body) else {
                continue;
            };
            if !record.valid(&run)? {
                run.id = record.id;
                run.status = Status::Failed;
                run.message = "저장된 이력의 무결성을 확인할 수 없어 재개를 차단했습니다.".into();
            }
            history.push(run);
        }
        Ok(history)
    }

    /// 현재 형식으로 읽을 수 없어 목록에서 빠진 프로필·이력 행 수.
    pub fn unreadable(&self) -> Result<usize> {
        let count = |sql: &str, readable: fn(&str) -> bool| -> Result<usize> {
            let mut query = self.0.prepare(sql)?;
            let rows = query.query_map([], |row| row.get::<_, String>(0))?;
            let mut unreadable = 0;
            for body in rows {
                unreadable += usize::from(!readable(&body?));
            }
            Ok(unreadable)
        };
        Ok(count("SELECT body FROM runs", |b| {
            serde_json::from_str::<Run>(b).is_ok()
        })? + count("SELECT body FROM profiles", |b| {
            serde_json::from_str::<Profile>(b).is_ok()
        })?)
    }

    pub fn resumable(&self, id: &str) -> Result<Run> {
        let record = self
            .0
            .query_row(
                "SELECT id, body, plan_hash, checksum FROM runs WHERE id=?1",
                [id],
                Record::read,
            )
            .context("저장된 작업을 찾을 수 없습니다.")?;
        let run: Run = serde_json::from_str(&record.body)
            .context("저장된 작업을 읽을 수 없어 재개할 수 없습니다.")?;
        ensure!(
            record.valid(&run)?,
            "저장된 작업 계획 또는 진행 상태가 변경됐습니다."
        );
        ensure!(
            matches!(run.status, Status::Stopped | Status::Failed),
            "재개할 수 없는 작업입니다."
        );
        run.plan()?;
        Ok(run)
    }

    pub fn save(&self, run: &mut Run) -> Result<()> {
        run.updated = Utc::now().to_rfc3339();
        let body = serde_json::to_string(run)?;
        let checksum = Sha256::digest(body.as_bytes());
        let changed = self.0.execute(
            "INSERT INTO runs(id,updated,body,plan_hash,checksum) VALUES (?1,?2,?3,?4,?5)
             ON CONFLICT(id) DO UPDATE SET body=excluded.body, updated=excluded.updated, checksum=excluded.checksum
             WHERE runs.plan_hash=excluded.plan_hash",
            params![run.id,run.updated,body,plan_hash(run)?,checksum.as_slice()])
            .context("이력 저장에 실패했습니다. 마지막 대상 커밋 여부를 확인하세요.")?;
        ensure!(
            changed == 1,
            "최초 작업 계획과 다른 이력을 저장할 수 없습니다."
        );
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unreadable_rows_are_counted_without_hiding_the_rest_or_blocking_startup() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("test.sqlite");
        let store = Store::open(&path)?;
        let mut run: Run = serde_json::from_value(serde_json::json!({
            "id":"kept","selected":["point_history_240201"],"completed":{},"archive_id":null,
            "bytes":0,"elapsed":0.0,"status":"running","message":"","updated":"",
            "scope":{"start":"2024-02-01","end":"2024-02-29","kinds":["PH"]},
            "profile":{"name":"원본","mode":"copy",
                "source":{"host":"a.test","database":"s","user":"u","port":5432,"tls":true},
                "target":{"host":"b.test","database":"t","user":"u","port":5432,"tls":true}}
        }))?;
        store.save(&mut run)?;
        store.save_profile(&run.profile)?;
        store.0.execute_batch(
            "INSERT INTO runs VALUES ('cut','2099-01-01T00:00:00+00:00','{\"id\":\"cut\",',x'00',x'00');
             INSERT INTO runs VALUES ('old','2098-01-01T00:00:00+00:00','{\"id\":\"old\"}',x'00',x'00');
             INSERT INTO profiles VALUES ('깨진 프로필','{\"name\":');",
        )?;
        drop(store);

        let store = Store::open(&path)?;
        let history = store.history()?;
        assert_eq!(history.len(), 1);
        assert_eq!(history[0].id, "kept");
        assert!(history[0].status == Status::Stopped);
        assert_eq!(store.profiles()?.len(), 1);
        assert_eq!(store.unreadable()?, 3);
        assert!(store.resumable("cut").is_err());
        assert!(store.resumable("old").is_err());
        assert_eq!(store.resumable("kept")?.id, "kept");
        Ok(())
    }
}
