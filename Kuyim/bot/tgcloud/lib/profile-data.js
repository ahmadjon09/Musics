// Pure bot-profile data (no sdk imports — unit-testable under node --test).
// lib/botsetup.js applies this through the Bot API.

import { LANGS, t } from './text.js';

export const BOT_PROFILE_VERSION = 2;
export const BOT_NAME = '🎵 Kuyim';

// [command, i18n key for its description]
export const COMMAND_DEFS = [
  ['start', 'cmd_start'],
  ['search', 'cmd_search'],
  ['lyrics', 'cmd_lyrics'],
  ['playlist', 'cmd_playlist'],
  ['round', 'cmd_round'],
  ['favorites', 'cmd_favorites'],
  ['history', 'cmd_history'],
  ['stats', 'cmd_stats'],
  ['lang', 'cmd_lang'],
  ['ping', 'cmd_ping'],
  ['help', 'cmd_help'],
];

export function localizedCommands(lang) {
  return COMMAND_DEFS.map(([command, key]) => ({
    command,
    description: t(lang, key),
  }));
}

export function botTextsFor(lang) {
  return {
    description: t(lang, 'bot_description'),
    shortDescription: t(lang, 'bot_short_description'),
  };
}

export function profileLangs() {
  return Object.keys(LANGS);
}
