use anyhow::{Result, ensure};
use chrono::Months;
use postgres::Transaction;
use serde::{Deserialize, Serialize};

use crate::domain::{Kind, Partition};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Column {
    pub name: String,
    pub data_type: String,
    pub nullable: bool,
}

fn supported_type(data_type: &str) -> bool {
    match data_type {
        "smallint"
        | "integer"
        | "bigint"
        | "real"
        | "double precision"
        | "numeric"
        | "text"
        | "character varying"
        | "boolean"
        | "timestamp without time zone" => true,
        _ => ["character varying(", "character("].iter().any(|prefix| {
            data_type
                .strip_prefix(prefix)
                .and_then(|s| s.strip_suffix(')'))
                .is_some_and(|s| {
                    s.len() <= 8
                        && !s.starts_with('0')
                        && s.bytes().all(|b| b.is_ascii_digit())
                        && matches!(s.parse::<u32>(), Ok(1..=10_485_760))
                })
        }),
    }
}

pub fn validate(kind: Kind, columns: &[Column]) -> Result<()> {
    let names = columns.iter().map(|col| col.name.as_str());
    ensure!(
        names.eq(kind.columns().iter().copied()),
        "{} 열 목록이 일치하지 않습니다.",
        kind.table()
    );
    for col in columns {
        let valid = match col.name.as_str() {
            "issued_date" if kind == Kind::ED => col.data_type == "timestamp without time zone",
            "issued_date" => col.data_type == "bigint",
            _ => supported_type(&col.data_type),
        };
        ensure!(
            valid,
            "{}.{} 열 형식을 지원하지 않습니다.",
            kind.table(),
            col.name
        );
    }
    Ok(())
}

fn read_columns(tx: &mut Transaction<'_>, kind: Kind, name: &str) -> Result<Vec<Column>> {
    let rows = tx.query(
        "SELECT a.attname::text, pg_catalog.format_type(a.atttypid, a.atttypmod), NOT a.attnotnull
         FROM pg_catalog.pg_class c
         JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
         JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
         WHERE n.nspname = 'public' AND c.relname = $1 AND c.relkind = 'r'
           AND a.attnum > 0 AND NOT a.attisdropped",
        &[&name],
    )?;
    let mut cols = Vec::with_capacity(rows.len());
    for row in rows {
        cols.push(Column {
            name: row.try_get(0)?,
            data_type: row.try_get(1)?,
            nullable: row.try_get(2)?,
        });
    }
    cols.sort_by_key(|col| kind.columns().iter().position(|name| *name == col.name));
    validate(kind, &cols)?;
    Ok(cols)
}

pub fn columns(tx: &mut Transaction<'_>, p: &Partition) -> Result<Vec<Column>> {
    tx.batch_execute(&format!(
        "LOCK TABLE ONLY {} IN ACCESS SHARE MODE",
        p.relation()
    ))?;
    let name = p.name();
    let child = tx.query_opt(
        "SELECT 1 FROM pg_catalog.pg_inherits i
        JOIN pg_catalog.pg_class c ON i.inhparent=c.oid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname=$1 LIMIT 1",
        &[&name],
    )?;
    ensure!(child.is_none(), "{name} 하위에 다른 파티션이 있습니다.");
    if exists(tx, "partition_table_info")? {
        check_metadata(tx, p)?;
    }
    read_columns(tx, p.kind, &name)
}

fn exists(tx: &mut Transaction<'_>, name: &str) -> Result<bool> {
    let relation = tx.query_opt(
        "SELECT 1 FROM pg_catalog.pg_class c
         JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relname = $1 AND c.relkind = 'r'",
        &[&name],
    )?;
    Ok(relation.is_some())
}

