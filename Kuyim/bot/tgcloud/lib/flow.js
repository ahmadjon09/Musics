// Shared user flows: search -> results, play track, recognition, lyrics,
// similar. Both handlers/message.js and handlers/callback_query.js call
// into here so behavior (and lang resolution) is identical everywhere.
//
// tgcloud reality (V8 isolate): no ffmpeg, no fs, no setTimeout. Video
// files therefore travel as bytes to the audio engine, which decodes
// them; this side only classifies the Telegram file object, enforces
// Telegram's 20 MB getFile cap, and renders results.

import { api, InputFile } from 'sdk';
import * as server from './server.js';
import * as store from './store.js';
import {
  audioKeyboard,
  clampPage,
  resultsKeyboard,
  TRACKS_PER_PAGE,
} from './keyboards.js';
import {
  canClaimAdmin,
  chunkText,
  esc,
  findUrl,
  formatDuration,
  isPrivateChat,
  parseSourceKey,
  shorten,
  sourceKey as trackSourceKey,
  t,
  tracksCount,
  userLang,
} from './text.js';

const GETFILE_MAX_BYTES = 20 * 1024 * 1024;

export async function ensureUser(user) {
  if (!user?.id) return null;
  // Merge with the stored row first: isAdmin must be
  // (config ADMIN_IDS) OR (already admin in DB) — previously a config
  // without the id overwrote DB admins back to false on every message,
  // which is why admin commands "did not work". Username/first name are
  // likewise preserved when Telegram omits them.
  const existing = await store.getUser(user.id).catch(() => null);
  const row = await store.upsertUser({
    id: user.id,
    username: user.username || existing?.username || null,
    firstName: user.first_name || existing?.firstName || null,
    language: existing?.language || userLang(null, user),
    isAdmin: Boolean(existing?.isAdmin) || server.isAdminId(user.id),
  });
  return row;
}

export function langOf(row, user) {
  return userLang(row, user);
}

export async function isAdminUser(row, user) {
  return Boolean(row?.isAdmin) || server.isAdminId(user?.id);
}

// First-admin claim: when no admin is configured anywhere (ADMIN_IDS
// empty in CI and no DB admin), the first user who sends /admin or
// /setupbot in a private chat becomes admin. Locked forever after.
export async function tryClaimAdmin(user, chat) {
  if (!user?.id) return false;
  const hasDbAdmin = await store.hasAnyAdmin().catch(() => false);
  if (!canClaimAdmin({
    hasConfigAdmins: server.hasAdminConfig(),
    hasDbAdmin,
    priv: isPrivateChat(chat),
  })) {
    return false;
  }
  await ensureUser(user);
  await store.promoteUser(user.id);
  console.warn(`admin claimed by user ${user.id} (no admins were configured)`);
  return true;
}

export async function safeSend(chatId, text, extra = {}) {
  try {
    return await api.sendMessage({ chat_id: chatId, text, parse_mode: 'HTML', ...extra });
  } catch (e) {
    console.warn('sendMessage failed', e?.description || e);
    return null;
  }
}

export async function safeEdit(chatId, messageId, text, extra = {}) {
  try {
    await api.editMessageText({ chat_id: chatId, message_id: messageId, text, parse_mode: 'HTML', ...extra });
    return true;
  } catch {
    return false;
  }
}

export async function chatAction(chatId, action) {
  try {
    await api.sendChatAction({ chat_id: chatId, action });
  } catch {
    /* best effort only */
  }
}

async function sendLoading(chatId, lang, replyToMessageId) {
  const sent = await safeSend(chatId, t(lang, 'loading'), {
    ...(replyToMessageId ? { reply_parameters: { message_id: replyToMessageId } } : {}),
  });
  return sent?.message_id || null;
}

export async function deleteMessageSafe(chatId, messageId) {
  if (!messageId) return;
  try {
    await api.deleteMessage({ chat_id: chatId, message_id: messageId });
  } catch {
    /* best effort only */
  }
}

