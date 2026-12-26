//! kuyim-core — the hot-path core of the Kuyim audio engine.
//!
//! Deliberately **std-only** (no crates): the binary is built either by Cargo
//! (`cargo build --release`) or by a single `rustc -O` invocation on the
//! Hugging Face Space, with no crates.io access needed at deploy time.
//!
//! Subcommands (binary stdin/stdout unless noted):
//!   rank <query>                      stdin: US-separated track lines
//!                                     (id \x1f source \x1f music_score \x1f title \x1f artist)
//!                                     stdout: ranked 0-based indices, one per line.
//!                                     Port of legacy ranking.py + pin_exact_match,
//!                                     with the SoundCloud +20 provider bonus applied.
//!   enhance <sample_rate> <window_s>  stdin/stdout: f32le mono samples.
//!                                     DC-offset removal, loudest-window selection
//!                                     (prefix-sum energies, hop = sr/2), peak
//!                                     normalisation to 0.95. Port of legacy _enhance_cpu.
//!   wav <sample_rate>                 stdin: f32le mono -> stdout: WAV (PCM16 mono).
//!   clean-segment                     stdin/stdout: one MP3 HLS segment — drops the
//!                                     per-segment ID3v2 tag and Xing/Info/VBRI header
//!                                     frame so segments concatenate into one stream.
//!   bitrate <duration_s> <max_bytes>  stdout: chosen audio bitrate in kbps (integer)
//!                                     that keeps a transcode inside max_bytes.
//!   version                           stdout: crate version.
//!
//! Python mirrors every algorithm in providers/core_bridge.py fallbacks; the
//! shared test vectors in tests/vectors.txt must pass on both sides.

use std::collections::HashSet;
use std::env;
use std::io::{self, Read, Write};
use std::process::exit;

const US: char = '\u{1f}';

fn read_stdin() -> Vec<u8> {
    let mut buf = Vec::new();
    io::stdin()
        .read_to_end(&mut buf)
        .expect("failed to read stdin");
    buf
}

fn write_stdout(bytes: &[u8]) {
    let mut out = io::stdout();
    out.write_all(bytes).expect("failed to write stdout");
    out.flush().expect("failed to flush stdout");
}

// ---------------------------------------------------------------------------
// Ranking (port of legacy ranking.py — keep weights identical)
// ---------------------------------------------------------------------------

const VARIANT_WORDS: &[&str] = &[
    "remix", "rmx", "slowed", "reverb", "sped up", "speed up", "nightcore", "karaoke",
    "cover", "live", "mashup", "8d", "bass boosted", "acoustic", "instrumental",
    "extended", "radio edit", "edit", "demo", "unplugged", "remastered", "remaster",
];

struct Track {
    source: String,
    music_score: f64,
    title: String,
    artist: String,
}

/// Legacy normalize(): lowercase, de-punctuate, collapse whitespace.
fn normalize(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut last_was_space = true; // also trims the left edge
    for ch in text.to_lowercase().chars() {
        if ch.is_alphanumeric() {
            out.push(ch);
            last_was_space = false;
        } else if !last_was_space {
            out.push(' ');
            last_was_space = true;
        }
    }
    if out.ends_with(' ') {
        out.pop();
    }
    out
}

fn tokens(text: &str) -> HashSet<String> {
    normalize(text).split(' ').filter(|w| !w.is_empty()).map(|w| w.to_string()).collect()
}

fn is_word_char(ch: char) -> bool {
    ch.is_alphanumeric() || ch == '_'
}

/// Legacy variant_terms(): variant descriptors present at word boundaries.
fn variant_terms(normalized: &str) -> HashSet<String> {
    let chars: Vec<char> = normalized.chars().collect();
    let mut found = HashSet::new();
    for &variant in VARIANT_WORDS {
        let vlen = variant.chars().count();
        if vlen == 0 || vlen > chars.len() {
            continue;
        }
        let vchars: Vec<char> = variant.chars().collect();
        let mut i = 0usize;
        while i + vlen <= chars.len() {
            if chars[i..i + vlen] == vchars[..] {
                let before_ok = i == 0 || !is_word_char(chars[i - 1]);
                let after_ok = i + vlen == chars.len() || !is_word_char(chars[i + vlen]);
                if before_ok && after_ok {
                    found.insert(variant.to_string());
                }
            }
            i += 1;
        }
    }
    found
}

