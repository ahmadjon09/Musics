// handlers/inline_query.js — @bot <query> in any chat.
//
// Inline audio results cannot carry an uploaded file: Telegram fetches
// audio_url itself. The audio engine therefore serves each registered
// track at an HMAC-signed /api/v1/s/<sid> URL (search responses already
// carry stream_path). Absolute URL needs the configured SPACE_URL —
// without it we answer with a "press /start" article instead of dead
// results.

import { api } from 'sdk';
import * as flow from '../lib/flow.js';
import * as server from '../lib/server.js';
import * as store from '../lib/store.js';
import { audioKeyboard } from '../lib/keyboards.js';
import { sourceKey, t } from '../lib/text.js';

let _botUsername = null;
async function botUsername() {
  if (!_botUsername) {
    try { _botUsername = (await api.getMe())?.username || null; } catch { _botUsername = null; }
  }
  return _botUsername;
}

export default async function (query) {
  const user = query.from;
  const lang = flow.langOf(await flow.ensureUser(user), user);
  const q = String(query.query || '').trim();

  const answer = async (results, cacheTime = 300) => {
    try {
      await api.answerInlineQuery({
        inline_query_id: query.id,
        results,
        cache_time: cacheTime,
        is_personal: false,
      });
    } catch (e) {
      console.warn('answerInlineQuery failed', e?.description || e);
    }
  };

  if (!q) {
    await answer([{
      type: 'article',
      id: 'hint',
      title: t(lang, 'btn_try_inline'),
      description: t(lang, 'inline_hint'),
      input_message_content: { message_text: t(lang, 'inline_hint') },
    }], 0);
    return;
  }

  const base = await server.spaceUrl().catch(() => '');
  let tracks = [];
  try {
    tracks = await server.search(q, 30);
  } catch (e) {
    console.warn('inline search failed', e?.code || e);
    await answer([{
      type: 'article',
      id: 'failed',
      title: t(lang, 'search_failed'),
      input_message_content: { message_text: t(lang, 'search_failed') },
    }], 0);
    return;
  }

  const eligible = (tracks || []).filter(
    (tr) => tr.title && tr.id && tr.duration >= 50 && tr.duration <= 12 * 60,
  );
  const username = await botUsername();
  const results = [];
  for (const track of eligible) {
    const key = sourceKey(track);
    await store.cacheSet(`track:${key}`, track, 7 * 86400);
    const audioUrl = base && track.stream_path ? `${base}${track.stream_path}` : null;
    if (!audioUrl) continue;
    results.push({
      type: 'audio',
      id: key,
      audio_url: audioUrl,
      title: track.title,
      performer: track.artist || undefined,
      audio_duration: track.duration || undefined,
      thumb_url: track.cover || undefined,
      reply_markup: audioKeyboard(lang, key, {
        inline: true,
        botUsername: username || '',
        shareQuery: `${track.artist || ''} ${track.title || ''}`,
      }),
    });
  }

  if (!results.length) {
    await answer([{
      type: 'article',
      id: 'empty',
      title: t(lang, 'inline_press_start'),
      description: t(lang, 'nothing_found', { q }),
      input_message_content: { message_text: t(lang, 'inline_press_start', { bot: `@${username || 'bot'}` }) },
    }], 0);
    return;
  }
  await answer(results, 300);
}
