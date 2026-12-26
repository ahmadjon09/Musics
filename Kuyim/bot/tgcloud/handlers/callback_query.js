// handlers/callback_query.js — every inline button in the bot:
// results pagination + play, lyrics/similar/favorite under sent audio,
// language picker, help sections, history re-run, admin actions.

import { api } from 'sdk';
import * as botsetup from '../lib/botsetup.js';
import * as flow from '../lib/flow.js';
import * as server from '../lib/server.js';
import * as store from '../lib/store.js';
import {
  adminKeyboard,
  helpKeyboard,
  helpSectionKeyboard,
  languageKeyboard,
  parseCallback,
  resultsKeyboard,
} from '../lib/keyboards.js';
import { esc, t } from '../lib/text.js';

async function panelText(lang) {
  const maint = await store.maintenanceOn();
  const url = (await server.spaceUrl().catch(() => '')) || '—';
  let status;
  try {
    const h = await server.health();
    status = `${url} · token ${h.api_token_configured ? 'set' : 'MISSING'} · engine ok`;
  } catch {
    status = `${url} · engine unreachable`;
  }
  return t(lang, 'admin_panel', {
    state: maint ? t(lang, 'maintenance_state_on') : t(lang, 'maintenance_state_off'),
    users: await store.countUsers(),
    cache: await store.countCache(),
    space: esc(status),
    profile: await botsetup.botProfileVersion(),
  });
}

async function answer(id, text) {
  try {
    await api.answerCallbackQuery({ callback_query_id: id, ...(text ? { text } : {}) });
  } catch {
    /* button may already be stale — never let that break the handler */
  }
}

