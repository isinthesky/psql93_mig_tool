use super::*;
use postgres::{Client, NoTls};

fn sample(kind: Kind) -> Vec<Column> {
    let types: &[&str] = match kind {
        Kind::ED => &[
            "bigint",
            "timestamp without time zone",
            "character varying(20)",
            "double precision",
            "double precision",
            "double precision",
        ],
        Kind::RT => &[
            "integer",
            "bigint",
            "character varying(1)",
            "bigint",
            "bigint",
            "bigint",
            "integer",
            "real",
            "real",
            "integer",
        ],
        _ => &["bigint", "bigint", "character varying(100)", "boolean"],
    };
    kind.columns()
        .iter()
        .zip(types)
        .map(|(name, data_type)| Column {
            name: name.to_string(),
            data_type: data_type.to_string(),
            nullable: !kind.pk().contains(name),
        })
        .collect()
}

#[test]
fn accepts_bms_columns_and_rejects_untrusted_ddl() {
    for kind in Kind::ALL {
        assert!(validate(kind, &sample(kind)).is_ok());
    }
    for invalid in [
        "public.custom",
        "integer DEFAULT 1",
        "text); SELECT 1; --",
        "character varying(0)",
        "character varying(2), x text",
        "character varying(+3)",
    ] {
        let mut cols = sample(Kind::PH);
        cols[2].data_type = invalid.into();
        assert!(validate(Kind::PH, &cols).is_err());
    }
}

#[test]
fn rejects_wrong_date_type_missing_fields_and_mismatched_copy_order() {
    let mut cols = sample(Kind::PH);
    cols[1].data_type = "timestamp without time zone".into();
    assert!(validate(Kind::PH, &cols).is_err());
    let mut cols = sample(Kind::PH);
    cols.swap(0, 1);
    assert!(validate(Kind::PH, &cols).is_err());
    assert!(validate(Kind::PH, &sample(Kind::PH)[..3]).is_err());
}

#[test]
#[ignore = "일회용 로컬 PostgreSQL의 빈 dbmt_schema DB 필요"]
fn preserves_existing_partitions_and_routes_by_kst() -> Result<()> {
    let port: u16 = std::env::var("DBMT_TEST_TARGET_PORT")?.parse()?;
    let mut client = Client::configure()
        .host("127.0.0.1")
        .port(port)
        .user("dbmt")
        .password(std::env::var("DBMT_TEST_PASSWORD")?)
        .dbname("dbmt_schema")
        .connect(NoTls)?;
    let mut tx = client.transaction()?;
    tx.batch_execute(
        "SET LOCAL TIME ZONE 'UTC';
         CREATE SCHEMA shadow;
         SET LOCAL search_path = shadow,pg_catalog;
         CREATE TABLE shadow.point_history_240229 (wrong int);
         CREATE TABLE shadow.partition_table_info (wrong int);",
    )?;
    for (name, values) in [
        ("point_history_240229", "1, 1709132400000, 'val', false"),
        ("point_sec_history_240229", "1, 1709132400000, 'val', false"),
        ("trend_history_2402", "1, 1709218799999, 'val', false"),
        (
            "energy_display_2402",
            "1, '2024-02-29 23:59:59.999999', 'x', 1, 2, 3",
        ),
        (
            "running_time_history_2402",
            "1, 1709218799999, 'A', 1, 2, 3, 4, 5, 6, 7",
        ),
    ] {
        let p = Partition::parse(name)?;
        let parent = p.kind.table();
        let cols = sample(p.kind);
        prepare(&mut tx, &p, &cols)?;
        assert_eq!(columns(&mut tx, &p)?, cols);
        tx.batch_execute(&format!("INSERT INTO public.{parent} VALUES ({values})"))?;
        prepare(&mut tx, &p, &cols)?;
        for (table, expected) in [(name, 1), (parent, 0)] {
            let row = tx.query_one(&format!("SELECT COUNT(*) FROM ONLY public.{table}"), &[])?;
            assert_eq!(row.try_get::<_, i64>(0)?, expected, "{table}");
        }

        let mut wrong = cols.clone();
        wrong[0].data_type = "text".to_owned();
        assert!(prepare(&mut tx, &p, &wrong).is_err());
        for drift in [
            format!(
                "UPDATE public.partition_table_info SET to_date = 0 WHERE table_name = '{name}'"
            ),
            format!(
                "UPDATE public.partition_table_info SET use_flag = false WHERE table_name = '{name}'"
            ),
            format!("CREATE TABLE public.grandchild () INHERITS (public.{name})"),
            format!("ALTER TABLE public.{name} NO INHERIT public.{parent}"),
            format!(
                "CREATE TRIGGER extra BEFORE INSERT ON public.{name} FOR EACH ROW EXECUTE PROCEDURE public.point_history_partition_insert()"
            ),
        ] {
            let mut nested = tx.transaction()?;
            nested.batch_execute(&drift)?;
            if drift.starts_with("UPDATE") || drift.starts_with("CREATE TABLE") {
                assert!(columns(&mut nested, &p).is_err(), "{drift}");
            }
            assert!(prepare(&mut nested, &p, &cols).is_err(), "{drift}");
            nested.rollback()?;
        }
    }
    let row = tx.query_one(
        "SELECT COUNT(*) FROM public.partition_table_info WHERE to_date = 1709218799999",
        &[],
    )?;
    assert_eq!(row.try_get::<_, i64>(0)?, 5);
    tx.rollback()?;
    Ok(())
}
