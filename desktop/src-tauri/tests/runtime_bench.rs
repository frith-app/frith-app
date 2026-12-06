//! Runtime benchmarks for Frith Desktop, read by `scripts/bench_desktop.py`.
//!
//! Ignored by default. Run with the release profile so the numbers reflect what ships:
//!
//!     cargo test --release --test runtime_bench -- --ignored --nocapture --test-threads 1
//!
//! Each test prints one `BENCH_JSON {...}` line on stderr. The Python driver collects them,
//! adds process-level numbers (binary size, idle RSS, hwprobe latency) and compares against
//! `scripts/bench_baseline.json`. The asserts here are only loose sanity guards; the real
//! regression thresholds live in the baseline file.

use std::path::PathBuf;
use std::time::{Duration, Instant};

use frith_desktop_lib::db::MirrorDb;
use frith_desktop_lib::gateway;
use frith_desktop_lib::setup::SetupPhase;
use frith_desktop_lib::state::AppState;
use serde_json::json;

const COOKIE: &str = "frith_desktop";

fn emit(name: &str, v: serde_json::Value) {
    eprintln!("BENCH_JSON {}", json!({ "bench": name, "values": v }));
}

fn pct(samples: &mut [Duration], p: usize) -> f64 {
    samples.sort();
    let i = ((samples.len() * p) / 100).min(samples.len() - 1);
    samples[i].as_secs_f64() * 1000.0
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

fn static_dir() -> PathBuf {
    let d = tempfile::tempdir().unwrap().keep();
    std::fs::write(d.join("index.html"), "<html><body>bench</body></html>").unwrap();
    d
}

fn client() -> reqwest::Client {
    reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(20))
        .build()
        .unwrap()
}

/// Gateway boot: AppState (config + SQLite mirror open) + bind + first authorized response.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
#[ignore]
async fn gateway_boot() {
    let http = client();
    let mut samples = Vec::new();
    for _ in 0..7 {
        let data = tempfile::tempdir().unwrap();
        let t0 = Instant::now();
        let state = AppState::new(data.path().to_path_buf(), static_dir()).unwrap();
        let port = gateway::start_server(state.clone()).await.unwrap();
        let res = http
            .get(format!("http://127.0.0.1:{port}/_desktop/status"))
            .header("Cookie", format!("{COOKIE}={}", state.auth_token))
            .send()
            .await
            .unwrap();
        assert!(res.status().is_success(), "status {}", res.status());
        samples.push(t0.elapsed());
    }
    let p50 = pct(&mut samples, 50);
    emit("gateway_boot", json!({ "gateway_boot_ms_p50": p50, "gateway_boot_ms_max": pct(&mut samples, 100) }));
    assert!(p50 < 500.0, "gateway boot p50 {p50} ms");
}

const SYL: &[&str] = &[
    "ka", "ro", "mi", "ten", "sul", "vor", "ad", "lin", "qu", "es", "tor", "bra", "nel", "fi", "gom",
    "ush", "pa", "dre", "zo", "wim", "cal", "ith", "ser", "ob",
];

fn word(n: usize) -> String {
    let l = SYL.len();
    let n = n % l.pow(3);
    format!("{}{}{}", SYL[n % l], SYL[(n / l) % l], SYL[(n / l / l) % l])
}

fn sentence(seed: usize, len: usize) -> String {
    (0..len)
        .map(|i| word(seed.wrapping_mul(2654435761).wrapping_add(i.wrapping_mul(40503)) >> 3))
        .collect::<Vec<_>>()
        .join(" ")
}