/// Count of legacy _NOISE_RE matches in a raw title (case-insensitive).
/// Implemented as bracket-segment + phrase scans; equivalent on real titles
/// to the legacy regex alternation and identical to the Python fallback.
fn noise_count(raw_title: &str) -> usize {
    let lower = raw_title.to_lowercase();
    let chars: Vec<char> = lower.chars().collect();
    // Mask bracket segments so the standalone-phrase scan below cannot
    // double-count "(official video)" as both bracket and phrase noise
    // (the legacy regex consumed each span once).
    let mut masked: Vec<char> = chars.clone();
    let mut count = 0usize;
    let mut i = 0usize;
    while i < chars.len() {
        let open = chars[i];
        if open == '(' || open == '[' {
            let close = if open == '(' { ')' } else { ']' };
            let start = i + 1;
            let mut j = start;
            while j < chars.len() && chars[j] != close {
                j += 1;
            }
            if j < chars.len() {
                let inner: String = chars[start..j].iter().collect::<String>().trim().split_whitespace().collect::<Vec<_>>().join(" ");
                let hit = if open == '[' {
                    matches!(inner.as_str(), "4k" | "hd" | "lyric" | "lyrics" | "official")
                } else {
                    matches!(
                        inner.as_str(),
                        "video" | "official video" | "music video" | "official music video"
                            | "lyric" | "lyrics" | "official" | "visualizer" | "visualiser"
                    )
                };
                if hit {
                    count += 1;
                }
                for k in i..=j {
                    masked[k] = ' ';
                }
                i = j;
            }
        }
        i += 1;
    }
    // Standalone "official audio" / "official video" outside brackets.
    let masked_str: String = masked.iter().collect();
    let words: Vec<&str> = masked_str.split(|c: char| !is_word_char(c)).filter(|w| !w.is_empty()).collect();
    for pair in words.windows(2) {
        if pair[0] == "official" && (pair[1] == "audio" || pair[1] == "video") {
            count += 1;
        }
    }
    count
}

fn relevance_score(query_norm: &str, query_tokens: &HashSet<String>, track: &Track) -> f64 {
    if query_tokens.is_empty() {
        return 0.0;
    }
    let title = normalize(&track.title);
    let artist = normalize(&track.artist);
    let combined = if artist.is_empty() {
        title.clone()
    } else if title.is_empty() {
        artist.clone()
    } else {
        format!("{} {}", artist, title)
    };
    let t_tokens = tokens(&track.title);
    let _ = t_tokens; // legacy computed it for symmetry; coverage uses combined below
    let c_tokens: HashSet<String> = combined.split(' ').filter(|w| !w.is_empty()).map(|w| w.to_string()).collect();
    let a_tokens = tokens(&track.artist);

    let mut score = 0.0f64;
    if query_norm == combined || query_norm == title {
        score += 100.0;
    } else if *query_tokens == c_tokens {
        score += 60.0;
    }

    let common = query_tokens.intersection(&c_tokens).count();
    let coverage = common as f64 / query_tokens.len() as f64;
    score += 45.0 * coverage;
    if coverage >= 1.0 {
        score += 12.0;
    }

    if !a_tokens.is_empty() {
        let overlap = query_tokens.intersection(&a_tokens).count() as f64 / a_tokens.len() as f64;
        score += 18.0 * overlap;
    }

    score -= 3.0 * noise_count(&track.title) as f64;
    let extra_count = c_tokens
        .iter()
        .filter(|tok| !query_tokens.contains(*tok) && !a_tokens.contains(*tok))
        .count();
    score -= (extra_count as f64 * 1.5).min(9.0);

    let q_variants = variant_terms(query_norm);
    let c_variants = variant_terms(&combined);
    let unrequested = c_variants.difference(&q_variants).count();
    if unrequested > 0 {
        score -= 15.0 * (unrequested.min(3) as f64);
    }
    let requested = c_variants.intersection(&q_variants).count();
    if requested > 0 {
        score += 10.0 * requested as f64;
    }

    score += 2.0 * track.music_score;
    score
}

