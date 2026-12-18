use crate::{
    archive::{self, Archive},
    domain::{Endpoint, Partition, Profile, Route, Run, Scope, Secret},
    job::Job,
    schema::{self, Column},
};
use anyhow::{Context, Result, ensure};
use postgres::{Client, GenericClient, IsolationLevel, config::SslMode};
use postgres_native_tls::MakeTlsConnector;
use serde::Serialize;
use std::{
    io::{self, Read},
    time::Duration,
};

fn connect(endpoint: &Endpoint, password: &str, read_only: bool, job: &Job) -> Result<Client> {
    job.check()?;
    let mut config = Client::configure();
    config
        .host(&endpoint.host)
        .port(endpoint.port)
        .dbname(&endpoint.database)
        .user(&endpoint.user)
        .password(password)
        .application_name("DB Migration Tool")
        .connect_timeout(Duration::from_secs(10))
        .ssl_mode(if endpoint.tls {
            SslMode::Require
        } else {
            SslMode::Disable
        });
    let mut options = "-c search_path=pg_catalog -c DateStyle=ISO,YMD -c TimeZone=Asia/Seoul -c extra_float_digits=3 -c lock_timeout=30000".to_owned();
    if read_only {
        options.push_str(" -c default_transaction_read_only=on");
    }
    config.options(&options);
    let tls = MakeTlsConnector::new(
        native_tls::TlsConnector::new().context("시스템 인증서 초기화 실패")?,
    );
    let mut client = config.connect(tls.clone()).context(if read_only {
        "원본 연결 실패. 접속 정보와 TLS 설정을 확인하세요."
    } else {
        "대상 연결 실패. 접속 정보와 TLS 설정을 확인하세요."
    })?;
    job.track(client.cancel_token(), tls)?;
    let version: String = client.query_one("SHOW server_version_num", &[])?.get(0);
    let version = version.parse::<u32>()?;
    ensure!(version >= 90300, "PostgreSQL 9.3 이상이 필요합니다.");
    if version >= 90500 {
        client.batch_execute("SET row_security = off")?;
    }
    Ok(client)
}

pub fn test(endpoint: &Endpoint, password: &str) -> Result<String> {
    endpoint.validate()?;
    let mut db = connect(endpoint, password, true, &Job::new("test"))?;
    let version: String = db.query_one("SHOW server_version", &[])?.get(0);
    let version: String = version
        .chars()
        .take_while(|c| c.is_ascii_digit() || *c == '.')
        .collect();
    Ok(format!("PostgreSQL {version}"))
}

#[derive(Serialize, Clone)]
pub struct Found {
    pub name: String,
    pub rows: u64,
}

fn count(db: &mut impl GenericClient, p: &Partition) -> Result<u64> {
    let sql = format!("SELECT count(*) FROM ONLY {}", p.relation());
    let rows: i64 = db.query_one(&sql, &[])?.get(0);
    Ok(rows.try_into()?)
}

pub fn scan(
    profile: &Profile,
    scope: &Scope,
    secret: &Secret,
    job: &Job,
) -> Result<(Vec<Found>, Option<String>)> {
    profile.validate()?;
    scope.validate()?;
    match &profile.route {
        Route::Copy { source, .. } | Route::Export { source, .. } => {
            let mut db = connect(source, &secret.source, true, job)?;
            let rows = db.query(
                "SELECT c.relname::text FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON c.relnamespace = n.oid
                    WHERE c.relkind='r' AND n.nspname='public'",
                &[],
            )?;
            for row in &rows {
                if let Some(suffix) = row.get::<_, &str>(0).strip_prefix("history_data_")
                    && let Ok(p) = Partition::parse(&format!("point_history_{suffix}"))
                    && scope.contains(&p)
                {
                    anyhow::bail!(
                        "구형 history_data 파티션이 있습니다. 해당 기간 PH 이관에는 기존 앱을 사용하세요."
                    );
                }
            }
            let list = rows
                .iter()
                .filter_map(|r| Partition::parse(r.get(0)).ok())
                .collect();
            Ok((scan_counts(list, scope, job, |p| count(&mut db, p))?, None))
        }
        Route::Import { folder, .. } => {
            let files = archive::open(folder, &secret.passphrase, false)?;
            Ok((
                scan_counts(files.list()?, scope, job, |p| files.rows(p))?,
                Some(files.identity()?),
            ))
        }
    }
}

