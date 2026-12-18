use std::{
    io::{self, Read},
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, AtomicU64, Ordering},
    },
    thread,
    time::{Duration, Instant},
};

use anyhow::{Result, ensure};
use postgres::CancelToken;
use postgres_native_tls::MakeTlsConnector;
use serde::Serialize;

#[derive(Clone, Serialize, Default)]
pub struct Progress {
    phase: &'static str,
    pub partition: String,
    pub done: usize,
    pub total: usize,
    pub bytes: u64,
    pub run_id: Option<String>,
    pub rows: u64,
    pub elapsed: f64,
}

pub struct Job {
    started: Instant,
    progress: Mutex<Progress>,
    bytes: AtomicU64,
    cancelled: AtomicBool,
    connections: Mutex<Vec<(CancelToken, MakeTlsConnector)>>,
}

impl Job {
    pub fn new(phase: &'static str) -> Arc<Self> {
        Arc::new(Self {
            started: Instant::now(),
            progress: Mutex::new(Progress {
                phase,
                ..Default::default()
            }),
            bytes: AtomicU64::new(0),
            cancelled: AtomicBool::new(false),
            connections: Mutex::new(Vec::new()),
        })
    }

    pub fn update(&self, change: impl FnOnce(&mut Progress)) {
        change(&mut self.progress.lock().unwrap());
    }

    pub fn snapshot(&self) -> Progress {
        let mut progress = self.progress.lock().unwrap().clone();
        progress.bytes = self.bytes.load(Ordering::Relaxed);
        progress.elapsed = self.started.elapsed().as_secs_f64();
        if self.stopped() {
            progress.phase = "stopping";
        }
        progress
    }

    pub fn track(&self, token: CancelToken, tls: MakeTlsConnector) -> Result<()> {
        let mut connections = self.connections.lock().unwrap();
        self.check()?;
        connections.push((token, tls));
        Ok(())
    }

    pub fn stop(self: &Arc<Self>) {
        if self.cancelled.swap(true, Ordering::AcqRel) {
            return;
        }
        for (token, tls) in self.connections.lock().unwrap().clone() {
            let job = Arc::downgrade(self);
            thread::spawn(move || {
                while job.strong_count() > 0 {
                    let _ = token.cancel_query(tls.clone());
                    thread::sleep(Duration::from_millis(300));
                }
            });
        }
    }

    pub fn stopped(&self) -> bool {
        self.cancelled.load(Ordering::Acquire)
    }

    pub fn check(&self) -> Result<()> {
        ensure!(!self.stopped(), "중지했습니다.");
        Ok(())
    }

    pub fn meter<R: Read>(&self, reader: R) -> impl Read {
        Meter { job: self, reader }
    }
}

struct Meter<'a, R> {
    job: &'a Job,
    reader: R,
}

impl<R: Read> Read for Meter<'_, R> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if self.job.stopped() {
            return Err(io::Error::other("중지했습니다."));
        }
        let n = self.reader.read(buf)?;
        self.job.bytes.fetch_add(n as u64, Ordering::Relaxed);
        Ok(n)
    }
}
