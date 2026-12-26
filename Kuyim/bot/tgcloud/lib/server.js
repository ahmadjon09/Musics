// HTTP client for the Kuyim audio engine (HF Space, Kuyim/server).
//
// Config precedence for the Space URL: settings.space_url (admin-set via
// /setspace) > lib/config.js SPACE_URL (CI-generated). The bearer token
// only ever comes from config.js (CI secret KUYIM_API_TOKEN) — it is
// never stored in the bot database.
//
// Byte limits that shape this client (platform facts):
//   - fetch responses are capped at 30 MB total, so stream requests ask
//     the server to fit audio into 28 MB (it transcodes when needed);
//   - first play uploads bytes via InputFile, later plays reuse the
//     cached Telegram file_id (lib/flow.js + store.trackFiles);
//   - recognition uploads go the other way: api.getFileContent caps at
//     Telegram's 20 MB getFile limit, enforced before we ever call.

import { fetch, FormData, InputFile } from 'sdk';
import { ADMIN_IDS, KUYIM_API_TOKEN, SPACE_URL } from './config.js';
import * as store from './store.js';

export class ServerError extends Error {
  constructor(code, message, status = 0) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

export function isAdminId(userId) {
  return ADMIN_IDS.includes(Number(userId));
}

export function hasAdminConfig() {
  return ADMIN_IDS.length > 0;
}

export async function spaceUrl() {
  const override = await store.getSetting('space_url');
  return (override || SPACE_URL || '').replace(/\/+$/, '');
}

async function requireBase() {
  const base = await spaceUrl();
  if (!base) {
    throw new ServerError('not_configured', 'Audio engine URL is not configured (set SPACE_URL / /setspace).');
  }
  return base;
}

function authHeaders(extra = {}) {
  return KUYIM_API_TOKEN ? { Authorization: `Bearer ${KUYIM_API_TOKEN}`, ...extra } : extra;
}

async function readError(res) {
  try {
    const body = await res.json();
    return { code: body.error || 'server_error', message: body.message || res.statusText || 'Audio engine error' };
  } catch {
    return { code: 'server_error', message: `Audio engine HTTP ${res.status}` };
  }
}

async function jsonRequest(path, payload) {
  const base = await requireBase();
  let res;
  try {
    res = await fetch(`${base}${path}`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    });
  } catch (e) {
    throw new ServerError('unreachable', `Audio engine unreachable: ${e.message}`);
  }
  if (!res.ok) {
    const { code, message } = await readError(res);
    throw new ServerError(code, message, res.status);
  }
  return res.json();
}

export async function health() {
  const base = await requireBase();
  const res = await fetch(`${base}/api/v1/health`);
  if (!res.ok) throw new ServerError('health_failed', `health HTTP ${res.status}`, res.status);
  return res.json();
}

// ------------------------------------------------------------------ search

export async function search(query, limit = 20) {
  const body = await jsonRequest('/api/v1/search', { query, limit });
  return body.tracks || [];
}

export async function registerTrack(track) {
  const body = await jsonRequest('/api/v1/tracks/register', { track });
  return body.track;
}

export async function trackById(source, id) {
  const body = await jsonRequest('/api/v1/tracks/by-id', { source, id });
  return body.track;
}

export async function related(track, limit = 20) {
  const body = await jsonRequest('/api/v1/related', { track, limit });
  return body.tracks || [];
}

export async function lyrics(artist, title, query) {
  const body = await jsonRequest('/api/v1/lyrics', { artist, title, query });
  return body.found || null; // [text, artist, title] | null
}

// ------------------------------------------------------------- audio bytes

async function audioRequest(path, payload) {
  const base = await requireBase();
  let res;
  try {
    res = await fetch(`${base}${path}`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    });
  } catch (e) {
    throw new ServerError('unreachable', `Audio engine unreachable: ${e.message}`);
  }
  if (!res.ok) {
    const { code, message } = await readError(res);
    throw new ServerError(code, message, res.status);
  }
  const bytes = new Uint8Array(await res.arrayBuffer());
  const nameHeader = res.headers.get('x-kuyim-file-name') || '';
  let name = '';
  try {
    name = decodeURIComponent(nameHeader);
  } catch {
    name = nameHeader;
  }
  return {
    bytes,
    ext: res.headers.get('x-kuyim-ext') || 'mp3',
    name: name || `track.${res.headers.get('x-kuyim-ext') || 'mp3'}`,
    trackId: res.headers.get('x-kuyim-track-id') || '',
  };
}

