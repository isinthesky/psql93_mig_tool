use anyhow::{Context, Result, ensure};
use serde::Serialize;
use std::{
    collections::BTreeSet,
    sync::{Arc, Mutex},
    thread,
};
use uuid::Uuid;

use crate::{
    domain::{Profile, Run, Scope, Secret, Status},
    job::{Job, Progress},
    license::License,
    store::Store,
    transfer::{self, Found},
};

pub type Shared = Arc<Mutex<Session>>;

pub struct Session {
    pub store: Store,
    pub license: License,
    active: Option<Arc<Job>>,
    scan: Option<Scan>,
    unsaved: Option<Run>,
}

#[derive(Clone, Serialize)]
pub struct Scan {
    id: String,
    partitions: Vec<Found>,
    #[serde(skip)]
    archive_id: Option<String>,
    #[serde(skip)]
    profile: Profile,
    #[serde(skip)]
    scope: Scope,
}

#[derive(Serialize)]
pub struct Overview {
    license: License,
    profiles: Vec<Profile>,
    history: Vec<Run>,
    active: Option<Progress>,
    unreadable: usize,
}

pub fn message(err: anyhow::Error) -> String {
    if let Some(db) = err.downcast_ref::<postgres::Error>() {
        return match db.code().map(|v| v.code()) {
            Some("23505") => "기본 키 또는 고유 키 중복입니다. 원본과 대상을 확인하세요.".into(),
            Some("23514") => "파티션 범위 또는 CHECK 제약 조건을 확인하세요.".into(),
            Some("42501") => "접근 권한이 부족합니다.".into(),
            Some("42P01") => "원본 또는 대상 테이블을 찾을 수 없습니다.".into(),
            Some("55P03") => "잠금 대기 시간이 초과됐습니다.".into(),
            Some("28P01") => "DB 인증에 실패했습니다. 계정과 비밀번호를 확인하세요.".into(),
            Some(code) => format!("PostgreSQL 오류 (SQLSTATE {code})"),
            None => "DB 통신 실패. 연결 정보와 TLS 설정을 확인하세요. 이관 중이었다면 대상 커밋 여부도 확인하세요.".into(),
        };
    }
    err.to_string()
}

impl Session {
    pub fn new(store: Store, license: License) -> Shared {
        Arc::new(Mutex::new(Self {
            store,
            license,
            active: None,
            scan: None,
            unsaved: None,
        }))
    }

    pub fn overview(&mut self) -> Result<Overview> {
        self.flush()?;
        let (profiles, unreadable_profiles) = self.store.profiles()?;
        let (history, unreadable_runs) = self.store.history()?;
        Ok(Overview {
            license: self.license.clone(),
            profiles,
            history,
            active: self.progress(),
            unreadable: unreadable_profiles + unreadable_runs,
        })
    }

    pub fn progress(&self) -> Option<Progress> {
        self.active.as_ref().map(|job| job.snapshot())
    }

    pub fn stop(&self) {
        if let Some(job) = &self.active {
            job.stop();
        }
    }

    pub fn require_license(&self) -> Result<()> {
        ensure!(
            !self.license.restricted,
            "신규 작업과 프로필 저장은 라이선스 등록 후 사용할 수 있습니다."
        );
        Ok(())
    }

    fn flush(&mut self) -> Result<()> {
        if let Some(run) = &mut self.unsaved {
            self.store.save(run)?;
            self.unsaved = None;
        }
        Ok(())
    }

    fn idle(&mut self) -> Result<()> {
        ensure!(self.active.is_none(), "다른 작업이 진행 중입니다.");
        self.flush()
    }

