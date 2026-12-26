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
  chunkText,
  esc,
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
  return store.upsertUser({
    id: user.id,
    username: user.username,
    firstName: user.first_name,
    language: userLang(null, user),
    isAdmin: server.isAdminId(user.id),
  });
}

export function langOf(row, user) {
  return userLang(row, user);
}

export async function isAdminUser(row, user) {
  return Boolean(row?.isAdmin) || server.isAdminId(user?.id);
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

export async function deliverResults({ chatId, lang, tracks, header = '', query = '', userId, loadingMessageId = null, emptyText = null }) {
  if (!tracks?.length) {
    const text = emptyText || t(lang, 'nothing_found', { q: '' }).trim();
    if (loadingMessageId && (await safeEdit(chatId, loadingMessageId, text))) return;
    await safeSend(chatId, text);
    return null;
  }
  const sessionId = await store.saveSession({ chatId, userId, query, header, tracks });
  const text = resultsText(lang, tracks, 1, header);
  const kb = resultsKeyboard(lang, sessionId, tracks, 1);
  if (loadingMessageId && (await safeEdit(chatId, loadingMessageId, text, { reply_markup: kb }))) {
    return sessionId;
  }
  await safeSend(chatId, text, { reply_markup: kb });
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
    const text = t(lang, 'search_failed');
    if (loading && (await safeEdit(chatId, loading, text))) return null;
    await safeSend(chatId, text);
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

export async function playTrack({ chatId, lang, track, userId, replyToMessageId = null }) {
  if (!track?.id) {
    await safeSend(chatId, t(lang, 'track_failed'));
    return null;
  }
  const key = trackSourceKey(track);
  await store.cacheSet(`track:${key}`, track, 7 * 86400);
  const kb = audioKeyboard(lang, key, { shareQuery: `${track.artist || ''} ${track.title || ''}` });
  const base = {
    chat_id: chatId,
    title: track.title,
    performer: track.artist,
    duration: track.duration || undefined,
    reply_markup: kb,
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
    if (loading && (await safeEdit(chatId, loading, t(lang, 'identify_failed')))) return true;
    await safeSend(chatId, t(lang, 'identify_failed'));
    return true;
  }
  let result;
  try {
    const mime = file.mime_type || (media.kind === 'voice' ? 'audio/ogg' : undefined);
    result = await server.recognizeBytes(bytes, `upload-${file.file_unique_id || 'media'}`, mime);
  } catch (e) {
    console.error('recognize failed', e?.code || e);
    const text = e.code === 'too_short' ? t(lang, 'file_too_big_20') : t(lang, 'identify_failed');
    if (loading && (await safeEdit(chatId, loading, text))) return true;
    await safeSend(chatId, text);
    return true;
  }
  if (uniqueId) await store.saveRecognition(uniqueId, userId, result);
  if (userId) await store.bumpUserStat(userId, 'recognitions');
  return deliverRecognition(chatId, lang, result, userId, loading);
}

async function deliverRecognition(chatId, lang, result, userId, loading) {
  const recognized = result?.recognized;
  if (!recognized?.title) {
    const text = t(lang, 'not_recognized');
    if (loading && (await safeEdit(chatId, loading, text))) return true;
    await safeSend(chatId, text);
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
    const text = t(lang, 'link_failed');
    if (loading && (await safeEdit(chatId, loading, text))) return true;
    await safeSend(chatId, text);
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

export { isPrivateChat };