fn scan_counts(
    mut candidates: Vec<Partition>,
    scope: &Scope,
    job: &Job,
    mut read_count: impl FnMut(&Partition) -> Result<u64>,
) -> Result<Vec<Found>> {
    candidates.retain(|p| scope.contains(p));
    candidates.sort_unstable();
    job.update(|v| v.total = candidates.len());
    let mut found = Vec::new();
    for p in candidates {
        job.check()?;
        let name = p.name();
        job.update(|v| v.partition = name.clone());
        let rows = read_count(&p)?;
        job.update(|v| {
            v.done += 1;
            v.rows += rows;
        });
        found.push(Found { name, rows });
    }
    job.check()?;
    Ok(found)
}

fn load(
    target: &mut impl GenericClient,
    p: &Partition,
    columns: &[Column],
    rows: u64,
    reader: impl Read,
    job: &Job,
) -> Result<()> {
    job.check()?;
    let mut tx = target.transaction()?;
    schema::prepare(&mut tx, p, columns)?;
    ensure!(
        count(&mut tx, p)? == 0,
        "대상에 기존 행이 있습니다. 덮어쓰지 않고 중단했습니다."
    );
    job.check()?;
    let sql = format!(
        "COPY {} ({}) FROM STDIN WITH (FORMAT csv, ENCODING 'UTF8')",
        p.relation(),
        p.kind.columns().join(", ")
    );
    let mut sink = tx.copy_in(&sql)?;
    io::copy(&mut job.meter(reader), &mut sink).context("COPY 스트림 전송 실패")?;
    job.check()?;
    let written = sink.finish()?;
    ensure!(
        written == rows && count(&mut tx, p)? == rows,
        "원본·COPY·대상 행 수가 다릅니다. 대상 변경을 취소했습니다."
    );
    job.check()?;
    tx.commit()
        .context("대상 커밋을 확인할 수 없습니다. 대상 데이터를 확인하세요.")?;
    Ok(())
}

enum Transfer<T = Client> {
    Copy { source: Client, target: T },
    Export { source: Client, files: Box<Archive> },
    Import { files: Box<Archive>, target: T },
}

impl Transfer {
    fn open(run: &Run, secret: &Secret, plan: &[Partition], job: &Job) -> Result<Self> {
        match &run.profile.route {
            Route::Copy { source, target } => {
                let mut source = connect(source, &secret.source, true, job)?;
                let mut target = connect(target, &secret.target, false, job)?;
                let identity = |db: &mut Client| -> Result<String> {
                    Ok(db
                        .query_one(
                            "SELECT concat_ws('/',current_database(),pg_postmaster_start_time())",
                            &[],
                        )?
                        .get(0))
                };
                ensure!(
                    identity(&mut source)? != identity(&mut target)?,
                    "동일한 원본과 대상에는 이관할 수 없습니다."
                );
                Ok(Self::Copy { source, target })
            }
            Route::Export { source, folder } => {
                let source = connect(source, &secret.source, true, job)?;
                let files = archive::open(folder, &secret.passphrase, true)?;
                Ok(Self::Export {
                    source,
                    files: Box::new(files),
                })
            }
            Route::Import { folder, target } => {
                let files = archive::open(folder, &secret.passphrase, false)?;
                ensure!(
                    run.archive_id.as_deref() == Some(&files.identity()?),
                    "탐색 이후 아카이브가 변경되었습니다. 원래 파일을 복원하거나 다시 탐색하세요."
                );
                for p in plan {
                    job.update(|v| v.partition = format!("무결성 검사 · {}", p.name()));
                    files.verify(p, || job.check())?;
                }
                let target = connect(target, &secret.target, false, job)?;
                Ok(Self::Import {
                    files: Box::new(files),
                    target,
                })
            }
        }
    }
}