    pub fn scan(session: Shared, profile: Profile, scope: Scope, secret: Secret) -> Result<Scan> {
        let job = Job::new("scan");
        {
            let mut state = session.lock().unwrap();
            state.idle()?;
            state.scan = None;
            state.active = Some(job.clone());
        }
        let found = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            transfer::scan(&profile, &scope, &secret, &job)
        }));
        let mut state = session.lock().unwrap();
        state.active = None;
        job.check()?;
        let (partitions, archive_id) =
            found.map_err(|_| anyhow::anyhow!("파티션 탐색이 중단됐습니다."))??;
        let scan = Scan {
            id: Uuid::new_v4().to_string(),
            profile,
            scope,
            partitions,
            archive_id,
        };
        state.scan = Some(scan.clone());
        Ok(scan)
    }

    fn new_run(&self, id: &str, selected: Vec<String>) -> Result<Run> {
        self.require_license()?;
        let scan = self
            .scan
            .as_ref()
            .filter(|scan| scan.id == id)
            .context("다시 탐색한 뒤 실행하세요.")?;
        let selected_count = selected.len();
        let requested: BTreeSet<_> = selected.into_iter().collect();
        let selected: Vec<_> = scan
            .partitions
            .iter()
            .filter(|p| requested.contains(&p.name))
            .map(|p| p.name.clone())
            .collect();
        ensure!(
            selected_count != 0 && selected.len() == selected_count,
            "탐색한 파티션을 중복 없이 선택하세요."
        );
        let run = Run {
            id: Uuid::new_v4().to_string(),
            profile: scan.profile.clone(),
            scope: scan.scope.clone(),
            selected,
            completed: Default::default(),
            archive_id: scan.archive_id.clone(),
            bytes: 0,
            elapsed: 0.0,
            status: Status::Running,
            message: String::new(),
            updated: String::new(),
        };
        run.plan()?;
        Ok(run)
    }

    pub fn launch(
        session: Shared,
        id: &str,
        selected: Option<Vec<String>>,
        secret: Secret,
    ) -> Result<String> {
        let job = Job::new("run");
        let mut run = {
            let mut state = session.lock().unwrap();
            state.idle()?;
            let mut run = match selected {
                Some(selection) => state.new_run(id, selection)?,
                None => state.store.resumable(id)?,
            };
            run.status = Status::Running;
            job.update(|v| v.run_id = Some(run.id.clone()));
            run.elapsed = 0.0;
            run.bytes = 0;
            run.message.clear();
            state.store.save(&mut run)?;
            state.active = Some(job.clone());
            state.scan = None;
            run
        };
        let run_id = run.id.clone();
        thread::spawn(move || {
            let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                transfer::execute(&mut run, &secret, &job, |run| {
                    session.lock().unwrap().store.save(run)
                })
            }));
            let (status, detail) = match outcome {
                Ok(Ok(())) => (
                    Status::Completed,
                    "모든 파티션의 행 수를 검증했습니다.".into(),
                ),
                Ok(Err(_)) if job.stopped() => (
                    Status::Stopped,
                    "중지했습니다. 완료한 파티션은 유지됩니다.".into(),
                ),
                Ok(Err(err)) => (Status::Failed, message(err)),
                Err(_) => (
                    Status::Failed,
                    "작업이 비정상 종료됐습니다. 마지막 커밋을 확인하세요.".into(),
                ),
            };
            run.status = status;
            let progress = job.snapshot();
            run.bytes = progress.bytes;
            run.elapsed = progress.elapsed;
            let current = progress.partition;
            run.message = if current.is_empty() || status == Status::Completed {
                detail
            } else {
                format!("{current} · {detail}")
            };
            let mut state = session.lock().unwrap();
            if state.store.save(&mut run).is_err() {
                state.unsaved = Some(run);
            }
            state.active = None;
        });
        Ok(run_id)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::domain::Kind;

    #[test]
    fn selection_belongs_to_the_scan_and_history_survives_profile_changes() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let store = Store::open(&dir.path().join("test.sqlite"))?;
        let license = License {
            status: "missing".into(),
            restricted: true,
            message: String::new(),
            expires: None,
            machine_id: String::new(),
        };
        let session = Session::new(store, license);
        let mut state = session.lock().unwrap();
        let profile: Profile = serde_json::from_value(serde_json::json!({
            "name":"원본","mode":"copy","folder":"",
            "source":{"host":"example.test","database":"source","user":"a","port":5432,"tls":true},
            "target":{"host":"example.test","database":"target","user":"a","port":5432,"tls":true}
        }))?;
        state.store.save_profile(&profile)?;
        let scope = Scope {
            start: "2024-02-01".parse()?,
            end: "2024-02-29".parse()?,
            kinds: vec![Kind::PH],
        };
        let name = String::from("point_history_240201");
        state.scan = Some(Scan {
            id: "fresh".into(),
            profile,
            scope,
            archive_id: None,
            partitions: vec![Found {
                name: name.clone(),
                rows: 0,
            }],
        });
        assert!(state.new_run("fresh", vec![name.clone()]).is_err());
        state.license.restricted = false;
        assert!(state.new_run("old", vec![name.clone()]).is_err());
        assert!(
            state
                .new_run("fresh", vec!["point_history_240202".into()])
                .is_err()
        );
        assert!(
            state
                .new_run("fresh", vec![name.clone(), name.clone()])
                .is_err()
        );
        let mut run = state.new_run("fresh", vec![name.clone()])?;
        run.status = Status::Stopped;
        state.store.save(&mut run)?;
        state.store.delete_profile("원본")?;
        state.license.restricted = true;
        assert_eq!(state.store.resumable(&run.id)?.selected, [name]);
        let mut altered = run.clone();
        altered.selected = vec!["point_history_240202".into()];
        assert!(state.store.save(&mut altered).is_err());
        let editor = rusqlite::Connection::open(dir.path().join("test.sqlite"))?;
        editor.execute(
            "UPDATE runs SET body=replace(body,'example.test','other.test') WHERE id=?1",
            [&run.id],
        )?;
        assert!(state.store.resumable(&run.id).is_err());
        editor.execute_batch(
            "INSERT INTO profiles VALUES ('broken', '{');
             INSERT INTO runs VALUES ('cut', '', '{', x'00', x'00');",
        )?;
        let overview = state.overview()?;
        assert_eq!(overview.unreadable, 2);
        assert!(overview.profiles.is_empty());
        assert_eq!(overview.history.len(), 1);
        assert_eq!(overview.history[0].id, run.id);
        assert!(overview.history[0].status == Status::Failed);
        run.status = Status::Completed;
        state.store.save(&mut run)?;
        assert!(state.store.resumable(&run.id).is_err());
        Ok(())
    }
}