/// Offline history search over a 200-chat mirror (a typical personal history).
#[test]
#[ignore]
fn fts_search_200_chats() {
    let dir = tempfile::tempdir().unwrap();
    let db = MirrorDb::open(dir.path(), 16).unwrap();
    for c in 0..200 {
        let messages: Vec<_> = (0..12)
            .map(|m| {
                let text = if c % 17 == 0 && m == 0 {
                    format!("{} airplane 量子力学 sqlite mirror", sentence(c * 31 + m, 36))
                } else {
                    sentence(c * 31 + m, 40)
                };
                json!({ "id": format!("m{c}_{m}"), "role": if m % 2 == 0 { "user" } else { "assistant" }, "text": text })
            })
            .collect();
        db.upsert_chat(&json!({
            "id": format!("chat_{c:04}"), "title": format!("Chat {c} {}", sentence(c, 4)),
            "profile": "normal", "created": 1.7e12 + c as f64, "updated": 1.7e12 + c as f64,
            "rev": 1, "messages": messages,
        }))
        .unwrap();
    }
    let (w1, w2) = (word(1234), word(9876));
    let queries = ["airplane", "sqlite mirror", "量子力学", w1.as_str(), w2.as_str()];
    for q in queries {
        db.search_all(q, 20);
    }
    let mut samples = Vec::new();
    for i in 0..500 {
        let t = Instant::now();
        let _ = db.search_all(queries[i % queries.len()], 20);
        samples.push(t.elapsed());
    }
    let p50 = pct(&mut samples, 50);
    let p95 = pct(&mut samples, 95);
    emit("fts_search_200", json!({ "fts200_ms_p50": p50, "fts200_ms_p95": p95 }));
    assert!(p50 < 5.0, "fts p50 {p50} ms");
}

/// Wizard start (pre-warm → ready) and the gateway's overhead proxying `/api/setup/state`
/// compared with calling setup_server.py directly.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
#[ignore]
async fn setup_proxy_overhead() {
    // Point the setup manager at this checkout; pre-warm never bootstraps a venv.
    std::env::set_var("FRITH_APP_DIR", repo_root());
    std::env::set_var("FRITH_DESKTOP_NO_PREWARM", "1");
    let data = tempfile::tempdir().unwrap();
    let state = AppState::new(data.path().to_path_buf(), static_dir()).unwrap();
    let gw_port = gateway::start_server(state.clone()).await.unwrap();

    let t0 = Instant::now();
    state.setup.prewarm();
    let mut left_starting = false;
    while state.setup.snapshot().phase != SetupPhase::Ready {
        let snap = state.setup.snapshot();
        assert_ne!(snap.phase, SetupPhase::Error, "{snap:?}");
        // Pre-warm drops back to Idle (no error) when it finds no wizard files or no Python 3.11+.
        if snap.phase == SetupPhase::Idle && (left_starting || t0.elapsed() > Duration::from_secs(2)) {
            panic!(
                "pre-warm went idle without starting the wizard: plan={:?} snapshot={snap:?} PATH={:?}",
                state.setup.plan_launch().map(|p| p.wizard_dir),
                std::env::var("PATH").unwrap_or_default()
            );
        }
        left_starting |= snap.phase == SetupPhase::Starting;
        assert!(t0.elapsed() < Duration::from_secs(30), "setup server never became ready: {snap:?}");
        tokio::time::sleep(Duration::from_millis(2)).await;
    }
    let ready_ms = t0.elapsed().as_secs_f64() * 1000.0;
    let (sp, token) = state.setup.endpoint().expect("endpoint");
    let http = client();
    let direct_url = format!("http://127.0.0.1:{sp}/api/setup/state");
    let gw_url = format!("http://127.0.0.1:{gw_port}/api/setup/state");
    let cookie = format!("{COOKIE}={}", state.auth_token);

    // First state call waits for the background hardware probe.
    let t1 = Instant::now();
    let first = http.get(&direct_url).header("X-Setup-Token", &token).send().await.unwrap();
    assert!(first.status().is_success());
    let _ = first.bytes().await;
    let first_state_ms = ready_ms + t1.elapsed().as_secs_f64() * 1000.0;

    let mut direct = Vec::new();
    let mut via_gw = Vec::new();
    for _ in 0..60 {
        let t = Instant::now();
        let r = http.get(&direct_url).header("X-Setup-Token", &token).send().await.unwrap();
        let _ = r.bytes().await;
        direct.push(t.elapsed());
        let t = Instant::now();
        let r = http.get(&gw_url).header("Cookie", &cookie).send().await.unwrap();
        assert!(r.status().is_success(), "gateway proxy status {}", r.status());
        let _ = r.bytes().await;
        via_gw.push(t.elapsed());
    }
    let d50 = pct(&mut direct, 50);
    let g50 = pct(&mut via_gw, 50);
    state.setup.stop();
    emit(
        "setup_proxy",
        json!({
            "setup_ready_ms": ready_ms,
            "setup_first_state_ms": first_state_ms,
            "setup_state_direct_ms_p50": d50,
            "setup_state_gateway_ms_p50": g50,
            "setup_proxy_overhead_ms_p50": (g50 - d50).max(0.0),
        }),
    );
}
