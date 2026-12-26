// handlers/message.js — text commands, plain-text search, media
// recognition, round-video conversion, and link handling.
//
// Routing summary (see lib/flow.js for the flows):
//   /round (reply to a video, or a video with caption "/round")
//     -> server /roundify -> round video message
//   audio / voice / video / video_note / audio-video document
//     -> bytes to the audio engine for recognition (ffmpeg lives there;
//        a V8 isolate has no ffmpeg, no fs and no WASM)
//   a URL in the text (lib/text.js linkKind):
//     playlist URL -> hint to use /playlist
//     music URL    -> server /extract-audio
//     other URL    -> server /extract-media (X/Threads/IG/... posts,
//                     photos + GIFs + videos + carousels preserved)
//   anything else in private chats
//     -> music search
// In group chats only commands, media, links, replies to the bot and
// @mentions are handled — plain chatter is ignored silently.

import * as botsetup from '../lib/botsetup.js';
import * as flow from '../lib/flow.js';
import * as server from '../lib/server.js';
import * as store from '../lib/store.js';
import { adminKeyboard, helpKeyboard, historyKeyboard, languageKeyboard } from '../lib/keyboards.js';
import { esc, findUrl, linkKind, shouldHandleMessage, t } from '../lib/text.js';

function parseCommand(text) {
  const m = String(text || '').match(/^\/([a-zA-Z_]+)(?:@\w+)?(?:\s+([\s\S]*))?$/);
  if (!m) return null;
  return { name: m[1].toLowerCase(), args: (m[2] || '').trim() };
}

async function showHelp(chatId, lang) {
  const username = await botsetup.botUsername();
  const me = username ? `@${username}` : '@bot';
  await flow.safeSend(chatId, t(lang, 'help', { me: esc(me) }), {
    reply_markup: helpKeyboard(lang),
    link_preview_options: { is_disabled: true },
  });
}

async function engineStatusLine() {
  const url = (await server.spaceUrl().catch(() => '')) || '—';
  try {
    const h = await server.health();
    return `${url} · token ${h.api_token_configured ? 'set' : 'MISSING'} · engine ok`;
  } catch {
    return `${url} · engine unreachable`;
  }
}

async function adminPanelText(lang) {
  const maint = await store.maintenanceOn();
  return t(lang, 'admin_panel', {
    state: maint ? t(lang, 'maintenance_state_on') : t(lang, 'maintenance_state_off'),
    users: await store.countUsers(),
    cache: await store.countCache(),
    space: esc(await engineStatusLine()),
    profile: await botsetup.botProfileVersion(),
  });
}

export default async function (message) {
  const chatId = message.chat?.id;
  const user = message.from;
  if (!chatId || !user) return;

  const text = String(message.text || message.caption || '');
  const command = parseCommand(text);

  // Group-noise gate first: ignored chatter costs no DB writes and
  // produces no messages at all.
  if (message.chat?.type && message.chat.type !== 'private') {
    const username = await botsetup.botUsername().catch(() => null);
    if (!shouldHandleMessage(message, username)) return;
  }

  const row = await flow.ensureUser(user);
  const lang = flow.langOf(row, user);
  let admin = await flow.isAdminUser(row, user);

  // First-admin claim (private chat only): if no admin was configured
  // (ADMIN_IDS empty), /admin or /setupbot promotes the sender so the
  // bot can never deadlock with zero admins.
  if (!admin && command && (command.name === 'setupbot' || command.name === 'admin')) {
    admin = await flow.tryClaimAdmin(user, message.chat);
  }

  // The bot configures its own profile (names, localized descriptions
  // and commands) the first time an admin talks to it — and after every
  // BOT_PROFILE_VERSION bump.
  if (admin) {
    await botsetup.ensureBotProfile().catch(() => false);
  }

  // Maintenance gate: admins always pass; /start and /help stay readable.
  if ((await store.maintenanceOn()) && !admin && !(command && ['start', 'help'].includes(command.name))) {
    await flow.safeSend(chatId, t(lang, 'maintenance_hold'));
    return;
  }

  // /round targets the replied-to video, or the video this very message
  // carries (caption command). Must run before recognition routing.
  if (command?.name === 'round') {
    const replied = message.reply_to_message;
    const target = replied && flow.mediaFileOf(replied)
      ? replied
      : flow.mediaFileOf(message)
        ? message
        : null;
    if (!target) {
      await flow.safeSend(chatId, t(lang, 'round_usage'));
      return;
    }
    await flow.roundifyMessage({ chatId, lang, message: target });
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
      case 'playlist': {
        const url = findUrl(command.args) || command.args;
        if (!url || !/^https?:\/\//i.test(url)) {
          await flow.safeSend(chatId, t(lang, 'playlist_usage'));
          return;
        }
        await flow.startPlaylist({ chatId, lang, url, userId: user.id, replyToMessageId: message.message_id });
        return;
      }
      case 'round':
        // Unreachable (handled above); kept as a safe fallback.
        await flow.safeSend(chatId, t(lang, 'round_usage'));
        return;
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
          let text = t(lang, 'ping_ok', { core: h.core, yt: h.yt_dlp });
          if (h.api_token_configured === false) {
            text += `\n${t(lang, 'ping_token_missing')}`;
          }
          await flow.safeSend(chatId, text);
        } catch {
          await flow.safeSend(chatId, t(lang, 'ping_fail'));
        }
        return;
      }
      case 'admin': {
        if (!admin) {
          await flow.safeSend(chatId, t(lang, 'admin_only'));
          return;
        }
        await flow.safeSend(chatId, await adminPanelText(lang), { reply_markup: adminKeyboard(lang) });
        return;
      }
      case 'setupbot': {
        if (!admin) {
          await flow.safeSend(chatId, t(lang, 'admin_only'));
          return;
        }
        const ok = await botsetup.ensureBotProfile(true);
        await flow.safeSend(chatId, t(lang, ok ? 'setup_done' : 'setup_failed'));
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

  // Links by kind: playlist (needs /playlist), music (audio), everything
  // else as a media post (photos / GIFs / videos / carousels).
  const url = findUrl(text);
  if (url) {
    const kind = linkKind(url);
    if (kind === 'playlist') {
      await flow.safeSend(chatId, t(lang, 'playlist_hint'));
      return;
    }
    if (kind === 'media') {
      await flow.deliverLinkMedia({ chatId, lang, url, replyToMessageId: message.message_id });
      return;
    }
    if (kind === 'audio') {
      await flow.extractAudioFromLink({ chatId, lang, url, replyToMessageId: message.message_id });
      return;
    }
  }

  // Plain text = search (legacy behavior, private chats and bot mentions).
  await flow.doSearch({ chatId, lang, query: text.trim(), userId: user.id, replyToMessageId: message.message_id });
}
