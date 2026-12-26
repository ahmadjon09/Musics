// Bot profile auto-setup: the bot configures itself — display name,
// per-language descriptions (setMyDescription / setMyShortDescription)
// and localized command lists (setMyCommands with language_code) — via
// the Bot API itself. Idempotent: the applied version is stored in
// settings.bot_profile_v; handlers trigger ensureBotProfile() when an
// admin shows up, /setupbot and the admin panel force a re-run.
//
// Bump BOT_PROFILE_VERSION (lib/profile-data.js) when texts/commands change.

import { api } from 'sdk';
import * as store from './store.js';
import {
  BOT_NAME,
  BOT_PROFILE_VERSION,
  botTextsFor,
  localizedCommands,
  profileLangs,
} from './profile-data.js';

export { BOT_NAME, BOT_PROFILE_VERSION, botTextsFor, localizedCommands };

let cachedUsername = null;
let setupInFlight = null;

export async function botUsername(force = false) {
  if (cachedUsername && !force) return cachedUsername;
  try {
    cachedUsername = (await api.getMe())?.username || null;
  } catch {
    cachedUsername = null;
  }
  return cachedUsername;
}

export async function botProfileVersion() {
  const v = await store.getSetting('bot_profile_v').catch(() => null);
  return v || '0';
}

export async function ensureBotProfile(force = false) {
  if (!force && (await botProfileVersion()) === String(BOT_PROFILE_VERSION)) {
    return true;
  }
  if (setupInFlight) return setupInFlight;
  setupInFlight = (async () => {
    try {
      await api.setMyName({ name: BOT_NAME });
      for (const lang of profileLangs()) {
        const { description, shortDescription } = botTextsFor(lang);
        await api.setMyDescription({ description, language_code: lang });
        await api.setMyShortDescription({
          short_description: shortDescription,
          language_code: lang,
        });
        await api.setMyCommands({
          commands: localizedCommands(lang),
          language_code: lang,
        });
      }
      // Default (no language) command list = the bot's default lang.
      await api.setMyCommands({ commands: localizedCommands('uz') });
      await store.setSetting('bot_profile_v', String(BOT_PROFILE_VERSION));
      await botUsername(true);
      return true;
    } catch (e) {
      console.error('bot profile setup failed', e?.description || e);
      return false;
    } finally {
      setupInFlight = null;
    }
  })();
  return setupInFlight;
}
