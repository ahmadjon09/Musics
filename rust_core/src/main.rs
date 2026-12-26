//! media-probe: header-only media inspection (kind / dimensions / duration /
//! frames) for the Musics bot. Std-only, no decoding — parses PNG IHDR,
//! JPEG SOF, GIF screen descriptor + frame count, WebP canvas, MP4/MOV boxes
//! (mvhd / tkhd / hdlr / stsz) and MP3 frame headers. Mirrors the pure-Python
//! parser in ../media_probe.py; either implementation can be dropped without
//! changing behaviour.
//!
//! Usage: media-probe probe <path>|-
//! Output: one JSON line:
//! {"kind":"video","width":1280,"height":720,"duration":65.0,"frames":1234,
//!  "animated":false,"bitrate":null}

use std::io::Read;

#[derive(Default, Debug, PartialEq)]
struct Info {
    kind: Option<&'static str>,
    width: Option<u32>,
    height: Option<u32>,
    duration: Option<f64>,
    frames: Option<u32>,
    animated: bool,
    bitrate: Option<u32>,
}

fn u_be(data: &[u8], start: usize, len: usize) -> Option<u64> {
    let slice = data.get(start..start.checked_add(len)?)?;
    let mut value: u64 = 0;
    for &byte in slice {
        value = (value << 8) | u64::from(byte);
    }
    Some(value)
}

fn u_le(data: &[u8], start: usize, len: usize) -> Option<u64> {
    let slice = data.get(start..start.checked_add(len)?)?;
    let mut value: u64 = 0;
    for (i, &byte) in slice.iter().enumerate() {
        value |= u64::from(byte) << (8 * i);
    }
    Some(value)
}

fn probe_png(data: &[u8]) -> Option<Info> {
    if data.len() < 24 || data.get(12..16) != Some(b"IHDR".as_slice()) {
        return None;
    }
    Some(Info {
        kind: Some("photo"),
        width: Some(u_be(data, 16, 4)? as u32),
        height: Some(u_be(data, 20, 4)? as u32),
        ..Info::default()
    })
}

fn probe_jpeg(data: &[u8]) -> Option<Info> {
    let n = data.len();
    let mut i = 2usize;
    while i + 4 <= n {
        if data[i] != 0xFF {
            i += 1;
            continue;
        }
        let marker = data[i + 1];
        if marker == 0xD8 || marker == 0xD9 || (0xD0..=0xD7).contains(&marker) {
            i += 2;
            continue;
        }
        let seglen = u_be(data, i + 2, 2)? as usize;
        if matches!(marker, 0xC0 | 0xC1 | 0xC2) && i + 9 <= n {
            return Some(Info {
                kind: Some("photo"),
                width: Some(u_be(data, i + 7, 2)? as u32),
                height: Some(u_be(data, i + 5, 2)? as u32),
                ..Info::default()
            });
        }
        if seglen < 2 {
            return None;
        }
        i += 2 + seglen;
    }
    None
}

/// Walk GIF blocks from `start`; returns the image-descriptor (frame) count.
fn gif_frames(data: &[u8], start: usize) -> u32 {
    let n = data.len();
    let mut i = start;
    let mut frames: u32 = 0;
    while i < n {
        match data[i] {
            0x3B => break, // trailer
            0x21 => {
                // extension: label byte, then sub-blocks (handled below)
                i += 2;
            }
            0x2C => {
                // image descriptor: 9 bytes after the separator
                if i + 10 > n {
                    break;
                }
                let packed = data[i + 9];
                frames += 1;
                i += 10;
                if packed & 0x80 != 0 {
                    // local color table
                    i += 3 * (1usize << ((packed & 0x07) + 1));
                }
                if i < n {
                    i += 1; // LZW minimum code size
                }
            }
            _ => break,
        }
        // skip sub-blocks: (size byte + payload)* terminated by a 0 size
        while i < n {
            let size = data[i] as usize;
            i += 1 + size;
            if size == 0 {
                break;
            }
        }
    }
    frames
}

fn probe_gif(data: &[u8]) -> Option<Info> {
    if data.len() < 13 {
        return None;
    }
    let width = u_le(data, 6, 2)? as u32;
    let height = u_le(data, 8, 2)? as u32;
    let packed = data[10];
    let mut start = 13usize;
    if packed & 0x80 != 0 {
        start += 3 * (1usize << ((packed & 0x07) + 1));
    }
    let frames = gif_frames(data, start);
    Some(Info {
        kind: Some("animation"),
        width: Some(width),
        height: Some(height),
        frames: Some(frames),
        animated: frames > 1,
        ..Info::default()
    })
}