fn is_exact_match(query_norm: &str, track: &Track) -> bool {
    if query_norm.is_empty() {
        return false;
    }
    let title = normalize(&track.title);
    let artist = normalize(&track.artist);
    let combined = if artist.is_empty() {
        title.clone()
    } else if title.is_empty() {
        artist.clone()
    } else {
        format!("{} {}", artist, title)
    };
    if query_norm == combined || query_norm == title {
        return true;
    }
    let q: HashSet<&str> = query_norm.split(' ').filter(|w| !w.is_empty()).collect();
    let c: HashSet<&str> = combined.split(' ').filter(|w| !w.is_empty()).collect();
    !q.is_empty() && q == c
}

fn rank(query: &str, tracks: &[Track]) -> Vec<usize> {
    let query_norm = normalize(query);
    let query_tokens = tokens(query);
    let mut scored: Vec<(usize, f64)> = tracks
        .iter()
        .enumerate()
        .map(|(idx, track)| {
            let mut total = relevance_score(&query_norm, &query_tokens, track);
            // Legacy _soundcloud_bonus: same song's SoundCloud copy outranks its
            // YouTube copy, while a clearly better YouTube match still wins.
            if track.source == "soundcloud" {
                total += 20.0;
            }
            (idx, total)
        })
        .collect();
    scored.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal).then(a.0.cmp(&b.0)));
    let mut order: Vec<usize> = scored.into_iter().map(|(idx, _)| idx).collect();

    // pin_exact_match(query, tracks, top=3) — legacy semantics: only the
    // FIRST exact match matters; if it is already inside the top-3,
    // nothing moves.
    let top = 3usize;
    if order.len() > top {
        for pos in 0..order.len() {
            if is_exact_match(&query_norm, &tracks[order[pos]]) {
                if pos >= top {
                    let idx = order.remove(pos);
                    order.insert(top - 1, idx);
                }
                break;
            }
        }
    }
    order
}

fn cmd_rank(query: &str) {
    let input = read_stdin();
    let raw = String::from_utf8_lossy(&input);
    let mut tracks: Vec<Track> = Vec::new();
    for line in raw.lines() {
        if line.is_empty() {
            continue;
        }
        let mut fields = line.split(US);
        let _id = fields.next().unwrap_or("");
        let source = fields.next().unwrap_or("").to_string();
        let music_score: f64 = fields.next().unwrap_or("0").parse().unwrap_or(0.0);
        let title = fields.next().unwrap_or("").to_string();
        let artist = fields.next().unwrap_or("").to_string();
        tracks.push(Track { source, music_score, title, artist });
    }
    let order = rank(query, &tracks);
    let mut out = String::new();
    for idx in order {
        out.push_str(&idx.to_string());
        out.push('\n');
    }
    write_stdout(out.as_bytes());
}

// ---------------------------------------------------------------------------
// Audio enhancement (port of legacy _enhance_cpu) + WAV encoding
// ---------------------------------------------------------------------------

fn bytes_to_f32le(bytes: &[u8]) -> Vec<f32> {
    let mut samples = Vec::with_capacity(bytes.len() / 4);
    let mut chunks = bytes.chunks_exact(4);
    for c in &mut chunks {
        samples.push(f32::from_le_bytes([c[0], c[1], c[2], c[3]]));
    }
    samples
}

fn f32le_to_bytes(samples: &[f32]) -> Vec<u8> {
    let mut out = Vec::with_capacity(samples.len() * 4);
    for s in samples {
        out.extend_from_slice(&s.to_le_bytes());
    }
    out
}