export async function streamTrack(track, maxBytes = 28 * 1024 * 1024) {
  return audioRequest('/api/v1/stream', { track, max_bytes: maxBytes });
}

export async function streamBySid(sid, maxBytes = 28 * 1024 * 1024) {
  return audioRequest('/api/v1/stream', { sid, max_bytes: maxBytes });
}

export async function extractAudio(url, maxBytes = 28 * 1024 * 1024) {
  return audioRequest('/api/v1/extract-audio', { url, max_bytes: maxBytes });
}

// -------------------------------------------------------------- recognition

export async function recognizeBytes(bytes, filename, mimeType) {
  const base = await requireBase();
  const form = new FormData();
  form.append('file', new InputFile(bytes, filename || 'clip.bin', mimeType ? { type: mimeType } : undefined));
  let res;
  try {
    res = await fetch(`${base}/api/v1/recognize`, {
      method: 'POST',
      headers: authHeaders(),
      body: form,
    });
  } catch (e) {
    throw new ServerError('unreachable', `Audio engine unreachable: ${e.message}`);
  }
  if (!res.ok) {
    const { code, message } = await readError(res);
    throw new ServerError(code, message, res.status);
  }
  return res.json(); // {recognized, query, tracks[]}
}

export async function absoluteStreamUrl(track) {
  const base = await spaceUrl();
  if (!base || !track?.stream_path) return null;
  return `${base}${track.stream_path}`;
}

// ----------------------------------------------------- playlist / media posts

export async function playlist(url, limit = 30) {
  const body = await jsonRequest('/api/v1/playlist', { url, limit });
  return { title: body.title || '', tracks: body.tracks || [] };
}

export async function extractMedia(url, maxItems = 10) {
  const body = await jsonRequest('/api/v1/extract-media', { url, max_items: maxItems });
  return { title: body.title || '', items: body.items || [] };
}

// GET a signed /api/v1/media/<token> URL (no bearer needed; the HMAC in
// the path authenticates it — same pattern as inline audio URLs).
export async function fetchSignedBytes(streamPath) {
  const base = await requireBase();
  let res;
  try {
    res = await fetch(`${base}${streamPath}`);
  } catch (e) {
    throw new ServerError('unreachable', `Audio engine unreachable: ${e.message}`);
  }
  if (!res.ok) {
    const { code, message } = await readError(res);
    throw new ServerError(code, message, res.status);
  }
  const bytes = new Uint8Array(await res.arrayBuffer());
  const ext = res.headers.get('x-kuyim-ext') || 'bin';
  const nameHeader = res.headers.get('x-kuyim-file-name') || '';
  let name = '';
  try { name = decodeURIComponent(nameHeader); } catch { name = nameHeader; }
  return { bytes, ext, name: name || `media.${ext}` };
}

// ------------------------------------------------------------ round videos

export async function roundifyBytes(bytes, filename, mimeType) {
  const base = await requireBase();
  const form = new FormData();
  form.append('file', new InputFile(bytes, filename || 'video.mp4', mimeType ? { type: mimeType } : undefined));
  let res;
  try {
    res = await fetch(`${base}/api/v1/roundify`, {
      method: 'POST',
      headers: authHeaders(),
      body: form,
    });
  } catch (e) {
    throw new ServerError('unreachable', `Audio engine unreachable: ${e.message}`);
  }
  if (!res.ok) {
    const { code, message } = await readError(res);
    throw new ServerError(code, message, res.status);
  }
  return {
    bytes: new Uint8Array(await res.arrayBuffer()),
    duration: Number(res.headers.get('x-kuyim-duration') || 0),
    width: Number(res.headers.get('x-kuyim-width') || 0),
    height: Number(res.headers.get('x-kuyim-height') || 0),
  };
}
