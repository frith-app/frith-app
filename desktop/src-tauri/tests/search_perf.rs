//! Offline-search latency check for the SQLite FTS5 mirror.
//!
//! Ignored by default (it is a benchmark, not a correctness test). Run with the
//! release profile so the numbers reflect the shipped opt-level:
//!
//!     cargo test --release --test search_perf -- --ignored --nocapture
//!
//! Mirror: 2,000 chats x 12 messages (~24k messages, ~1M words). Measured on
//! an M-series Mac (2026-12): p50 ~1.7-1.8 ms at opt-level 3, ~1.7 ms with the
//! shipped profile (opt-level "z", libsqlite3-sys at 3), ~2.5 ms if SQLite is
//! also built at "z". The assert is a regression guard (p50 < 4 ms). Set
//! FRITH_PERF_CHATS=<n> to try other mirror sizes.

use std::time::{Duration, Instant};

use frith_desktop_lib::db::MirrorDb;
use serde_json::json;

/// Override with FRITH_PERF_CHATS=<n>.
fn chats() -> usize {
    std::env::var("FRITH_PERF_CHATS").ok().and_then(|v| v.parse().ok()).unwrap_or(2_000)
}
const MSGS_PER_CHAT: usize = 12;

const SYLLABLES: &[&str] = &[
    "ka", "ro", "mi", "ten", "sul", "vor", "ad", "lin", "qu", "es", "tor", "bra", "nel", "fi",
    "gom", "ush", "pa", "dre", "zo", "wim", "cal", "ith", "ser", "ob",
];

/// A pseudo-word from a ~13k-word vocabulary (3 syllables), so each word lands
/// in a few dozen messages, like real prose rather than a 24-word lorem ipsum.
fn word(n: usize) -> String {
    let n = n % (SYLLABLES.len().pow(3));
    let l = SYLLABLES.len();
    format!("{}{}{}", SYLLABLES[n % l], SYLLABLES[(n / l) % l], SYLLABLES[(n / l / l) % l])
}

fn sentence(seed: usize, len: usize) -> String {
    (0..len)
        .map(|i| word(seed.wrapping_mul(2654435761).wrapping_add(i.wrapping_mul(40503)) >> 3))
        .collect::<Vec<_>>()
        .join(" ")
}

#[test]
#[ignore]
fn fts_search_latency() {
    let dir = tempfile::tempdir().unwrap();
    let db = MirrorDb::open(dir.path(), 16).unwrap();
    let chats_n = chats();

    let t0 = Instant::now();
    for c in 0..chats_n {
        let messages: Vec<_> = (0..MSGS_PER_CHAT)
            .map(|m| {
                let role = if m % 2 == 0 { "user" } else { "assistant" };
                json!({
                    "id": format!("m{c}_{m}"),
                    "role": role,
                    "text": if c % 97 == 0 && m == 0 {
                        format!("{} airplane 量子力学 sqlite mirror", sentence(c * 31 + m, 36))
                    } else {
                        sentence(c * 31 + m, 40)
                    },
                })
            })
            .collect();
        db.upsert_chat(&json!({
            "id": format!("chat_{c:05}"),
            "title": format!("Chat {c} {}", sentence(c, 4)),
            "profile": "normal",
            "created": 1_700_000_000_000.0 + c as f64,
            "updated": 1_700_000_000_000.0 + c as f64,
            "rev": 1,
            "messages": messages,
        }))
        .unwrap();
    }
    eprintln!("seeded {chats_n} chats in {:?}", t0.elapsed());

    // Selective queries (what people type into history search): a rare English
    // word, a two-word phrase, CJK, and two vocabulary words (~dozens of hits).
    let w1 = word(1234);
    let w2 = word(9876);
    let queries = ["airplane", "sqlite mirror", "量子力学", w1.as_str(), w2.as_str()];
    // Warm the page cache and statement cache.
    for q in queries {
        assert!(!db.search_all(q, 20).is_empty(), "no hits for {q}");
    }

    let mut samples: Vec<Duration> = Vec::new();
    for i in 0..300 {
        let q = queries[i % queries.len()];
        let t = Instant::now();
        let hits = db.search_all(q, 20);
        samples.push(t.elapsed());
        assert!(!hits.is_empty());
    }
    samples.sort();
    let p50 = samples[samples.len() / 2];
    let p95 = samples[samples.len() * 95 / 100];
    eprintln!("search_all over {chats_n} chats: p50 {p50:?}  p95 {p95:?}");
    assert!(p50 < Duration::from_millis(4), "p50 {p50:?} >= 4 ms");
}