// Finish a loading placeholder with a final text. The user must never
// see BOTH the placeholder and a duplicate copy: edit in place when
// possible, otherwise delete the placeholder before sending fresh.
export async function settleLoading(chatId, loadingId, text, extra = {}) {
  if (loadingId && (await safeEdit(chatId, loadingId, text, extra))) return true;
  if (loadingId) await deleteMessageSafe(chatId, loadingId);
  await safeSend(chatId, text, extra);
  return true;
}



// ------------------------------------------------------------------ results

export function resultsText(lang, tracks, page, header = '') {
  const current = clampPage(page, tracks.length);
  const start = (current - 1) * TRACKS_PER_PAGE;
  const lines = [header, `<i>${tracksCount(lang, tracks.length)}</i>`, ''];
  tracks.slice(start, start + TRACKS_PER_PAGE).forEach((tr, i) => {
    const source = tr.source === 'youtube' ? ' · <i>YouTube</i>' : '';
    lines.push(
      `${start + i + 1}. <b>${esc(shorten(tr.title))}</b> — ${esc(shorten(tr.artist, 28))}` +
        `  <code>${formatDuration(tr.duration)}</code>${source}`,
    );
  });
  return lines.join('\n').trim();
}

export async function deliverResults({ chatId, lang, tracks, header = '', query = '', userId, loadingMessageId = null, emptyText = null, downloadAll = false }) {
  if (!tracks?.length) {
    const text = emptyText || t(lang, 'nothing_found', { q: '' }).trim();
    await settleLoading(chatId, loadingMessageId, text);
    return null;
  }
  const sessionId = await store.saveSession({ chatId, userId, query, header, tracks });
  const text = resultsText(lang, tracks, 1, header);
  const kb = resultsKeyboard(lang, sessionId, tracks, 1, { downloadAll });
  if (loadingMessageId) {
    await settleLoading(chatId, loadingMessageId, text, { reply_markup: kb });
  } else {
    await safeSend(chatId, text, { reply_markup: kb });
  }
  return sessionId;
}

export async function doSearch({ chatId, lang, query, userId, header = '', replyToMessageId = null, loadingMessageId = null }) {
  const loading = loadingMessageId || (await sendLoading(chatId, lang, replyToMessageId));
  await chatAction(chatId, 'typing');
  let tracks;
  try {
    tracks = await server.search(query, 30);
  } catch (e) {
    console.error('search failed', e?.code || e);
    await settleLoading(chatId, loading, t(lang, 'search_failed'));
    return null;
  }
  tracks = (tracks || []).filter((tr) => tr.title && tr.id);
  if (userId) {
    await store.addHistory(userId, chatId, query);
    await store.bumpUserStat(userId, 'searches');
  }
  // Cache every public track by sourceKey for callback buttons (lyrics etc).
  for (const tr of tracks) {
    await store.cacheSet(`track:${trackSourceKey(tr)}`, tr, 7 * 86400);
  }
  const head = header || `🔎 <b>${esc(shorten(query, 60))}</b>`;
  return deliverResults({
    chatId, lang, tracks, header: head, query, userId,
    loadingMessageId: loading,
    emptyText: t(lang, 'nothing_found', { q: esc(shorten(query, 60)) }),
  });
}

// ------------------------------------------------------------------ playing

function mimeFor(ext) {
  return ext === 'm4a' ? 'audio/mp4' : ext === 'ogg' ? 'audio/ogg' : 'audio/mpeg';
}