export default async function (call) {
  const parsed = parseCallback(call.data);
  const chatId = call.message?.chat?.id;
  const messageId = call.message?.message_id;
  const user = call.from;
  if (!chatId || !user) {
    await answer(call.id);
    return;
  }
  const row = await flow.ensureUser(user);
  const lang = flow.langOf(row, user);
  const admin = await flow.isAdminUser(row, user);

  switch (parsed.action) {
    case 'noop':
      await answer(call.id);
      return;

    case 'langmenu':
      await answer(call.id);
      await flow.safeEdit(chatId, messageId, t(lang, 'choose_lang'), {
        reply_markup: languageKeyboard(lang, lang),
      });
      return;

    case 'lang': {
      await store.setUserLanguage(user.id, parsed.lang);
      await answer(call.id, t(parsed.lang, 'lang_set'));
      await flow.safeEdit(chatId, messageId, t(parsed.lang, 'choose_lang'), {
        reply_markup: languageKeyboard(parsed.lang, parsed.lang),
      });
      return;
    }

    case 'help': {
      await answer(call.id);
      const known = ['search', 'download', 'commands', 'support'];
      if (known.includes(parsed.section)) {
        let me = '@bot';
        try { me = `@${(await api.getMe())?.username || 'bot'}`; } catch { /* keep fallback */ }
        const edited = await flow.safeEdit(chatId, messageId, t(lang, `help_body_${parsed.section}`, { me: esc(me) }), {
          reply_markup: helpSectionKeyboard(lang),
        });
        if (!edited) await flow.safeSend(chatId, t(lang, `help_body_${parsed.section}`, { me: esc(me) }), { reply_markup: helpSectionKeyboard(lang) });
      } else {
        await flow.safeEdit(chatId, messageId, t(lang, 'help_menu', { me: '@bot' }), { reply_markup: helpKeyboard(lang) });
      }
      return;
    }

    case 'page': {
      const session = await store.getSession(parsed.sessionId);
      if (!session) {
        await answer(call.id, t(lang, 'results_expired'));
        return;
      }
      await answer(call.id);
      const tracks = session.tracksJson || [];
      await flow.safeEdit(chatId, messageId, flow.resultsText(lang, tracks, parsed.page, session.header || ''), {
        reply_markup: resultsKeyboard(lang, session.id, tracks, parsed.page),
      });
      return;
    }

    case 'play': {
      const session = await store.getSession(parsed.sessionId);
      const track = session?.tracksJson?.[parsed.index];
      if (!track) {
        await answer(call.id, t(lang, 'results_expired'));
        return;
      }
      await answer(call.id, t(lang, 'loading'));
      await flow.playTrack({ chatId, lang, track, userId: user.id });
      return;
    }

    case 'lyr': {
      await answer(call.id);
      const track = await flow.fetchTrackBySourceKey(parsed.sourceKey).catch(() => null);
      if (track) await flow.sendLyricsForTrack({ chatId, lang, track });
      else await flow.safeSend(chatId, t(lang, 'results_expired'));
      return;
    }

    case 'sim': {
      await answer(call.id);
      const track = await flow.fetchTrackBySourceKey(parsed.sourceKey).catch(() => null);
      if (track) await flow.sendSimilar({ chatId, lang, track, userId: user.id });
      else await flow.safeSend(chatId, t(lang, 'results_expired'));
      return;
    }

    case 'fav': {
      const track = await flow.fetchTrackBySourceKey(parsed.sourceKey).catch(() => null);
      if (!track) {
        await answer(call.id, t(lang, 'results_expired'));
        return;
      }
      const isFav = await store.isFavorite(user.id, track);
      if (isFav) {
        await store.removeFavorite(user.id, track);
        await answer(call.id, t(lang, 'fav_removed'));
      } else {
        await store.addFavorite(user.id, track);
        await answer(call.id, t(lang, 'fav_added'));
      }
      return;
    }

    case 'history': {
      await answer(call.id);
      const entry = await store.getHistory(parsed.id);
      if (entry && entry.userId === user.id) {
        await flow.doSearch({ chatId, lang, query: entry.query, userId: user.id });
      }
      return;
    }

    case 'playlist_download': {
      await answer(call.id, t(lang, 'loading'));
      await flow.downloadSessionTracks({ chatId, lang, sessionId: parsed.sessionId, userId: user.id });
      return;
    }

    case 'adm_stats': {
      if (!admin) { await answer(call.id, t(lang, 'admin_only')); return; }
      await answer(call.id);
      await flow.safeEdit(chatId, messageId, await panelText(lang), { reply_markup: adminKeyboard(lang) });
      return;
    }

    case 'adm_maint': {
      if (!admin) { await answer(call.id, t(lang, 'admin_only')); return; }
      const next = !(await store.maintenanceOn());
      await store.setSetting('maintenance', next ? '1' : '0');
      await answer(call.id, `${next ? '🛠' : '✅'} ${next ? t(lang, 'maintenance_state_on') : t(lang, 'maintenance_state_off')}`);
      await flow.safeEdit(chatId, messageId, await panelText(lang), { reply_markup: adminKeyboard(lang) });
      return;
    }

    case 'adm_prune': {
      if (!admin) { await answer(call.id, t(lang, 'admin_only')); return; }
      await store.pruneExpired();
      await answer(call.id, t(lang, 'prune_done'));
      await flow.safeEdit(chatId, messageId, await panelText(lang), { reply_markup: adminKeyboard(lang) });
      return;
    }

    case 'adm_setup': {
      if (!admin) { await answer(call.id, t(lang, 'admin_only')); return; }
      const ok = await botsetup.ensureBotProfile(true);
      await answer(call.id, t(lang, ok ? 'setup_done' : 'setup_failed'));
      await flow.safeEdit(chatId, messageId, await panelText(lang), { reply_markup: adminKeyboard(lang) });
      return;
    }

    case 'adm_space': {
      if (!admin) { await answer(call.id, t(lang, 'admin_only')); return; }
      const url = (await server.spaceUrl().catch(() => '')) || '—';
      await answer(call.id, esc(url).slice(0, 190));
      return;
    }

    case 'adm_clear': {
      if (!admin) { await answer(call.id, t(lang, 'admin_only')); return; }
      const n = await store.clearCache();
      await answer(call.id, t(lang, 'cache_cleared', { n }));
      return;
    }

    default:
      await answer(call.id);
  }
}