fn create_parent(tx: &mut Transaction<'_>, kind: Kind, columns: &[Column]) -> Result<()> {
    let parent = kind.table();
    let definitions = columns
        .iter()
        .map(|col| {
            let required = if col.nullable { "" } else { " NOT NULL" };
            format!(r#""{}" {}{required}"#, col.name, col.data_type)
        })
        .collect::<Vec<_>>()
        .join(", ");
    let (id, secondary) = if kind == Kind::ED {
        ("sensor_id", "station_id")
    } else {
        ("path_id", "path_id")
    };
    tx.batch_execute(&format!(
        r#"
        CREATE TABLE "public"."{parent}" ({definitions});
        CREATE INDEX "{parent}_{id}_date" ON "public"."{parent}" ("{id}", "issued_date");
        CREATE INDEX "{parent}_{secondary}_idx" ON "public"."{parent}" ("{secondary}");
    "#
    ))?;
    if kind.daily() {
        tx.batch_execute(&format!(
            r#"
            CREATE FUNCTION "public"."{parent}_partition_insert"() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $route$
            DECLARE
                stamp timestamp := to_timestamp(NEW.issued_date / 1000) AT TIME ZONE 'Asia/Seoul';
                child text := '{parent}_' || to_char(stamp, 'YYMMDD');
            BEGIN
                EXECUTE format('INSERT INTO %I.%I VALUES ($1.*)', 'public', child) USING NEW;
                RETURN NULL;
            END;
            $route$;
            CREATE TRIGGER "insert_{parent}_trigger" BEFORE INSERT ON "public"."{parent}"
                FOR EACH ROW EXECUTE PROCEDURE "public"."{parent}_partition_insert"();
        "#
        ))?;
    }
    Ok(())
}

fn create_partition(tx: &mut Transaction<'_>, p: &Partition) -> Result<()> {
    let name = p.name();
    let parent = p.kind.table();
    let (start, end) = p.bounds();
    let (lower, upper) = if p.kind == Kind::ED {
        (
            format!("TIMESTAMP '{}'", p.date),
            format!("TIMESTAMP '{}'", p.date + Months::new(1)),
        )
    } else {
        (start.to_string(), (end + 1).to_string())
    };
    let keys = p.kind.pk().join(", ");
    tx.batch_execute(&format!(r#"
        CREATE TABLE "public"."{name}" (
            CONSTRAINT "{name}_pkey" PRIMARY KEY ({keys}),
            CONSTRAINT "{name}_issued_date_check" CHECK ("issued_date" >= {lower} AND "issued_date" < {upper})
        ) INHERITS ("public"."{parent}");
    "#))?;
    if !p.kind.daily() {
        let cols = p.kind.columns().join(", ");
        let values = p.kind.columns().join(", NEW.");
        tx.batch_execute(&format!(
            r#"
            CREATE RULE "rule_{name}" AS ON INSERT TO "public"."{parent}"
            WHERE NEW."issued_date" >= {lower} AND NEW."issued_date" < {upper}
            DO INSTEAD INSERT INTO "public"."{name}" ({cols}) VALUES (NEW.{values});
        "#
        ))?;
    }
    let index = if p.kind == Kind::RT {
        format!(r#"CREATE INDEX "{name}_idx" ON "public"."{name}" ("path_id", "issued_date")"#)
    } else {
        format!(r#"CLUSTER "public"."{name}" USING "{name}_pkey""#)
    };
    tx.batch_execute(&index)?;
    Ok(())
}

fn check_metadata(tx: &mut Transaction<'_>, p: &Partition) -> Result<bool> {
    let name = p.name();
    let (start, end) = p.bounds();
    let entry = tx.query_opt(
        "SELECT table_data = $2 AND from_date = $3 AND to_date = $4 AND use_flag
         FROM ONLY public.partition_table_info WHERE table_name = $1",
        &[&name, &p.kind.code(), &start, &end],
    )?;
    let Some(row) = entry else { return Ok(false) };
    ensure!(
        row.try_get::<_, bool>(0)?,
        "{name} 유형·한국 시간 범위·사용 여부가 일치하지 않습니다."
    );
    Ok(true)
}

fn record_partition(tx: &mut Transaction<'_>, p: &Partition) -> Result<()> {
    let name = p.name();
    let (start, end) = p.bounds();
    let code = p.kind.code();
    if !exists(tx, "partition_table_info")? {
        tx.batch_execute(
            "CREATE TABLE public.partition_table_info (
                table_name varchar(100) NOT NULL, table_data varchar(10) NOT NULL,
                from_date bigint NOT NULL, to_date bigint NOT NULL,
                use_flag boolean NOT NULL, save_date timestamp NOT NULL,
                cluster_index boolean DEFAULT false
            )",
        )?;
    }
    if !check_metadata(tx, p)? {
        tx.execute(
            "INSERT INTO public.partition_table_info
             (table_name, table_data, from_date, to_date, use_flag, save_date, cluster_index)
             VALUES ($1, $2, $3, $4, true, CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul', $5)",
            &[&name, &code, &start, &end, &(p.kind != Kind::RT)],
        )?;
    }
    Ok(())
}

fn check_existing_partition(
    tx: &mut Transaction<'_>,
    p: &Partition,
    columns: &[Column],
) -> Result<()> {
    let name = p.name();
    tx.batch_execute(&format!(
        "LOCK TABLE ONLY {} IN SHARE ROW EXCLUSIVE MODE",
        p.relation()
    ))?;
    let actual = read_columns(tx, p.kind, &name)?;
    let compatible = actual.iter().zip(columns).all(|(target, source)| {
        target.data_type == source.data_type
            && (target.nullable == source.nullable
                || (!target.nullable && p.kind.pk().contains(&source.name.as_str())))
    });
    ensure!(compatible, "{name} 대상 테이블 구조가 다릅니다.");
    let inherited = tx.query_opt(
        "SELECT parent.relname = $2 AND parent.relnamespace = child.relnamespace
         FROM pg_catalog.pg_class child
         JOIN pg_catalog.pg_namespace n ON n.oid = child.relnamespace
         JOIN pg_catalog.pg_inherits i ON i.inhrelid = child.oid
         JOIN pg_catalog.pg_class parent ON parent.oid = i.inhparent
         WHERE n.nspname = 'public' AND child.relname = $1
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_inherits WHERE inhparent = child.oid)",
        &[&name, &p.kind.table()],
    )?;
    ensure!(
        inherited.is_some_and(|row| row.get::<_, bool>(0)),
        "{name} 대상 상속 구조가 다릅니다."
    );
    let triggers = tx.query(
        "SELECT 1 FROM pg_catalog.pg_trigger t
         JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid
         JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relname = $1
           AND NOT t.tgisinternal AND t.tgenabled <> 'D'",
        &[&name],
    )?;
    ensure!(
        triggers.is_empty(),
        "{name} 대상에 사용자 트리거가 있어 이관을 중단합니다."
    );
    Ok(())
}

pub fn prepare(tx: &mut Transaction<'_>, p: &Partition, columns: &[Column]) -> Result<()> {
    let name = p.name();
    let parent = p.kind.table();
    validate(p.kind, columns)?;
    let present = exists(tx, &name)?;
    if exists(tx, parent)? {
        tx.batch_execute(&format!(
            r#"LOCK TABLE ONLY "public"."{parent}" IN ACCESS SHARE MODE"#
        ))?;
        let actual = read_columns(tx, p.kind, parent)?;
        ensure!(actual == columns, "{parent} 부모 테이블 구조가 다릅니다.");
    } else {
        ensure!(!present, "{name} 대상 부모 테이블이 없습니다.");
        create_parent(tx, p.kind, columns)?;
    }
    if present {
        check_existing_partition(tx, p, columns)?;
    } else {
        create_partition(tx, p)?;
    }
    record_partition(tx, p)
}

#[cfg(test)]
mod tests;