export async function playTrack({ chatId, lang, track, userId, replyToMessageId = null, keyboard = true }) {
  if (!track?.id) {
    await safeSend(chatId, t(lang, 'track_failed'));
    return null;
  }
  const key = trackSourceKey(track);
  await store.cacheSet(`track:${key}`, track, 7 * 86400);
  const kb = keyboard
    ? audioKeyboard(lang, key, { shareQuery: `${track.artist || ''} ${track.title || ''}` })
    : null;
  const base = {
    chat_id: chatId,
    title: track.title,
    performer: track.artist,
    duration: track.duration || undefined,
    ...(kb ? { reply_markup: kb } : {}),
    ...(replyToMessageId ? { reply_parameters: { message_id: replyToMessageId } } : {}),
  };
  const cachedFileId = await store.getFileId(key);
  if (cachedFileId) {
    try {
      const sent = await api.sendAudio({ ...base, audio: cachedFileId });
      if (userId) await store.bumpUserStat(userId, 'plays');
      return sent;
    } catch (e) {
      console.warn('cached file_id rejected, refetching', e?.description || e);
    }
  }
  await chatAction(chatId, 'upload_audio');
  let audio;
  try {
    audio = track.sid
      ? await server.streamBySid(track.sid)
      : await server.streamTrack(track);
  } catch (e) {
    console.error('stream failed', e?.code || e);
    await safeSend(chatId, e.code === 'unavailable' ? t(lang, 'err_unavailable') : t(lang, 'track_failed'));
    return null;
  }
  try {
    const sent = await api.sendAudio({
      ...base,
      audio: new InputFile(audio.bytes, audio.name || `track.${audio.ext}`, { type: mimeFor(audio.ext) }),
    });
    const fileId = sent?.audio?.file_id;
    if (fileId) await store.setFileId(key, fileId, track);
    if (userId) await store.bumpUserStat(userId, 'plays');
    return sent;
  } catch (e) {
    console.error('sendAudio failed', e?.description || e);
    await safeSend(chatId, t(lang, 'track_failed'));
    return null;
  }
}

export async function playTrackBySourceKey({ chatId, lang, key, userId }) {
  const track = await store.cacheGet(`track:${key}`);
  if (!track) {
    await safeSend(chatId, t(lang, 'results_expired'));
    return null;
  }
  return playTrack({ chatId, lang, track, userId });
}

// ------------------------------------------------------------------ lyrics

export async function sendLyricsForTrack({ chatId, lang, track }) {
  let found = null;
  try {
    found = await server.lyrics(track.artist || '', track.title || '', '');
  } catch (e) {
    console.warn('lyrics failed', e?.code || e);
  }
  const header = `🎤 <b>${esc(track.artist || '')} — ${esc(track.title || '')}</b>`;
  if (!found?.[0]) {
    await safeSend(chatId, `${header}\n\n${t(lang, 'lyrics_none')}`);
    return;
  }
  for (const chunk of chunkText(found[0])) {
    await safeSend(chatId, `${header}\n\n${esc(chunk)}`);
  }
}

export async function fetchTrackBySourceKey(key) {
  const parsed = parseSourceKey(key);
  if (!parsed) return null;
  const cached = await store.cacheGet(`track:${key}`);
  if (cached) return cached;
  const track = await server.trackById(parsed.source, parsed.id);
  if (track) await store.cacheSet(`track:${key}`, track, 7 * 86400);
  return track;
}

// ------------------------------------------------------------------ similar

export async function sendSimilar({ chatId, lang, track, userId, replyToMessageId = null }) {
  await chatAction(chatId, 'typing');
  let tracks = [];
  try {
    tracks = await server.related(track, 20);
  } catch (e) {
    console.warn('related failed', e?.code || e);
    await safeSend(chatId, t(lang, 'similar_failed'));
    return null;
  }
  tracks = (tracks || []).filter((tr) => tr.id !== track.id);
  if (!tracks.length) {
    await safeSend(chatId, t(lang, 'similar_none'));
    return null;
  }
  for (const tr of tracks) await store.cacheSet(`track:${trackSourceKey(tr)}`, tr, 7 * 86400);
  const header = t(lang, 'similar_header', { title: esc(track.title || ''), artist: esc(track.artist || '') });
  void replyToMessageId;
  return deliverResults({ chatId, lang, tracks, header, query: `${track.artist} ${track.title}`, userId });
}

// --------------------------------------------------------------- recognition

export function mediaFileOf(message) {
  const candidates = [
    ['audio', message.audio],
    ['voice', message.voice],
    ['video_note', message.video_note],
    ['video', message.video],
    ['document', message.document],
  ];
  for (const [kind, file] of candidates) {
    if (!file?.file_id) continue;
    if (kind === 'document') {
      const mime = String(file.mime_type || '');
      if (!mime.startsWith('audio/') && !mime.startsWith('video/')) continue;
    }
    return { kind, file };
  }
  return null;
}

