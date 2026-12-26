use crate::{
    domain::{Endpoint, Kind, Profile, Route, Run, Scope, Secret, Status},
    job::Job,
    license::License,
    session::{Session, Shared},
    store::Store,
    transfer,
};
use anyhow::Result;
use postgres::{Client, NoTls};
use std::{
    env, thread,
    time::{Duration, Instant},
};

fn endpoint(name: &str, port: &str) -> Endpoint {
    Endpoint {
        host: "127.0.0.1".into(),
        port: env::var(port).unwrap().parse().unwrap(),
        database: name.into(),
        user: "dbmt".into(),
        tls: false,
    }
}

fn db(endpoint: &Endpoint) -> Client {
    Client::configure()
        .host("127.0.0.1")
        .user("dbmt")
        .port(endpoint.port)
        .dbname(&endpoint.database)
        .password(env::var("DBMT_TEST_PASSWORD").unwrap())
        .connect(NoTls)
        .unwrap()
}

fn run(profile: Profile, scope: Scope, selected: Vec<String>) -> Run {
    Run {
        id: "test".into(),
        profile,
        scope,
        selected,
        completed: Default::default(),
        archive_id: None,
        bytes: 0,
        elapsed: 0.0,
        status: Status::Running,
        message: String::new(),
        updated: String::new(),
    }
}

fn values(db: &mut Client) -> Result<Vec<(i64, Option<String>)>> {
    Ok(db
        .query(
            "SELECT path_id, changed_value FROM public.point_history_240201 ORDER BY 1",
            &[],
        )?
        .into_iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect())
}