fn probe_webp(data: &[u8]) -> Option<Info> {
    if data.len() < 21 {
        return None;
    }
    let chunk = data.get(12..16)?;
    let mut info = Info {
        kind: Some("photo"),
        ..Info::default()
    };
    if chunk == b"VP8X".as_slice() && data.len() >= 30 {
        info.width = Some(u_le(data, 24, 3)? as u32 + 1);
        info.height = Some(u_le(data, 27, 3)? as u32 + 1);
    } else if chunk == b"VP8L".as_slice() && data.len() >= 25 && data[20] == 0x2F {
        let bits = u_le(data, 21, 4)?;
        info.width = Some((bits & 0x3FFF) as u32 + 1);
        info.height = Some(((bits >> 14) & 0x3FFF) as u32 + 1);
    } else if chunk == b"VP8 ".as_slice() && data.len() >= 30 && data.get(23..26) == Some(b"\x9d\x01\x2a".as_slice()) {
        info.width = Some(u_be(data, 26, 2)? as u32 & 0x3FFF);
        info.height = Some(u_be(data, 28, 2)? as u32 & 0x3FFF);
    } else {
        return None;
    }
    Some(info)
}

/// (type, content_start, content_end) for each box in data[start..end].
fn boxes(data: &[u8], start: usize, end: usize) -> Vec<([u8; 4], usize, usize)> {
    let mut out = Vec::new();
    let mut i = start;
    while i + 8 <= end && i + 8 <= data.len() {
        let mut size = match u_be(data, i, 4) {
            Some(v) => v as usize,
            None => break,
        };
        let typ: [u8; 4] = match data.get(i + 4..i + 8) {
            Some(slice) => slice.try_into().unwrap(),
            None => break,
        };
        let mut header = 8usize;
        if size == 1 {
            // 64-bit largesize
            match u_be(data, i + 8, 8) {
                Some(v) => size = v as usize,
                None => break,
            }
            header = 16;
        } else if size == 0 {
            size = end.saturating_sub(i);
        }
        if size < header {
            break;
        }
        let content_end = (i + size).min(end);
        out.push((typ, i + header, content_end));
        match i.checked_add(size) {
            Some(next) => i = next,
            None => break,
        }
    }
    out
}

fn mvhd_duration(data: &[u8], start: usize, _end: usize) -> Option<f64> {
    let version = *data.get(start)?;
    let (timescale, duration) = if version == 1 {
        (
            u_be(data, start + 20, 4)? as f64,
            u_be(data, start + 24, 8)? as f64,
        )
    } else {
        (
            u_be(data, start + 12, 4)? as f64,
            u_be(data, start + 16, 4)? as f64,
        )
    };
    if timescale > 0.0 {
        Some(duration / timescale)
    } else {
        None
    }
}

fn tkhd_size(data: &[u8], _start: usize, end: usize) -> (Option<u32>, Option<u32>) {
    // width/height are the last 8 bytes of tkhd (16.16 fixed point each)
    if end < 8 {
        return (None, None);
    }
    let width = (u_be(data, end - 8, 4).unwrap_or(0) >> 16) as u32;
    let height = (u_be(data, end - 4, 4).unwrap_or(0) >> 16) as u32;
    (
        if width > 0 { Some(width) } else { None },
        if height > 0 { Some(height) } else { None },
    )
}