impl<T: GenericClient> Transfer<T> {
    fn verify_completed(&mut self, p: &Partition, rows: u64, job: &Job) -> Result<()> {
        let (source, target) = match self {
            Self::Copy { source, target } => (count(source, p)?, count(target, p)?),
            Self::Import { files, target } => (files.rows(p)?, count(target, p)?),
            Self::Export { source, files } => (count(source, p)?, files.verify(p, || job.check())?),
        };
        ensure!(
            source == rows && target == rows,
            "완료한 파티션의 행 수가 바뀌었습니다. 재개를 중단합니다."
        );
        Ok(())
    }

    fn migrate(&mut self, p: &Partition, job: &Job) -> Result<u64> {
        enum Destination<'a, D> {
            Database(&'a mut D),
            Files(&'a mut Archive),
        }
        let (source, dest) = match self {
            Self::Copy { source, target } => (source, Destination::Database(target)),
            Self::Export { source, files } => (source, Destination::Files(files)),
            Self::Import { files, target } => {
                let (columns, rows, reader) = files.import(p, || job.check())?;
                load(target, p, &columns, rows, reader, job)?;
                return Ok(rows);
            }
        };
        let mut snapshot = source
            .build_transaction()
            .isolation_level(IsolationLevel::RepeatableRead)
            .read_only(true)
            .start()?;
        let columns = schema::columns(&mut snapshot, p)?;
        let rows = count(&mut snapshot, p)?;
        job.check()?;
        let sql = format!(
            "COPY (SELECT {} FROM ONLY {} ORDER BY {}) TO STDOUT WITH (FORMAT csv, ENCODING 'UTF8')",
            p.kind.columns().join(", "),
            p.relation(),
            p.kind.pk().join(", ")
        );
        let reader = snapshot.copy_out(&sql)?;
        match dest {
            Destination::Database(target) => load(target, p, &columns, rows, reader, job)?,
            Destination::Files(files) => {
                files.export(p, &columns, rows, job.meter(reader), || job.check())?
            }
        }
        Ok(rows)
    }
}

pub fn execute(
    run: &mut Run,
    secret: &Secret,
    job: &Job,
    checkpoint: impl FnMut(&mut Run) -> Result<()>,
) -> Result<()> {
    let plan = run.plan()?;
    let mut transfer = Transfer::open(run, secret, &plan, job)?;
    run_plan(&mut transfer, run, &plan, job, checkpoint)
}

fn run_plan(
    transfer: &mut Transfer<impl GenericClient>,
    run: &mut Run,
    plan: &[Partition],
    job: &Job,
    mut checkpoint: impl FnMut(&mut Run) -> Result<()>,
) -> Result<()> {
    job.update(|v| {
        v.total = plan.len();
        v.done = run.completed.len();
        v.rows = run.completed.values().sum();
    });
    for p in plan {
        if let Some(&rows) = run.completed.get(&p.name()) {
            job.check()?;
            job.update(|v| v.partition = format!("재개 검증 · {}", p.name()));
            transfer.verify_completed(p, rows, job)?;
        }
    }
    for p in plan {
        let name = p.name();
        if run.completed.contains_key(&name) {
            continue;
        }
        job.update(|v| v.partition = name.clone());
        job.check()?;
        let rows = transfer.migrate(p, job)?;
        run.completed.insert(name, rows);
        checkpoint(run)?;
        job.update(|v| {
            v.done += 1;
            v.rows += rows;
        });
    }
    Ok(())
}

#[cfg(all(test, feature = "bms-verification"))]
mod bms_verification;