fn enhance(samples_in: &[f32], sample_rate: usize, window_seconds: usize) -> Vec<f32> {
    if samples_in.is_empty() {
        return Vec::new();
    }
    let mean: f64 = samples_in.iter().map(|s| *s as f64).sum::<f64>() / samples_in.len() as f64;
    let mut x: Vec<f64> = samples_in.iter().map(|s| *s as f64 - mean).collect();

    let win = sample_rate * window_seconds;
    if win > 0 && x.len() > win {
        let hop = (sample_rate / 2).max(1);
        // Prefix sums of squared energy.
        let mut csum: Vec<f64> = Vec::with_capacity(x.len() + 1);
        csum.push(0.0);
        let mut acc = 0.0f64;
        for v in &x {
            acc += v * v;
            csum.push(acc);
        }
        let mut best_start = 0usize;
        let mut best_energy = f64::NEG_INFINITY;
        let mut start = 0usize;
        while start + win <= x.len() {
            let energy = csum[start + win] - csum[start];
            if energy > best_energy {
                best_energy = energy;
                best_start = start;
            }
            start += hop;
        }
        x.drain(..best_start);
        x.truncate(win);
    }

    let peak = x.iter().fold(0.0f64, |m, v| m.max(v.abs())).max(1e-6);
    let scale = 0.95 / peak;
    x.iter().map(|v| (v * scale) as f32).collect()
}

fn cmd_enhance(sample_rate: usize, window_seconds: usize) {
    let samples = bytes_to_f32le(&read_stdin());
    let out = enhance(&samples, sample_rate, window_seconds);
    write_stdout(&f32le_to_bytes(&out));
}

fn cmd_wav(sample_rate: usize) {
    let samples = bytes_to_f32le(&read_stdin());
    let data_len = (samples.len() * 2) as u32;
    let mut out: Vec<u8> = Vec::with_capacity(44 + data_len as usize);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&(36 + data_len).to_le_bytes());
    out.extend_from_slice(b"WAVE");
    out.extend_from_slice(b"fmt ");
    out.extend_from_slice(&16u32.to_le_bytes()); // fmt chunk size
    out.extend_from_slice(&1u16.to_le_bytes()); // PCM
    out.extend_from_slice(&1u16.to_le_bytes()); // mono
    out.extend_from_slice(&(sample_rate as u32).to_le_bytes());
    out.extend_from_slice(&((sample_rate * 2) as u32).to_le_bytes()); // byte rate
    out.extend_from_slice(&2u16.to_le_bytes()); // block align
    out.extend_from_slice(&16u16.to_le_bytes()); // bits per sample
    out.extend_from_slice(b"data");
    out.extend_from_slice(&data_len.to_le_bytes());
    for s in &samples {
        let clipped = s.max(-1.0).min(1.0);
        let v = (clipped * 32767.0).round() as i16;
        out.extend_from_slice(&v.to_le_bytes());
    }
    write_stdout(&out);
}

// ---------------------------------------------------------------------------
// MP3 HLS segment cleaning (port of legacy clean_mp3_segment)
// ---------------------------------------------------------------------------

fn clean_mp3_segment(seg_in: &[u8]) -> Vec<u8> {
    let mut seg: &[u8] = seg_in;
    // Drop per-segment ID3v2 tag.
    if seg.len() > 10 && &seg[0..3] == b"ID3" {
        let size = ((seg[6] as usize) << 21) | ((seg[7] as usize) << 14) | ((seg[8] as usize) << 7) | seg[9] as usize;
        if 10 + size <= seg.len() {
            seg = &seg[10 + size..];
        }
    }
    // Drop a Xing/Info/VBRI header frame.
    if seg.len() > 4 && seg[0] == 0xFF && (seg[1] & 0xE0) == 0xE0 {
        let version = (seg[1] >> 3) & 3;
        let bitrate_idx = (seg[2] >> 4) as usize;
        let rate_idx = ((seg[2] >> 2) & 3) as usize;
        // Sample rates by version (3=MPEG1, 2=MPEG2, 0=MPEG2.5, 1=reserved)
        // indexed by rate_idx 0/1/2 — same table as legacy _MP3_RATES.
        let rates: [[usize; 3]; 4] = [
            [11025, 12000, 8000],
            [0, 0, 0],
            [22050, 24000, 16000],
            [44100, 48000, 32000],
        ];
        // (MPEG-1, MPEG-2/2.5) bitrates kbps by index 0..15; index 0 = free format.
        let kbps_mpeg1: [usize; 16] = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0];
        let kbps_mpeg2: [usize; 16] = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0];
        if version != 1 && rate_idx < 3 && bitrate_idx > 0 && bitrate_idx < 15 {
            let mpeg1 = version == 3;
            let sample_rate = rates[version as usize][rate_idx];
            let bitrate = if mpeg1 { kbps_mpeg1[bitrate_idx] } else { kbps_mpeg2[bitrate_idx] } * 1000;
            if sample_rate > 0 && bitrate > 0 {
                let frame_len = (if mpeg1 { 144 } else { 72 }) * bitrate / sample_rate
                    + ((seg[2] >> 1) & 1) as usize;
                if frame_len > 0 && frame_len <= seg.len() {
                    let head = &seg[..frame_len];
                    if contains(head, b"Xing") || contains(head, b"Info") || contains(head, b"VBRI") {
                        seg = &seg[frame_len..];
                    }
                }
            }
        }
    }
    seg.to_vec()
}