export async function recognizeMessage({ chatId, lang, message, userId }) {
  const media = mediaFileOf(message);
  if (!media) return false;
  const { file } = media;
  const replyTo = message.message_id;
  if (file.file_size && file.file_size > GETFILE_MAX_BYTES) {
    await safeSend(chatId, t(lang, 'file_too_big_20'), { reply_parameters: { message_id: replyTo } });
    return true;
  }
  const uniqueId = file.file_unique_id;
  const loading = await sendLoading(chatId, lang, replyTo);
  if (uniqueId) {
    const cached = await store.getRecognition(uniqueId);
    if (cached) {
      return deliverRecognition(chatId, lang, cached, userId, loading);
    }
  }
  await chatAction(chatId, 'record_voice');
  let bytes;
  try {
    bytes = await api.getFileContent(file.file_id);
  } catch (e) {
    console.error('getFileContent failed', e?.description || e);
    await settleLoading(chatId, loading, t(lang, 'identify_failed'));
    return true;
  }
  let result;
  try {
    const mime = file.mime_type || (media.kind === 'voice' ? 'audio/ogg' : undefined);
    result = await server.recognizeBytes(bytes, `upload-${file.file_unique_id || 'media'}`, mime);
  } catch (e) {
    console.error('recognize failed', e?.code || e);
    const text = e.code === 'too_short' ? t(lang, 'file_too_big_20') : t(lang, 'identify_failed');
    await settleLoading(chatId, loading, text);
    return true;
  }
  if (uniqueId) await store.saveRecognition(uniqueId, userId, result);
  if (userId) await store.bumpUserStat(userId, 'recognitions');
  return deliverRecognition(chatId, lang, result, userId, loading);
}

async function deliverRecognition(chatId, lang, result, userId, loading) {
  const recognized = result?.recognized;
  if (!recognized?.title) {
    await settleLoading(chatId, loading, t(lang, 'not_recognized'));
    return true;
  }
  const tracks = (result.tracks || []).filter((tr) => tr.title && tr.id);
  for (const tr of tracks) await store.cacheSet(`track:${trackSourceKey(tr)}`, tr, 7 * 86400);
  const extra = [
    recognized.album ? `${t(lang, 'card_album')}: ${esc(recognized.album)}` : '',
    recognized.released ? `${t(lang, 'card_released')}: ${esc(recognized.released)}` : '',
    recognized.genre ? `${t(lang, 'card_genre')}: ${esc(recognized.genre)}` : '',
  ].filter(Boolean).join('\n');
  const header =
    `🎧 <b>${esc(recognized.artist || '')} — ${esc(recognized.title || '')}</b>` +
    (extra ? `\n${extra}` : '');
  return deliverResults({
    chatId, lang, tracks, header, query: `${recognized.artist} ${recognized.title}`,
    userId, loadingMessageId: loading,
    emptyText: `${header}\n\n${t(lang, 'no_tracks_left')}`,
  });
}

// ------------------------------------------------------------------ links

export async function extractAudioFromLink({ chatId, lang, url, replyToMessageId }) {
  const loading = await sendLoading(chatId, lang, replyToMessageId);
  await chatAction(chatId, 'upload_audio');
  let audio;
  try {
    audio = await server.extractAudio(url);
  } catch (e) {
    console.error('extract-audio failed', e?.code || e);
    await settleLoading(chatId, loading, t(lang, 'link_failed'));
    return true;
  }
  try {
    await api.sendAudio({
      chat_id: chatId,
      audio: new InputFile(audio.bytes, audio.name || `audio.${audio.ext}`, { type: mimeFor(audio.ext) }),
      ...(replyToMessageId ? { reply_parameters: { message_id: replyToMessageId } } : {}),
    });
    if (loading) {
      try { await api.deleteMessage({ chat_id: chatId, message_id: loading }); } catch { /* best effort */ }
    }
  } catch (e) {
    console.error('sendAudio(link) failed', e?.description || e);
    await safeSend(chatId, t(lang, 'link_failed'));
  }
  return true;
}