fn probe_mp4(data: &[u8]) -> Option<Info> {
    if data.len() < 8 || data.get(4..8)? != b"ftyp" {
        return None;
    }
    let mut info = Info {
        kind: Some("video"),
        ..Info::default()
    };
    for (typ, start, end) in boxes(data, 0, data.len()) {
        if &typ != b"moov" {
            continue;
        }
        for (ttyp, tstart, tend) in boxes(data, start, end) {
            if &ttyp == b"mvhd" {
                info.duration = mvhd_duration(data, tstart, tend);
            } else if &ttyp == b"trak" {
                let mut handler: Option<[u8; 4]> = None;
                let mut frames: Option<u32> = None;
                for (ktyp, kstart, kend) in boxes(data, tstart, tend) {
                    if &ktyp == b"tkhd" {
                        let (w, h) = tkhd_size(data, kstart, kend);
                        if info.width.is_none() {
                            if let (Some(w), Some(h)) = (w, h) {
                                info.width = Some(w);
                                info.height = Some(h);
                            }
                        }
                    } else if &ktyp == b"mdia" {
                        for (mtyp, mstart, mend) in boxes(data, kstart, kend) {
                            if &mtyp == b"hdlr" && mstart + 12 <= mend {
                                if let Some(slice) = data.get(mstart + 8..mstart + 12) {
                                    handler = Some(slice.try_into().unwrap());
                                }
                            } else if &mtyp == b"minf" {
                                for (ityp, istart, iend) in boxes(data, mstart, mend) {
                                    if &ityp == b"stbl" {
                                        for (styp, sstart, send) in boxes(data, istart, iend) {
                                            if &styp == b"stsz" && sstart + 12 <= send {
                                                frames = u_be(data, sstart + 8, 4).map(|v| v as u32);
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                match handler {
                    Some(h) if &h == b"vide" => {
                        if let Some(f) = frames {
                            info.frames = Some(f);
                        }
                    }
                    Some(h) if &h == b"soun" => {
                        if info.frames.is_none() {
                            info.kind = Some("audio");
                        }
                    }
                    _ => {}
                }
            }
        }
        break;
    }
    Some(info)
}

const MP3_BITRATES: [u32; 15] = [
    0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320,
];
const MP3_RATES: [u32; 4] = [44100, 48000, 32000, 0];

fn probe_mp3(data: &[u8]) -> Option<Info> {
    let n = data.len();
    let mut i = 0usize;
    if data.starts_with(b"ID3") && n >= 10 {
        let mut size: usize = 0;
        for &byte in &data[6..10] {
            size = (size << 7) | usize::from(byte & 0x7F);
        }
        i = 10 + size;
    }
    while i + 4 <= n {
        if data[i] == 0xFF && data[i + 1] & 0xE0 == 0xE0 {
            let header = u_be(data, i, 4)? as u32;
            let version = (header >> 19) & 0x3; // 3 = MPEG-1
            let bitrate_idx = ((header >> 12) & 0xF) as usize;
            let rate_idx = ((header >> 10) & 0x3) as usize;
            if version != 3 || bitrate_idx >= MP3_BITRATES.len() || MP3_BITRATES[bitrate_idx] == 0 {
                return None;
            }
            if MP3_RATES[rate_idx] == 0 {
                return None;
            }
            let bitrate = MP3_BITRATES[bitrate_idx] * 1000;
            let payload = (n - i) as f64;
            return Some(Info {
                kind: Some("audio"),
                bitrate: Some(bitrate),
                duration: Some(payload * 8.0 / f64::from(bitrate)),
                ..Info::default()
            });
        }
        i += 1;
    }
    None
}

fn probe(data: &[u8]) -> Info {
    if let Some(info) = probe_png(data) {
        return info;
    }
    if data.starts_with(&[0xFF, 0xD8]) {
        if let Some(info) = probe_jpeg(data) {
            return info;
        }
    }
    if data.starts_with(b"GIF87a") || data.starts_with(b"GIF89a") {
        if let Some(info) = probe_gif(data) {
            return info;
        }
    }
    if data.starts_with(b"RIFF") && data.get(8..12) == Some(b"WEBP".as_slice()) {
        if let Some(info) = probe_webp(data) {
            return info;
        }
    }
    if data.len() >= 8 && data.get(4..8) == Some(b"ftyp".as_slice()) {
        if let Some(info) = probe_mp4(data) {
            return info;
        }
    }
    if data.starts_with(b"ID3")
        || (data.len() >= 2 && data[0] == 0xFF && data[1] & 0xE0 == 0xE0)
    {
        if let Some(info) = probe_mp3(data) {
            return info;
        }
    }
    if data.starts_with(&[0x1A, 0x45, 0xDF, 0xA3]) {
        // WebM/Matroska EBML — header walk intentionally left to ffprobe.
        return Info {
            kind: Some("video"),
            ..Info::default()
        };
    }
    Info::default()
}

fn opt_num(value: Option<u32>) -> String {
    match value {
        Some(v) => v.to_string(),
        None => "null".to_string(),
    }
}

fn opt_dur(value: Option<f64>) -> String {
    match value {
        Some(v) => format!("{v:.3}"),
        None => "null".to_string(),
    }
}

fn opt_str(value: Option<&str>) -> String {
    match value {
        Some(v) => format!("\"{v}\""),
        None => "null".to_string(),
    }
}

fn to_json(info: &Info) -> String {
    format!(
        "{{\"kind\":{},\"width\":{},\"height\":{},\"duration\":{},\"frames\":{},\"animated\":{},\"bitrate\":{}}}",
        opt_str(info.kind),
        opt_num(info.width),
        opt_num(info.height),
        opt_dur(info.duration),
        opt_num(info.frames),
        info.animated,
        opt_num(info.bitrate),
    )
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("--version") | Some("-V") => {
            println!("media-probe 1.0.0");
        }
        Some("probe") => {
            let target = args.get(2).map(String::as_str).unwrap_or("-");
            let data: Vec<u8> = if target == "-" {
                let mut buf = Vec::new();
                let _ = std::io::stdin().read_to_end(&mut buf);
                buf
            } else {
                match std::fs::read(target) {
                    Ok(bytes) => bytes,
                    Err(e) => {
                        eprintln!("media-probe: cannot read {target}: {e}");
                        std::process::exit(2);
                    }
                }
            };
            println!("{}", to_json(&probe(&data)));
        }
        _ => {
            eprintln!("usage: media-probe probe <path>|- | --version");
            std::process::exit(2);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_box(typ: &[u8; 4], payload: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        out.extend_from_slice(&((payload.len() + 8) as u32).to_be_bytes());
        out.extend_from_slice(typ);
        out.extend_from_slice(payload);
        out
    }

    #[test]
    fn probes_png_dimensions() {
        let mut png = b"\x89PNG\r\n\x1a\n".to_vec();
        png.extend_from_slice(&13u32.to_be_bytes());
        png.extend_from_slice(b"IHDR");
        png.extend_from_slice(&640u32.to_be_bytes());
        png.extend_from_slice(&480u32.to_be_bytes());
        png.extend_from_slice(&[8, 2, 0, 0, 0, 0, 0, 0, 0]);
        let info = probe(&png);
        assert_eq!(info.kind, Some("photo"));
        assert_eq!(info.width, Some(640));
        assert_eq!(info.height, Some(480));
    }

    #[test]
    fn probes_animated_gif() {
        let mut frame = vec![0x2C];
        frame.extend_from_slice(&0u16.to_le_bytes());
        frame.extend_from_slice(&0u16.to_le_bytes());
        frame.extend_from_slice(&320u16.to_le_bytes());
        frame.extend_from_slice(&240u16.to_le_bytes());
        frame.push(0x00); // packed: no LCT
        frame.push(0x02); // LZW min code size
        frame.extend_from_slice(&[2, 0x44, 0x01, 0]); // one sub-block + terminator
        let mut gif = b"GIF89a".to_vec();
        gif.extend_from_slice(&320u16.to_le_bytes());
        gif.extend_from_slice(&240u16.to_le_bytes());
        gif.extend_from_slice(&[0x00, 0x00, 0x00]);
        gif.extend_from_slice(&frame);
        gif.extend_from_slice(&frame);
        gif.push(0x3B);
        let info = probe(&gif);
        assert_eq!(info.kind, Some("animation"));
        assert_eq!(info.width, Some(320));
        assert_eq!(info.frames, Some(2));
        assert!(info.animated);
    }

    #[test]
    fn probes_mp4_boxes() {
        let mut mvhd = vec![0u8; 4];
        mvhd.extend_from_slice(&0u32.to_be_bytes());
        mvhd.extend_from_slice(&0u32.to_be_bytes());
        mvhd.extend_from_slice(&1000u32.to_be_bytes());
        mvhd.extend_from_slice(&65000u32.to_be_bytes());
        mvhd.extend_from_slice(&[0u8; 80]);
        let mut tkhd = vec![0u8; 4 + 32];
        tkhd[3] = 7;
        tkhd.extend_from_slice(&(1280u32 << 16).to_be_bytes());
        tkhd.extend_from_slice(&(720u32 << 16).to_be_bytes());
        let mut hdlr = vec![0u8; 8];
        hdlr.extend_from_slice(b"vide");
        hdlr.extend_from_slice(&[0u8; 20]);
        let mut stsz = vec![0u8; 8];
        stsz.extend_from_slice(&1234u32.to_be_bytes());
        let mdia = [
            make_box(b"hdlr", &hdlr),
            make_box(b"minf", &make_box(b"stbl", &make_box(b"stsz", &stsz))),
        ]
        .concat();
        let trak = [make_box(b"tkhd", &tkhd), make_box(b"mdia", &mdia)].concat();
        let moov = [make_box(b"mvhd", &mvhd), make_box(b"trak", &trak)].concat();
        let mp4 = [
            make_box(b"ftyp", b"isom\0\0\x02\0isomiso2"),
            make_box(b"moov", &moov),
        ]
        .concat();
        let info = probe(&mp4);
        assert_eq!(info.kind, Some("video"));
        assert_eq!(info.width, Some(1280));
        assert_eq!(info.height, Some(720));
        assert_eq!(info.frames, Some(1234));
        assert!((info.duration.unwrap() - 65.0).abs() < 0.001);
    }

    #[test]
    fn probes_mp3_frame() {
        let mut mp3 = b"ID3\x03\x00\x00".to_vec();
        mp3.extend_from_slice(&[0, 0, 0, 10]);
        mp3.extend_from_slice(&[0u8; 10]);
        mp3.extend_from_slice(&[0xFF, 0xFB, 0x90, 0x00]);
        mp3.extend_from_slice(&[0u8; 1000]);
        let info = probe(&mp3);
        assert_eq!(info.kind, Some("audio"));
        assert_eq!(info.bitrate, Some(128000));
        assert!(info.duration.unwrap() > 0.0);
    }

    #[test]
    fn unknown_bytes_have_no_kind() {
        assert_eq!(probe(b"hello world").kind, None);
    }
}
