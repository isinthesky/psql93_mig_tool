use super::*;
use crate::{
    domain::{Kind, Status},
    store::Store,
};
use sha2::{Digest, Sha256};
use std::{env, path::Path};

fn endpoint(host: &str, port: u16, database: &str) -> Endpoint {
    Endpoint {
        host: host.into(),
        port,
        database: database.into(),
        user: "migtool".into(),
        tls: false,
    }
}

fn verify_empty(target: &mut impl GenericClient, plan: &[Partition]) -> Result<()> {
    for p in plan {
        let absent = target
            .query_one(
                "SELECT to_regclass('public.' || $1::text) IS NULL AND NOT EXISTS(
             SELECT 1 FROM ONLY public.partition_table_info WHERE table_name=$1)",
                &[&p.name()],
            )?
            .get::<_, bool>(0);
        ensure!(
            absent,
            "{} 대상 테이블 또는 메타데이터가 이미 있습니다.",
            p.name()
        );
    }
    Ok(())
}

fn fingerprint(db: &mut impl GenericClient, p: &Partition) -> Result<(u64, Vec<u8>)> {
    let sql = format!(
        "COPY (SELECT path_id,issued_date,changed_value,connection_status
        FROM ONLY {} ORDER BY path_id,issued_date) TO STDOUT WITH (FORMAT text, ENCODING 'UTF8')",
        p.relation()
    );
    let mut digest = Sha256::new();
    let bytes = io::copy(&mut db.copy_out(&sql)?, &mut digest)?;
    Ok((bytes, digest.finalize().to_vec()))
}

#[test]
#[ignore = "opt-in BMS verification with a mandatory outer rollback"]
fn rollback_copy() -> Result<()> {
    let host = env::var("DBMT_BMS_HOST")?.parse::<std::net::Ipv4Addr>()?;
    ensure!(host.is_private(), "사설망 주소가 필요합니다.");
    let days = env::var("DBMT_BMS_DAYS")?;
    let selected: Vec<String> = days.split(',').map(str::to_owned).collect();
    ensure!(
        selected.len() == 2,
        "서로 다른 PH 파티션 두 개를 지정하세요."
    );
    let first = Partition::parse(&selected[0])?;
    let last = Partition::parse(&selected[1])?;
    let profile = Profile {
        name: "BMS rollback test".into(),
        route: Route::Copy {
            source: endpoint(&host.to_string(), 5446, "bms93"),
            target: endpoint(&host.to_string(), 5445, "bms30"),
        },
    };
    let mut run = Run {
        id: uuid::Uuid::new_v4().to_string(),
        profile,
        scope: Scope {
            start: first.date,
            end: last.date,
            kinds: vec![Kind::PH],
        },
        selected,
        completed: Default::default(),
        archive_id: None,
        bytes: 0,
        elapsed: 0.0,
        status: Status::Running,
        message: String::new(),
        updated: String::new(),
    };
    let plan = run.plan()?;
    let secret: Secret = serde_json::from_reader(io::stdin().lock())
        .map_err(|_| anyhow::anyhow!("연결 인증 입력 오류"))?;
    let Transfer::Copy {
        mut source,
        mut target,
    } = Transfer::open(&run, &secret, &plan, &Job::new("run"))?
    else {
        unreachable!()
    };
    drop(secret);
    for (db, name, version) in [(&mut source, "bms93", 903), (&mut target, "bms30", 1600)] {
        let row = db.query_one(
            "SELECT current_database()::text, current_user::text,
            current_setting('server_version_num')::int / 100, current_setting('is_superuser'),
            current_setting('transaction_read_only')",
            &[],
        )?;
        ensure!(
            row.get::<_, &str>(0) == name
                && row.get::<_, &str>(1) == "migtool"
                && row.get::<_, i32>(2) == version
                && row.get::<_, &str>(3) == "off"
                && (name != "bms93" || row.get::<_, &str>(4) == "on"),
            "연결 대상이나 권한 불일치"
        );
        db.batch_execute("SET statement_timeout=300000; SET lock_timeout=3000")?;
    }
    verify_empty(&mut target, &plan)?;
    for p in &plan {
        let rows = count(&mut source, p)?;
        ensure!((1..=8_000_000).contains(&rows), "시험 행 수 범위 초과");
        println!("{} source read-only rows={rows}", p.name());
    }
    {
        let mut tx = target.transaction()?;
        tx.batch_execute("SET LOCAL idle_in_transaction_session_timeout='6min'")?;
        verify_empty(&mut tx, &plan)?;
        let mut transfer = Transfer::Copy { source, target: tx };
        let store = Store::open(Path::new(":memory:"))?;
        let first_job = Job::new("run");
        let interrupted = run_plan(&mut transfer, &mut run, &plan, &first_job, |run| {
            store.save(run)?;
            first_job.stop();
            Ok(())
        });
        ensure!(
            interrupted.is_err() && first_job.stopped() && run.completed.len() == 1,
            "첫 체크포인트에서 중지하지 못했습니다."
        );
        println!("first partition checkpoint={:?}, stopped", run.completed);
        run.status = Status::Stopped;
        store.save(&mut run)?;
        let mut resumed = store.resumable(&run.id)?;
        run_plan(&mut transfer, &mut resumed, &plan, &Job::new("run"), |r| {
            store.save(r)
        })?;
        let Transfer::Copy {
            mut source,
            target: mut outer,
        } = transfer
        else {
            unreachable!()
        };
        for p in &plan {
            let rows = count(&mut outer, p)?;
            ensure!(
                rows == count(&mut source, p)? && resumed.completed.get(&p.name()) == Some(&rows),
                "행 수 불일치"
            );
            let original = fingerprint(&mut source, p)?;
            ensure!(
                original == fingerprint(&mut outer, p)?,
                "전체 데이터 지문 불일치"
            );
            println!(
                "{} source=target=checkpoint={rows} text_bytes={} sha256_match=true",
                p.name(),
                original.0
            );
        }
        outer.rollback()?;
    }
    verify_empty(&mut target, &plan)?;
    println!("ROLLBACK verified, zero test tables or metadata");
    Ok(())
}