// ------------------------------------------------------------ link media posts

function mimeForMedia(kind, ext) {
  const e = String(ext || '').toLowerCase();
  if (kind === 'photo') return e === 'png' ? 'image/png' : e === 'webp' ? 'image/webp' : 'image/jpeg';
  if (kind === 'audio') return e === 'm4a' ? 'audio/mp4' : e === 'ogg' ? 'audio/ogg' : 'audio/mpeg';
  if (e === 'webm') return 'video/webm';
  if (e === 'gif') return 'image/gif';
  return 'video/mp4';
}

function mediaGroupEntry(file, item, caption) {
  const type = item.kind === 'photo' ? 'photo' : item.kind === 'animation' ? 'animation' : 'video';
  const entry = { type, media: file };
  if (item.kind === 'video') {
    if (item.width) entry.width = item.width;
    if (item.height) entry.height = item.height;
    if (item.duration) entry.duration = item.duration;
  }
  if (caption) {
    entry.caption = caption;
    entry.parse_mode = 'HTML';
  }
  return entry;
}

// X / Threads / Instagram / TikTok / generic post link: rebuild the post
// as a Telegram media group — photos as photos, GIFs as animations,
// videos as videos (previously every carousel item went out as a photo
// and GIFs failed outright), captions carried on the first item.
export async function deliverLinkMedia({ chatId, lang, url, replyToMessageId = null }) {
  const loading = await sendLoading(chatId, lang, replyToMessageId);
  await chatAction(chatId, 'upload_photo');
  let manifest;
  try {
    manifest = await server.extractMedia(url, 10);
  } catch (e) {
    console.warn('extract-media failed', e?.code || e);
    const text = e.code === 'no_media' || e.code === 'unsupported'
      ? t(lang, 'err_unsupported')
      : t(lang, 'link_failed');
    await settleLoading(chatId, loading, text);
    return true;
  }
  const items = (manifest.items || []).filter((it) => it.stream_path && it.kind);
  if (!items.length) {
    await settleLoading(chatId, loading, t(lang, 'link_failed'));
    return true;
  }
  const caption = manifest.title ? esc(shorten(manifest.title, 900)) : '';
  try {
    const files = [];
    for (const item of items) {
      const got = await server.fetchSignedBytes(item.stream_path);
      files.push({
        item,
        input: new InputFile(got.bytes, got.name || item.name || `media.${got.ext}`, {
          type: mimeForMedia(item.kind, got.ext),
        }),
      });
    }
    if (files.length === 1 && files[0].item.kind === 'audio') {
      const f = files[0];
      await api.sendAudio({
        chat_id: chatId,
        audio: f.input,
        ...(replyToMessageId ? { reply_parameters: { message_id: replyToMessageId } } : {}),
      });
    } else if (files.length === 1) {
      const f = files[0];
      const cap = caption || undefined;
      if (f.item.kind === 'photo') {
        await api.sendPhoto({ chat_id: chatId, photo: f.input, caption: cap, parse_mode: cap ? 'HTML' : undefined });
      } else if (f.item.kind === 'animation') {
        await api.sendAnimation({ chat_id: chatId, animation: f.input, caption: cap, parse_mode: cap ? 'HTML' : undefined });
      } else {
        await api.sendVideo({
          chat_id: chatId, video: f.input, caption: cap,
          parse_mode: cap ? 'HTML' : undefined,
          width: f.item.width || undefined, height: f.item.height || undefined,
          duration: f.item.duration || undefined,
        });
      }
    } else {
      for (let i = 0; i < files.length; i += 10) {
        const chunk = files.slice(i, i + 10);
        await api.sendMediaGroup({
          chat_id: chatId,
          media: chunk.map((f, j) => mediaGroupEntry(f.input, f.item, i + j === 0 ? caption : '')),
        });
      }
    }
    await deleteMessageSafe(chatId, loading);
  } catch (e) {
    console.error('send media post failed', e?.description || e?.code || e);
    await settleLoading(chatId, loading, t(lang, 'link_failed'));
  }
  return true;
}

// --------------------------------------------------------------- round video

