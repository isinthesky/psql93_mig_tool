use anyhow::{Context, Result, bail, ensure};
use chrono::{Datelike, Days, Months, NaiveDate};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::PathBuf,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub enum Kind {
    PH,
    PS,
    TH,
    ED,
    RT,
}

impl Kind {
    pub const ALL: [Self; 5] = [Self::PH, Self::PS, Self::TH, Self::ED, Self::RT];

    pub fn code(self) -> &'static str {
        match self {
            Self::PH => "PH",
            Self::PS => "PS",
            Self::TH => "TH",
            Self::ED => "ED",
            Self::RT => "RT",
        }
    }

    pub fn table(self) -> &'static str {
        match self {
            Self::PH => "point_history",
            Self::PS => "point_sec_history",
            Self::TH => "trend_history",
            Self::ED => "energy_display",
            Self::RT => "running_time_history",
        }
    }

    pub fn daily(self) -> bool {
        matches!(self, Self::PH | Self::PS)
    }

    pub fn columns(self) -> &'static [&'static str] {
        match self {
            Self::PH | Self::PS | Self::TH => &[
                "path_id",
                "issued_date",
                "changed_value",
                "connection_status",
            ],
            Self::ED => &[
                "sensor_id",
                "issued_date",
                "station_id",
                "value",
                "co2",
                "cost",
            ],
            Self::RT => &[
                "path_id",
                "issued_date",
                "save_type",
                "checked_time",
                "running_time",
                "accu_time",
                "running_count",
                "eng_value",
                "eng_accu_value",
                "previous_weight_value",
            ],
        }
    }

    pub fn pk(self) -> &'static [&'static str] {
        match self {
            Self::PH | Self::PS | Self::TH => &["path_id", "issued_date"],
            Self::ED => &["sensor_id", "issued_date"],
            Self::RT => &["path_id", "issued_date", "save_type"],
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Partition {
    pub date: NaiveDate,
    pub kind: Kind,
}

impl Partition {
    pub fn parse(name: &str) -> Result<Self> {
        let (base, suffix) = name.rsplit_once('_').context("파티션 이름 오류")?;
        let kind = Kind::ALL
            .into_iter()
            .find(|k| k.table() == base)
            .context("지원하지 않는 테이블입니다.")?;
        let digits = if kind.daily() { 6 } else { 4 };
        ensure!(
            suffix.len() == digits && suffix.bytes().all(|b| b.is_ascii_digit()),
            "파티션 날짜 형식 오류"
        );
        let day = if kind.daily() { "" } else { "01" };
        let date = NaiveDate::parse_from_str(&format!("20{suffix}{day}"), "%Y%m%d")
            .context("존재하지 않는 날짜입니다.")?;
        Ok(Self { date, kind })
    }

    pub fn name(&self) -> String {
        let fmt = if self.kind.daily() { "%y%m%d" } else { "%y%m" };
        format!("{}_{}", self.kind.table(), self.date.format(fmt))
    }

    pub fn relation(&self) -> String {
        format!(r#""public"."{}""#, self.name())
    }

    pub fn bounds(&self) -> (i64, i64) {
        let next = if self.kind.daily() {
            self.date + Days::new(1)
        } else {
            self.date + Months::new(1)
        };
        let midnight_kst = |day: NaiveDate| {
            day.and_hms_opt(0, 0, 0)
                .unwrap()
                .and_utc()
                .timestamp_millis()
                - 9 * 3_600_000
        };
        (midnight_kst(self.date), midnight_kst(next) - 1)
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Endpoint {
    pub host: String,
    pub port: u16,
    pub database: String,
    pub user: String,
    pub tls: bool,
}

impl Endpoint {
    pub fn validate(&self) -> Result<()> {
        ensure!(
            self.port != 0
                && !self.host.contains(['/', '\\', ','])
                && [&self.host, &self.database, &self.user]
                    .iter()
                    .all(|v| !v.trim().is_empty() && !v.contains(char::is_control)),
            "호스트, 포트, DB 이름과 사용자를 확인하세요."
        );
        Ok(())
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(tag = "mode", rename_all = "lowercase")]
pub enum Route {
    Copy { source: Endpoint, target: Endpoint },
    Export { source: Endpoint, folder: PathBuf },
    Import { folder: PathBuf, target: Endpoint },
}

#[derive(Clone, Serialize, Deserialize)]
pub struct Profile {
    pub name: String,
    #[serde(flatten)]
    pub route: Route,
}

impl Profile {
    pub fn validate(&self) -> Result<()> {
        ensure!(
            !self.name.trim().is_empty()
                && self.name.len() <= 255
                && !self.name.contains(char::is_control),
            "프로필 이름을 확인하세요."
        );
        match &self.route {
            Route::Copy { source, target } => {
                source.validate()?;
                target.validate()?;
                ensure!(
                    !(source.host.eq_ignore_ascii_case(&target.host)
                        && source.port == target.port
                        && source.database == target.database),
                    "원본과 대상이 같은 데이터베이스입니다."
                );
            }
            Route::Export {
                source: endpoint,
                folder,
            }
            | Route::Import {
                target: endpoint,
                folder,
            } => {
                endpoint.validate()?;
                ensure!(
                    folder.is_absolute(),
                    "아카이브 폴더의 절대 경로가 필요합니다."
                );
            }
        }
        Ok(())
    }
}

#[derive(Deserialize, Default)]
pub struct Secret {
    pub source: String,
    pub target: String,
    pub passphrase: String,
}

#[derive(Clone, Serialize, Deserialize)]
pub struct Scope {
    pub start: NaiveDate,
    pub end: NaiveDate,
    pub kinds: Vec<Kind>,
}

impl Scope {
    pub fn validate(&self) -> Result<()> {
        ensure!(
            self.start <= self.end && self.start.year() >= 2000 && self.end.year() < 2100,
            "2000~2099년 안에서 시작일과 종료일을 확인하세요."
        );
        ensure!(
            !self.kinds.is_empty()
                && self.kinds.len() == self.kinds.iter().collect::<BTreeSet<_>>().len(),
            "테이블 유형을 중복 없이 선택하세요."
        );
        Ok(())
    }

    pub fn contains(&self, p: &Partition) -> bool {
        let first = if p.kind.daily() {
            self.start
        } else {
            self.start.with_day(1).unwrap()
        };
        self.kinds.contains(&p.kind) && (first..=self.end).contains(&p.date)
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Status {
    Running,
    Stopped,
    Failed,
    Completed,
}

#[derive(Clone, Serialize, Deserialize)]
pub struct Run {
    pub id: String,
    pub profile: Profile,
    pub scope: Scope,
    pub selected: Vec<String>,
    pub completed: BTreeMap<String, u64>,
    pub archive_id: Option<String>,
    pub bytes: u64,
    pub elapsed: f64,
    pub status: Status,
    pub message: String,
    pub updated: String,
}

impl Run {
    pub fn plan(&self) -> Result<Vec<Partition>> {
        self.profile.validate()?;
        self.scope.validate()?;
        ensure!(
            matches!(self.profile.route, Route::Import { .. }) == self.archive_id.is_some(),
            "아카이브의 식별 정보가 올바르지 않습니다."
        );
        let names: BTreeSet<_> = self.selected.iter().collect();
        ensure!(
            !names.is_empty()
                && names.len() == self.selected.len()
                && self.completed.keys().all(|k| names.contains(k)),
            "작업 이력의 파티션 목록이 올바르지 않습니다."
        );
        let mut plan = Vec::new();
        for name in &self.selected {
            let p = Partition::parse(name)?;
            if !self.scope.contains(&p) {
                bail!("검색 범위를 벗어난 파티션입니다.")
            }
            plan.push(p);
        }
        Ok(plan)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strict_catalog_names_and_calendar() {
        for bad in [
            "public.point_history_240101",
            "trend_history_240101",
            "point_history_230229",
            "point_history_240101;",
            "unknown_240101",
            "energy_display_2400",
            "point_history_+10001",
        ] {
            assert!(Partition::parse(bad).is_err(), "{bad}");
        }
        let p = Partition::parse("point_history_240201").unwrap();
        assert_eq!(p.bounds(), (1706713200000, 1706799599999));
        assert_eq!(
            Partition::parse("energy_display_2402").unwrap().bounds().1,
            1709218799999
        );
        assert_eq!(
            Partition::parse("point_sec_history_991231")
                .unwrap()
                .date
                .year(),
            2099
        );
    }

    #[test]
    fn midmonth_scope_selects_whole_month_but_exact_days() {
        let scope = Scope {
            start: "2024-02-28".parse().unwrap(),
            end: "2024-03-02".parse().unwrap(),
            kinds: vec![Kind::PH, Kind::RT],
        };
        for name in [
            "running_time_history_2402",
            "running_time_history_2403",
            "point_history_240229",
        ] {
            assert!(scope.contains(&Partition::parse(name).unwrap()));
        }
        for name in [
            "point_history_240227",
            "running_time_history_2404",
            "energy_display_2402",
        ] {
            assert!(!scope.contains(&Partition::parse(name).unwrap()));
        }
    }
}