fn contains(haystack: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() || needle.len() > haystack.len() {
        return false;
    }
    haystack.windows(needle.len()).any(|w| w == needle)
}

fn cmd_clean_segment() {
    let data = read_stdin();
    write_stdout(&clean_mp3_segment(&data));
}

// ---------------------------------------------------------------------------
// Transcode bitrate planning (fit audio inside a byte budget)
// ---------------------------------------------------------------------------

fn plan_bitrate(duration_seconds: f64, max_bytes: f64) -> u32 {
    if duration_seconds <= 0.0 || max_bytes <= 0.0 {
        return 320;
    }
    // Reserve 8% for container/tags; Telegram fetch path in tgcloud caps the
    // whole response, so the bot passes a budget below that cap.
    let usable_bits = max_bytes * 0.92 * 8.0;
    let kbps = usable_bits / duration_seconds / 1000.0;
    const LADDER: [u32; 9] = [48, 64, 96, 128, 160, 192, 224, 256, 320];
    let mut chosen = 48u32;
    for &candidate in LADDER.iter() {
        if (candidate as f64) <= kbps {
            chosen = candidate;
        }
    }
    chosen
}

fn cmd_bitrate(duration_seconds: f64, max_bytes: f64) {
    let kbps = plan_bitrate(duration_seconds, max_bytes);
    write_stdout(format!("{}\n", kbps).as_bytes());
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        eprintln!("usage: kuyim-core <rank|enhance|wav|clean-segment|bitrate|version> [args]");
        exit(2);
    }
    match args[1].as_str() {
        "version" => write_stdout(b"kuyim-core 1.0.0\n"),
        "rank" => {
            let query = args.get(2).cloned().unwrap_or_default();
            cmd_rank(&query);
        }
        "enhance" => {
            let sr: usize = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(16000);
            let win: usize = args.get(3).and_then(|s| s.parse().ok()).unwrap_or(12);
            cmd_enhance(sr, win);
        }
        "wav" => {
            let sr: usize = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(16000);
            cmd_wav(sr);
        }
        "clean-segment" => cmd_clean_segment(),
        "bitrate" => {
            let dur: f64 = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(0.0);
            let bytes: f64 = args.get(3).and_then(|s| s.parse().ok()).unwrap_or(0.0);
            cmd_bitrate(dur, bytes);
        }
        other => {
            eprintln!("unknown subcommand: {}", other);
            exit(2);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn track(source: &str, music_score: f64, title: &str, artist: &str) -> Track {
        Track { source: source.to_string(), music_score, title: title.to_string(), artist: artist.to_string() }
    }

    #[test]
    fn rank_exact_match_wins() {
        let tracks = vec![
            track("youtube", 0.0, "Song (Official Video)", "Artist"),
            track("soundcloud", 0.0, "Song", "Artist"),
            track("youtube", 0.0, "Song remix slowed", "Artist"),
        ];
        let order = rank("Artist Song", &tracks);
        assert_eq!(order[0], 1, "clean exact match must be first: {:?}", order);
    }

    #[test]
    fn rank_soundcloud_bonus_breaks_tie() {
        let tracks = vec![
            track("youtube", 0.0, "Song", "Artist"),
            track("soundcloud", 0.0, "Song", "Artist"),
        ];
        let order = rank("Artist Song", &tracks);
        assert_eq!(order, vec![1, 0]);
    }

    #[test]
    fn rank_requested_variant_rewarded() {
        let tracks = vec![
            track("youtube", 0.0, "Song", "Artist"),
            track("youtube", 0.0, "Song slowed", "Artist"),
        ];
        let order = rank("Artist Song slowed", &tracks);
        assert_eq!(order[0], 1);
    }

    #[test]
    fn rank_pins_exact_match_into_top3() {
        // Three boosted non-exact SoundCloud tracks outscore the exact
        // YouTube match; the pin must pull it back to slot 3 (index 2).
        let tracks = vec![
            track("soundcloud", 80.0, "Other", "Artist"),
            track("soundcloud", 80.0, "Other", "Artist"),
            track("soundcloud", 80.0, "Other", "Artist"),
            track("youtube", 0.0, "Song", "Artist"),
        ];
        assert_eq!(rank("Artist Song", &tracks), vec![0, 1, 3, 2]);
    }

    #[test]
    fn enhance_picks_loudest_window_and_normalizes() {
        // 4 seconds at 4 Hz-ish toy rate: silence, loud burst, silence.
        let sr = 4usize;
        let mut samples = vec![0.0f32; 8];
        samples.extend_from_slice(&[0.5f32, -0.5, 0.5, -0.5]);
        samples.extend_from_slice(&[0.0f32; 8]);
        let out = enhance(&samples, sr, 1);
        assert_eq!(out.len(), 4);
        assert!(out.iter().all(|v| v.abs() <= 0.95 + 1e-6));
        assert!(out.iter().any(|v| v.abs() > 0.9), "loud burst must survive: {:?}", out);
    }

    #[test]
    fn bitrate_plan_fits_budget() {
        // 28 MB for 10 min -> ~350 kbps raw -> capped at 320.
        assert_eq!(plan_bitrate(600.0, 28_000_000.0), 320);
        // 28 MB for 30 min: 28e6*0.92*8/1800/1000 = 114.5 kbps -> 96 ladder step.
        assert_eq!(plan_bitrate(1800.0, 28_000_000.0), 96);
        // tiny budget -> floor.
        assert_eq!(plan_bitrate(600.0, 1_000_000.0), 48);
    }

    #[test]
    fn clean_segment_strips_id3() {
        let mut seg: Vec<u8> = Vec::new();
        seg.extend_from_slice(b"ID3");
        seg.extend_from_slice(&[3, 0, 0, 0, 0, 0, 4]); // version/flags + synchsafe size 4
        seg.extend_from_slice(b"JUNK");
        seg.extend_from_slice(&[0xFF, 0xFB, 0x90, 0x00]); // MPEG1 LayerIII frame header
        seg.extend_from_slice(&[1, 2, 3, 4]);
        let out = clean_mp3_segment(&seg);
        assert_eq!(&out[0..4], &[0xFF, 0xFB, 0x90, 0x00]);
    }

    #[test]
    fn shared_vectors_pass() {
        // Same vectors the Python fallback is tested against (tests/vectors.txt).
        let text = include_str!("../tests/vectors.txt");
        let mut query = String::new();
        let mut tracks: Vec<Track> = Vec::new();
        let mut expected: Vec<usize> = Vec::new();
        for raw_line in text.lines() {
            let line = raw_line.trim_end();
            if line.starts_with('#') {
                continue;
            }
            if line.is_empty() {
                if !tracks.is_empty() {
                    assert_eq!(rank(&query, &tracks), expected, "query={:?}", query);
                }
                query.clear();
                tracks.clear();
                expected.clear();
                continue;
            }
            if let Some(q) = line.strip_prefix("QUERY\t") {
                query = q.to_string();
            } else if let Some(e) = line.strip_prefix("EXPECTED\t") {
                expected = e.split(',').filter(|s| !s.is_empty()).map(|s| s.parse::<usize>().unwrap()).collect();
            } else {
                // Vector fields are '|' separated (wire protocol uses \x1f).
                let mut f = line.split('|');
                let _id = f.next().unwrap_or("");
                let source = f.next().unwrap_or("").to_string();
                let music_score: f64 = f.next().unwrap_or("0").parse().unwrap_or(0.0);
                let title = f.next().unwrap_or("").to_string();
                let artist = f.next().unwrap_or("").to_string();
                tracks.push(Track { source, music_score, title, artist });
            }
        }
        if !tracks.is_empty() {
            assert_eq!(rank(&query, &tracks), expected, "query={:?}", query);
        }
    }
}