#[test]
#[ignore = "scripts/test-postgres.sh"]
fn copy_recovery_integrity_and_authenticated_archive() -> Result<()> {
    let source = endpoint("dbmt_source", "DBMT_TEST_SOURCE_PORT");
    let target = endpoint("dbmt_target", "DBMT_TEST_TARGET_PORT");
    let restore = endpoint("dbmt_restore", "DBMT_TEST_TARGET_PORT");
    let secret = Secret {
        source: env::var("DBMT_TEST_PASSWORD")?,
        target: env::var("DBMT_TEST_PASSWORD")?,
        passphrase: "test archive".into(),
    };
    let mut src = db(&source);
    let mut dst = db(&target);
    src.batch_execute(r#"
        CREATE TABLE public.point_history_240201(path_id bigint NOT NULL,issued_date bigint NOT NULL,changed_value text,connection_status boolean);
        CREATE TABLE public.point_history_240202(LIKE public.point_history_240201);
        CREATE TABLE public.point_history_240203(LIKE public.point_history_240201);
        CREATE SCHEMA dbmt;
        CREATE TABLE dbmt.point_history_240204(z text);
        INSERT INTO public.point_history_240201 VALUES
            (1,1706713200000,'쉼표, "인용"
두 번째 줄',TRUE),(2,1706713200001,NULL,FALSE),(3,1706713200002,repeat('한',110000),NULL);
        INSERT INTO public.point_history_240202 VALUES (1,1706799600000,'a',TRUE),(1,1706799600000,'b',TRUE)
    "#)?;
    let profile = Profile {
        name: "임시 시험".into(),
        route: Route::Copy {
            source: source.clone(),
            target: target.clone(),
        },
    };
    let scope = Scope {
        start: "2024-02-01".parse()?,
        end: "2024-02-04".parse()?,
        kinds: vec![Kind::PH],
    };
    let (found, _) = transfer::scan(&profile, &scope, &secret, &Job::new("scan"))?;
    assert_eq!(found.iter().map(|f| f.rows).collect::<Vec<_>>(), [3, 2, 0]);
    let names: Vec<_> = found.into_iter().map(|f| f.name).collect();
    let mut task = run(profile.clone(), scope.clone(), names.clone());
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("history.sqlite");
    let store = Store::open(&path)?;
    store.save(&mut task)?;
    let failed =
        transfer::execute(&mut task, &secret, &Job::new("run"), |r| store.save(r)).unwrap_err();
    assert_eq!(
        failed
            .downcast_ref::<postgres::Error>()
            .and_then(|e| e.code())
            .unwrap()
            .code(),
        "23505",
        "{failed:?}"
    );
    assert_eq!(values(&mut src)?, values(&mut dst)?);
    assert_eq!(
        dst.query_one(
            "SELECT count(*) FROM pg_catalog.pg_tables WHERE tablename='point_history_240202'",
            &[]
        )?
        .get::<_, i64>(0),
        0
    );
    drop(store);
    let store = Store::open(&path)?;
    store.delete_profile(&profile.name)?;
    let mut resumed = store.resumable(&task.id)?;
    assert_eq!(resumed.completed.len(), 1);
    src.execute(
        "DELETE FROM public.point_history_240202 WHERE changed_value='b'",
        &[],
    )?;
    let job = Job::new("run");
    transfer::execute(&mut resumed, &secret, &job, |r| {
        store.save(r)?;
        job.stop();
        Ok(())
    })
    .unwrap_err();
    assert_eq!(resumed.completed.len(), 2);
    transfer::execute(&mut resumed, &secret, &Job::new("run"), |r| store.save(r))?;
    assert_eq!(resumed.completed.len(), 3);
    assert_eq!(
        dst.query_one("SELECT count(*) FROM public.point_history", &[])?
            .get::<_, i64>(0),
        4
    );
    let mut conflict = run(profile.clone(), scope.clone(), names.clone());
    assert!(transfer::execute(&mut conflict, &secret, &Job::new("run"), |_| Ok(())).is_err());
    assert!(conflict.completed.is_empty());
    assert_eq!(values(&mut src)?, values(&mut dst)?);

    let folder = dir.path().join("archive");
    let mut export = run(
        Profile {
            name: "내보내기".into(),
            route: Route::Export {
                source: source.clone(),
                folder: folder.clone(),
            },
        },
        scope.clone(),
        names.clone(),
    );
    transfer::execute(&mut export, &secret, &Job::new("run"), |_| Ok(()))?;
    let import_profile = Profile {
        name: "가져오기".into(),
        route: Route::Import {
            folder,
            target: restore.clone(),
        },
    };
    let (files, archive_id) = transfer::scan(&import_profile, &scope, &secret, &Job::new("scan"))?;
    assert_eq!(files.iter().map(|f| f.rows).collect::<Vec<_>>(), [3, 1, 0]);
    let mut import = run(import_profile, scope.clone(), names);
    import.archive_id = Some("changed".into());
    assert!(transfer::execute(&mut import, &secret, &Job::new("run"), |_| Ok(())).is_err());
    assert!(import.completed.is_empty());
    import.archive_id = archive_id;
    transfer::execute(&mut import, &secret, &Job::new("run"), |_| Ok(()))?;
    assert_eq!(values(&mut src)?, values(&mut db(&restore))?);
    src.execute(
        "DELETE FROM public.point_history_240201 WHERE path_id=2",
        &[],
    )?;
    assert!(transfer::execute(&mut resumed, &secret, &Job::new("run"), |_| Ok(())).is_err());

    let mut lock = src.transaction()?;
    lock.batch_execute("LOCK TABLE public.point_history_240201 IN ACCESS EXCLUSIVE MODE")?;
    let scan = Job::new("scan");
    let before = Instant::now();
    thread::scope(|s| {
        let waiting = s.spawn(|| transfer::scan(&profile, &scope, &secret, &scan));
        while scan.snapshot().partition.is_empty() && before.elapsed() < Duration::from_secs(5) {
            thread::sleep(Duration::from_millis(10));
        }
        thread::sleep(Duration::from_millis(100));
        scan.stop();
        assert!(waiting.join().unwrap().is_err());
    });
    assert!(before.elapsed() < Duration::from_secs(10));
    Ok(())
}

#[test]
#[ignore = "scripts/test-postgres.sh"]
fn row_security_never_silently_filters_the_source() -> Result<()> {
    let mut source = endpoint("dbmt_target", "DBMT_TEST_TARGET_PORT");
    let mut admin = db(&source);
    let password = uuid::Uuid::new_v4().simple().to_string();
    admin.batch_execute(&format!(
        "CREATE ROLE dbmt_reader LOGIN PASSWORD '{password}';
         CREATE TABLE public.point_sec_history_240201(path_id bigint);
         INSERT INTO public.point_sec_history_240201 VALUES (1),(2);
         ALTER TABLE public.point_sec_history_240201 ENABLE ROW LEVEL SECURITY;
         CREATE POLICY visible ON public.point_sec_history_240201 FOR SELECT USING (path_id=1);
         GRANT SELECT ON public.point_sec_history_240201 TO dbmt_reader;"
    ))?;
    source.user = "dbmt_reader".into();
    let profile = Profile {
        name: "RLS".into(),
        route: Route::Copy {
            source,
            target: endpoint("dbmt_restore", "DBMT_TEST_TARGET_PORT"),
        },
    };
    let scope = Scope {
        start: "2024-02-01".parse()?,
        end: "2024-02-01".parse()?,
        kinds: vec![Kind::PS],
    };
    let secret = Secret {
        source: password,
        ..Default::default()
    };
    let err = transfer::scan(&profile, &scope, &secret, &Job::new("scan"))
        .err()
        .expect("must refuse partial visibility");
    assert_eq!(
        err.downcast_ref::<postgres::Error>().and_then(|e| e.code()),
        Some(&postgres::error::SqlState::INSUFFICIENT_PRIVILEGE)
    );
    Ok(())
}

fn wait_for_job(session: &Shared) -> Result<Run> {
    let start = Instant::now();
    while session.lock().unwrap().progress().is_some() {
        anyhow::ensure!(start.elapsed() < Duration::from_secs(12), "worker timeout");
        thread::sleep(Duration::from_millis(20));
    }
    let (history, _) = session.lock().unwrap().store.history()?;
    assert_eq!(history.len(), 1);
    Ok(history.into_iter().next().unwrap())
}

#[test]
#[ignore = "scripts/test-postgres.sh"]
fn worker_lock_cancellation_then_resume_with_restricted_license() -> Result<()> {
    let source = endpoint("dbmt_source", "DBMT_TEST_SOURCE_PORT");
    let target = endpoint("dbmt_restore", "DBMT_TEST_TARGET_PORT");
    let mut src = db(&source);
    let mut dst = db(&target);
    let name = "point_sec_history_240201";
    src.batch_execute("CREATE TABLE public.point_sec_history_240201(
        path_id bigint NOT NULL,issued_date bigint NOT NULL,changed_value text,connection_status boolean);
        INSERT INTO public.point_sec_history_240201 VALUES (7,1706713200000,'ready',true)")?;
    let profile = Profile {
        name: "정지와 재개".into(),
        route: Route::Copy { source, target },
    };
    let scope = Scope {
        start: "2024-02-01".parse()?,
        end: "2024-02-01".parse()?,
        kinds: vec![Kind::PS],
    };
    let secret = || Secret {
        source: env::var("DBMT_TEST_PASSWORD").unwrap(),
        target: env::var("DBMT_TEST_PASSWORD").unwrap(),
        passphrase: String::new(),
    };
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("state.sqlite");
    let license = License {
        status: "valid".into(),
        restricted: false,
        message: String::new(),
        expires: None,
        machine_id: String::new(),
    };
    let session = Session::new(Store::open(&path)?, license);
    let scan = Session::scan(session.clone(), profile, scope, secret())?;
    let scan_id = serde_json::to_value(&scan)?["id"]
        .as_str()
        .unwrap()
        .to_string();
    let mut lock = src.transaction()?;
    lock.batch_execute("LOCK TABLE public.point_sec_history_240201 IN ACCESS EXCLUSIVE MODE")?;
    let id = Session::launch(session.clone(), &scan_id, Some(vec![name.into()]), secret())?;
    assert!(Session::launch(session.clone(), &id, None, secret()).is_err());
    let start = Instant::now();
    while !lock
        .query_one(
            "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_locks WHERE NOT granted
            AND relation='public.point_sec_history_240201'::regclass)",
            &[],
        )?
        .get::<_, bool>(0)
    {
        anyhow::ensure!(
            start.elapsed() < Duration::from_secs(8),
            "lock was not reached"
        );
        thread::sleep(Duration::from_millis(20));
    }
    session.lock().unwrap().stop();
    let stopped = wait_for_job(&session)?;
    assert!(matches!(stopped.status, Status::Stopped));
    assert!(stopped.completed.is_empty());
    lock.rollback()?;
    let mut state = session.lock().unwrap();
    state.license.restricted = true;
    assert!(!serde_json::to_string(&state.overview()?)?.contains(&secret().source));
    drop(state);
    assert_eq!(Session::launch(session.clone(), &id, None, secret())?, id);
    let finished = wait_for_job(&session)?;
    assert!(
        matches!(finished.status, Status::Completed),
        "{}",
        finished.message
    );
    assert_eq!(finished.completed[name], 1);
    assert!(finished.bytes > 0);
    assert_eq!(
        dst.query_one(
            "SELECT changed_value FROM public.point_sec_history_240201",
            &[]
        )?
        .get::<_, String>(0),
        "ready"
    );
    assert!(Session::launch(session.clone(), &id, None, secret()).is_err());
    Ok(())
}