// Turn a user-sent video into a Telegram round video message. The heavy
// lifting (crop/scale/trim) happens on the audio engine — this isolate
// has no ffmpeg; we only move the bytes (≤20 MB getFile cap).
export async function roundifyMessage({ chatId, lang, message }) {
  const media = mediaFileOf(message);
  if (!media || (media.kind !== 'video' && media.kind !== 'video_note' && media.kind !== 'document')) {
    await safeSend(chatId, t(lang, 'round_not_video'));
    return true;
  }
  const { file } = media;
  if (file.file_size && file.file_size > GETFILE_MAX_BYTES) {
    await safeSend(chatId, t(lang, 'file_too_big_20'));
    return true;
  }
  const loading = await sendLoading(chatId, lang, message.message_id);
  let bytes;
  try {
    bytes = await api.getFileContent(file.file_id);
  } catch (e) {
    console.error('getFileContent failed', e?.description || e);
    await settleLoading(chatId, loading, t(lang, 'round_failed'));
    return true;
  }
  await chatAction(chatId, 'upload_video');
  let out;
  try {
    out = await server.roundifyBytes(bytes, 'incoming.mp4', file.mime_type || undefined);
  } catch (e) {
    console.error('roundify failed', e?.code || e);
    const text = e.code === 'not_video' ? t(lang, 'round_not_video') : t(lang, 'round_failed');
    await settleLoading(chatId, loading, text);
    return true;
  }
  try {
    await api.sendVideoNote({
      chat_id: chatId,
      video: new InputFile(out.bytes, 'round.mp4', { type: 'video/mp4' }),
      duration: out.duration || undefined,
      length: out.width || undefined,
      reply_parameters: { message_id: message.message_id },
    });
    await deleteMessageSafe(chatId, loading);
  } catch (e) {
    console.error('sendVideoNote failed', e?.description || e);
    await settleLoading(chatId, loading, t(lang, 'round_failed'));
  }
  return true;
}

// ------------------------------------------------------------------ playlist

export async function startPlaylist({ chatId, lang, url, userId, replyToMessageId = null }) {
  const loading = await sendLoading(chatId, lang, replyToMessageId);
  await chatAction(chatId, 'typing');
  let pl;
  try {
    pl = await server.playlist(url, 30);
  } catch (e) {
    console.warn('playlist failed', e?.code || e);
    await settleLoading(chatId, loading, t(lang, 'playlist_failed'));
    return null;
  }
  const tracks = (pl.tracks || []).filter((tr) => tr.title && tr.id);
  if (userId) {
    await store.addHistory(userId, chatId, pl.title || url);
    await store.bumpUserStat(userId, 'searches');
  }
  for (const tr of tracks) {
    await store.cacheSet(`track:${trackSourceKey(tr)}`, tr, 7 * 86400);
  }
  const header = t(lang, 'playlist_header', { title: esc(shorten(pl.title || url, 60)) });
  return deliverResults({
    chatId, lang, tracks, header, query: url, userId,
    loadingMessageId: loading,
    emptyText: t(lang, 'playlist_failed'),
    downloadAll: true,
  });
}

const PLAYLIST_SEND_CAP = 25;

export async function downloadSessionTracks({ chatId, lang, sessionId, userId }) {
  const session = await store.getSession(sessionId).catch(() => null);
  const all = session?.tracksJson || [];
  if (!all.length) return 0;
  const total = Math.min(all.length, PLAYLIST_SEND_CAP);
  const status = await safeSend(
    chatId,
    t(lang, 'playlist_progress', { done: 0, total }),
  );
  const statusId = status?.message_id || null;
  let sent = 0;
  for (let i = 0; i < total; i++) {
    const res = await playTrack({ chatId, lang, track: all[i], userId, keyboard: false });
    if (res) sent++;
    if (statusId) {
      await safeEdit(chatId, statusId, t(lang, 'playlist_progress', { done: i + 1, total }));
    }
  }
  const done = t(lang, 'playlist_done', { sent, total: all.length });
  if (statusId) await safeEdit(chatId, statusId, done);
  else await safeSend(chatId, done);
  return sent;
}

export { isPrivateChat };
