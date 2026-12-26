// Inline keyboards + callback_data codec. Pure module (node-testable).
//
// callback_data formats (all <= 64 bytes):
//   dl:<sessionId>:<trackIndex>   play track from a results session
//   pg:<sessionId>:<page>         results pagination
//   lyr:<sourceKey>               lyrics for a track (under sent audio)
//   sim:<sourceKey>               similar tracks
//   fav:<sourceKey>               toggle favorite
//   hq:<historyId>                re-run a history search
//   lang:<code> | langmenu        language picker
//   help:<section|back>           help sections
//   adm:maint|adm:clear|adm:stats|adm:prune|adm:setup|adm:space
//   pldl:<sessionId>              playlist: download all tracks
//   noop

import { LANGS, t } from './text.js';

export const TRACKS_PER_PAGE = 10;

export function pageCount(total) {
  return Math.max(1, Math.ceil(total / TRACKS_PER_PAGE));
}

export function clampPage(page, total) {
  const pages = pageCount(total);
  return Math.min(Math.max(1, page || 1), pages);
}

function btn(text, callbackData) {
  return { text, callback_data: callbackData };
}

export function resultsKeyboard(lang, sessionId, tracks, page, { downloadAll = false } = {}) {
  const totalPages = pageCount(tracks.length);
  const current = clampPage(page, tracks.length);
  const start = (current - 1) * TRACKS_PER_PAGE;
  const rows = [];
  const numbers = [];
  for (let i = start; i < Math.min(start + TRACKS_PER_PAGE, tracks.length); i++) {
    numbers.push(btn(String(i + 1), `dl:${sessionId}:${i}`));
  }
  for (let i = 0; i < numbers.length; i += 5) rows.push(numbers.slice(i, i + 5));
  if (totalPages > 1) {
    const nav = [];
    if (current > 1) nav.push(btn('‹', `pg:${sessionId}:${current - 1}`));
    nav.push(btn(`${current} / ${totalPages}`, 'noop'));
    if (current < totalPages) nav.push(btn('›', `pg:${sessionId}:${current + 1}`));
    rows.push(nav);
  }
  if (downloadAll && tracks.length > 1) {
    rows.push([btn(t(lang, 'playlist_download_all', { n: tracks.length }), `pldl:${sessionId}`)]);
  }
  return { inline_keyboard: rows };
}

export function audioKeyboard(
  lang,
  sourceKeyValue,
  { inline = false, shareQuery = '', botUsername = '' } = {},
) {
  const rows = [];
  const share = { text: t(lang, 'btn_share'), switch_inline_query: String(shareQuery).slice(0, 200) };
  if (inline && botUsername) {
    // Inline messages live in other chats: deep links back into the bot.
    rows.push([
      { text: t(lang, 'btn_lyrics'), url: `https://t.me/${botUsername}?start=ly-${sourceKeyValue}` },
      { text: t(lang, 'btn_similar'), url: `https://t.me/${botUsername}?start=sim-${sourceKeyValue}` },
    ]);
  } else {
    rows.push([
      btn(t(lang, 'btn_lyrics'), `lyr:${sourceKeyValue}`),
      btn(t(lang, 'btn_similar'), `sim:${sourceKeyValue}`),
      btn('⭐', `fav:${sourceKeyValue}`),
    ]);
  }
  rows.push([share]);
  return { inline_keyboard: rows };
}

export function languageKeyboard(lang, selected) {
  void lang;
  const entries = Object.entries(LANGS);
  const rows = [];
  for (let i = 0; i < entries.length; i += 2) {
    rows.push(entries.slice(i, i + 2).map(([code, name]) =>
      btn(`${code === selected ? '✓ ' : ''}${name}`, `lang:${code}`)));
  }
  return { inline_keyboard: rows };
}

export function helpKeyboard(lang) {
  return {
    inline_keyboard: [
      [
        btn(t(lang, 'btn_help_search'), 'help:search'),
        btn(t(lang, 'btn_help_download'), 'help:download'),
      ],
      [
        btn(t(lang, 'btn_help_commands'), 'help:commands'),
        btn(t(lang, 'btn_help_support'), 'help:support'),
      ],
      [
        { text: t(lang, 'btn_try_inline'), switch_inline_query_current_chat: '' },
        { text: t(lang, 'btn_share_bot'), switch_inline_query: '' },
      ],
      [btn(t(lang, 'btn_language'), 'langmenu')],
    ],
  };
}

export function helpSectionKeyboard(lang) {
  return {
    inline_keyboard: [
      [
        btn(t(lang, 'btn_help_search'), 'help:search'),
        btn(t(lang, 'btn_help_download'), 'help:download'),
      ],
      [
        btn(t(lang, 'btn_help_commands'), 'help:commands'),
        btn(t(lang, 'btn_help_support'), 'help:support'),
      ],
      [btn(t(lang, 'btn_help_back'), 'help:back'), btn(t(lang, 'btn_language'), 'langmenu')],
    ],
  };
}

export function historyKeyboard(lang, rows) {
  return {
    inline_keyboard: rows.map((r) =>
      [btn(`🔎 ${r.query.slice(0, 40)}`, `hq:${r.id}`)],
    ),
  };
  void lang;
}

export function adminKeyboard(lang) {
  return {
    inline_keyboard: [
      [btn(t(lang, 'admin_btn_stats'), 'adm:stats')],
      [btn(t(lang, 'admin_maintenance'), 'adm:maint')],
      [btn(t(lang, 'admin_clear_cache'), 'adm:clear')],
      [btn(t(lang, 'admin_btn_prune'), 'adm:prune')],
      [btn(t(lang, 'admin_btn_setup'), 'adm:setup')],
      [btn(t(lang, 'admin_btn_space'), 'adm:space')],
    ],
  };
}

export function parseCallback(data) {
  const s = String(data || '');
  if (s === 'noop') return { action: 'noop' };
  if (s === 'langmenu') return { action: 'langmenu' };
  let m;
  if ((m = s.match(/^dl:(\d+):(\d+)$/))) return { action: 'play', sessionId: Number(m[1]), index: Number(m[2]) };
  if ((m = s.match(/^pg:(\d+):(\d+)$/))) return { action: 'page', sessionId: Number(m[1]), page: Number(m[2]) };
  if ((m = s.match(/^lang:([a-z]{2})$/)) && m[1] in LANGS) return { action: 'lang', lang: m[1] };
  if ((m = s.match(/^help:([a-z]+)$/))) return { action: 'help', section: m[1] };
  if ((m = s.match(/^(lyr|sim|fav):(.+)$/))) {
    return { action: m[1], sourceKey: m[2] };
  }
  if ((m = s.match(/^hq:(\d+)$/))) return { action: 'history', id: Number(m[1]) };
  if ((m = s.match(/^pldl:(\d+)$/))) return { action: 'playlist_download', sessionId: Number(m[1]) };
  if (s === 'adm:maint') return { action: 'adm_maint' };
  if (s === 'adm:clear') return { action: 'adm_clear' };
  if (s === 'adm:stats') return { action: 'adm_stats' };
  if (s === 'adm:prune') return { action: 'adm_prune' };
  if (s === 'adm:setup') return { action: 'adm_setup' };
  if (s === 'adm:space') return { action: 'adm_space' };
  return { action: 'unknown', raw: s };
}
