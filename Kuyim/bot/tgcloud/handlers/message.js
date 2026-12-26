// handlers/message.js — text commands, plain-text search, media
// recognition, and link -> audio extraction.
//
// Media routing (the tgcloud side of "video/audio separation"):
//   audio / voice / video / video_note / audio-video document
//     -> bytes to the audio engine (ffmpeg lives there; a V8 isolate
//        has no ffmpeg, no fs and no WASM — see lib/flow.js)
//   a URL in the text
//     -> server /extract-audio (yt-dlp + ffmpeg on the Space)
//   anything else
//     -> music search

import { api } from 'sdk';
import * as flow from '../lib/flow.js';
import * as server from '../lib/server.js';
import * as store from '../lib/store.js';
import { adminKeyboard, helpKeyboard, historyKeyboard, languageKeyboard } from '../lib/keyboards.js';
import { esc, findUrl, t } from '../lib/text.js';


function parseCommand(text) {
  const m = String(text || '').match(/^\/([a-zA-Z_]+)(?:@\w+)?(?:\s+([\s\S]*))?$/);
  if (!m) return null;
  return { name: m[1].toLowerCase(), args: (m[2] || '').trim() };
}

let _botUsername = null;
async function showHelp(chatId, lang) {
  if (!_botUsername) {
    try { _botUsername = (await api.getMe())?.username || null; } catch { _botUsername = null; }
  }
  const me = _botUsername ? `@${_botUsername}` : '@bot';
  await flow.safeSend(chatId, t(lang, 'help', { me: esc(me) }), {
    reply_markup: helpKeyboard(lang),
    link_preview_options: { is_disabled: true },
  });
}

export default async function (message) {
  const chatId = message.chat?.id;
  const user = message.from;
  if (!chatId || !user) return;

  const row = await flow.ensureUser(user);
  const lang = flow.langOf(row, user);
  const admin = await flow.isAdminUser(row, user);
  const text = String(message.text || message.caption || '');
  const command = parseCommand(text);

  // Maintenance gate: admins always pass; /start and /help stay readable.
  if ((await store.maintenanceOn()) && !admin && !(command && ['start', 'help'].includes(command.name))) {
    await flow.safeSend(chatId, t(lang, 'maintenance_hold'));
    return;
  }

  // Media files go to recognition before any text handling.
  if (flow.mediaFileOf(message)) {
    await flow.recognizeMessage({ chatId, lang, message, userId: user.id });
    return;
  }
  if (!text.trim()) return;

  await flow.chatAction(chatId, 'typing');

  if (command) {
    switch (command.name) {
      case 'start': {
        const payload = command.args.split(/\s+/)[0] || '';
        await flow.safeSend(chatId, t(lang, 'welcome'), {
          reply_markup: helpKeyboard(lang),
          link_preview_options: { is_disabled: true },
        });
        // Deep links from inline audio buttons: ly-<sourceKey>, sim-<sourceKey>
        if (payload.startsWith('ly-') || payload.startsWith('sim-')) {
          const key = payload.slice(3);
          const track = await flow.fetchTrackBySourceKey(key).catch(() => null);
          if (track) {
            if (payload.startsWith('ly-')) await flow.sendLyricsForTrack({ chatId, lang, track });
            else await flow.sendSimilar({ chatId, lang, track, userId: user.id });
          }
        }
        return;
      }
      case 'help':
        await showHelp(chatId, lang);
        return;
      case 'lang':
      case 'language':
        await flow.safeSend(chatId, t(lang, 'choose_lang'), { reply_markup: languageKeyboard(lang, lang) });
        return;
      case 'search': {
        if (!command.args) {
          await flow.safeSend(chatId, t(lang, 'search_usage'));
          return;
        }
        await flow.doSearch({ chatId, lang, query: command.args, userId: user.id, replyToMessageId: message.message_id });
        return;
      }
      case 'lyrics': {
        const replied = message.reply_to_message;
        const track = replied?.audio
          ? { artist: replied.audio.performer || '', title: replied.audio.title || '' }
          : null;
        if (track?.title || track?.artist) {
          await flow.sendLyricsForTrack({ chatId, lang, track });
        } else if (command.args) {
          await flow.sendLyricsForTrack({ chatId, lang, track: { artist: '', title: command.args } });
        } else {
          await flow.safeSend(chatId, t(lang, 'lyrics_usage'));
        }
        return;
      }
      case 'favorites': {
        const tracks = await store.listFavorites(user.id, 30);
        if (!tracks.length) {
          await flow.safeSend(chatId, t(lang, 'favorites_empty'));
          return;
        }
        await flow.deliverResults({
          chatId, lang, tracks, header: t(lang, 'favorites_header'),
          query: 'favorites', userId: user.id,
        });
        return;
      }
      case 'history': {
        const rows = await store.listHistory(user.id, 8);
        if (!rows.length) {
          await flow.safeSend(chatId, t(lang, 'history_empty'));
          return;
        }
        await flow.safeSend(chatId, t(lang, 'history_header'), { reply_markup: historyKeyboard(lang, rows) });
        return;
      }
      case 'stats': {
        const fresh = await store.getUser(user.id);
        await flow.safeSend(chatId, t(lang, 'stats_header', {
          searches: fresh?.searches ?? 0,
          plays: fresh?.plays ?? 0,
          recognitions: fresh?.recognitions ?? 0,
        }));
        return;
      }
      case 'ping': {
        try {
          const h = await server.health();
          await flow.safeSend(chatId, t(lang, 'ping_ok', { core: h.core, yt: h.yt_dlp }));
        } catch (e) {
          await flow.safeSend(chatId, `🏓 ⚠️ ${esc(e.message || 'unreachable')}`);
        }
        return;
      }
      case 'admin': {
        if (!admin) {
          await flow.safeSend(chatId, t(lang, 'admin_only'));
          return;
        }
        const maint = await store.maintenanceOn();
        await flow.safeSend(chatId, t(lang, 'admin_panel', {
          state: maint ? t(lang, 'maintenance_state_on') : t(lang, 'maintenance_state_off'),
          users: await store.countUsers(),
          cache: await store.countCache(),
        }), { reply_markup: adminKeyboard(lang) });
        return;
      }
      case 'setspace': {
        if (!admin || !flow.isPrivateChat(message.chat)) {
          await flow.safeSend(chatId, t(lang, 'admin_only'));
          return;
        }
        const url = command.args.split(/\s+/)[0] || '';
        if (!/^https?:\/\//i.test(url)) {
          await flow.safeSend(chatId, t(lang, 'setspace_usage'));
          return;
        }
        await store.setSetting('space_url', url.replace(/\/+$/, ''));
        await flow.safeSend(chatId, t(lang, 'setspace_ok'));
        return;
      }
      default:
        await flow.safeSend(chatId, t(lang, 'unknown_command'));
        return;
    }
  }

  // Links: music links and other video links both become audio via the
  // engine's extract-audio endpoint.
  const url = findUrl(text);
  if (url) {
    await flow.extractAudioFromLink({ chatId, lang, url, replyToMessageId: message.message_id });
    return;
  }

  // Plain text = search (legacy behavior).
  await flow.doSearch({ chatId, lang, query: text.trim(), userId: user.id, replyToMessageId: message.message_id });
}
