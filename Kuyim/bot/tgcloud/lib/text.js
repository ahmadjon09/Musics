// i18n + small text helpers. Pure module (no sdk imports) so node --test
// can exercise it locally; strings live in texts-data.js (generated from
// the legacy i18n.py — see scripts/gen-texts.py).

import { TEXTS } from './texts-data.js';

export const LANGS = { uz: "🇺🇿 O'zbekcha", ru: '🇷🇺 Русский', en: '🇬🇧 English' };
export const DEFAULT_LANG = 'en';

export function detectLang(user) {
  const code = String(user?.language_code || '').toLowerCase().split(/[-_]/)[0];
  return code in LANGS ? code : null;
}

export function userLang(row, user) {
  if (row?.language) return row.language;
  return detectLang(user) || DEFAULT_LANG;
}

// Keys that exist only in the tgcloud bot (admin panel, favorites, stats)
// — the rest come from the legacy TEXTS (texts-data.js).
const EXTRA_TEXTS = {
  admin_maintenance: { en: '🛠 Maintenance', ru: '🛠 Обслуживание', uz: '🛠 Texnik ishlar' },
  admin_clear_cache: { en: '🧹 Clear cache', ru: '🧹 Очистить кэш', uz: '🧹 Keshni tozalash' },
  admin_only: { en: 'Admins only.', ru: 'Только для администраторов.', uz: 'Faqat adminlar uchun.' },
  admin_panel: {
    en: '🛠 <b>Admin panel</b>\nMaintenance: {state}\nUsers: {users}\nCache entries: {cache}',
    ru: '🛠 <b>Панель администратора</b>\nОбслуживание: {state}\nПользователи: {users}\nЗаписи кэша: {cache}',
    uz: '🛠 <b>Admin paneli</b>\nTexnik ishlar: {state}\nFoydalanuvchilar: {users}\nKesh yozuvlari: {cache}',
  },
  maintenance_state_on: { en: 'ON', ru: 'ВКЛ', uz: 'YOQILGAN' },
  maintenance_state_off: { en: 'off', ru: 'выкл', uz: 'o‘chirilgan' },
  favorites_empty: {
    en: 'No favorites yet. Tap ⭐ under any track to save it.',
    ru: 'Избранного пока нет. Нажмите ⭐ под любым треком.',
    uz: 'Sevimlilar hali bo‘sh. Istalgan trek ostidagi ⭐ ni bosing.',
  },
  favorites_header: { en: '⭐ <b>Favorites</b>', ru: '⭐ <b>Избранное</b>', uz: '⭐ <b>Sevimlilar</b>' },
  history_empty: {
    en: 'No search history yet. Just send a song name.',
    ru: 'История поиска пуста. Просто отправьте название песни.',
    uz: 'Qidiruv tarixi bo‘sh. Qo‘shiq nomini yuboring.',
  },
  history_header: { en: '🕘 <b>Recent searches</b>', ru: '🕘 <b>Недавние запросы</b>', uz: '🕘 <b>So‘nggi qidiruvlar</b>' },
  stats_header: {
    en: '📊 Your stats\nSearches: {searches}\nPlays: {plays}\nRecognitions: {recognitions}',
    ru: '📊 Ваша статистика\nПоиск: {searches}\nПрослушиваний: {plays}\nРаспознаваний: {recognitions}',
    uz: '📊 Statistikangiz\nQidiruvlar: {searches}\nTinglashlar: {plays}\nAniqlashlar: {recognitions}',
  },
  fav_added: { en: '⭐ Added to favorites', ru: '⭐ Добавлено в избранное', uz: '⭐ Sevimlilarga qo‘shildi' },
  fav_removed: { en: 'Removed from favorites', ru: 'Удалено из избранного', uz: 'Sevimlilardan olib tashlandi' },
  ping_ok: { en: '🏓 Audio engine: {core}, yt-dlp {yt}', ru: '🏓 Аудиодвижок: {core}, yt-dlp {yt}', uz: '🏓 Audio dvigatel: {core}, yt-dlp {yt}' },
  setspace_usage: { en: 'Usage: /setspace https://your-space.hf.space', ru: 'Использование: /setspace https://your-space.hf.space', uz: 'Ishlatish: /setspace https://your-space.hf.space' },
  setspace_ok: { en: '✅ Audio engine URL updated.', ru: '✅ URL аудиодвижка обновлён.', uz: '✅ Audio dvigatel manzili yangilandi.' },
  cache_cleared: { en: '🧹 Cache cleared ({n} entries).', ru: '🧹 Кэш очищен ({n} записей).', uz: '🧹 Kesh tozalandi ({n} yozuv).' },
  listen_hint: {
    en: 'Send me a song name, an audio/voice/video file to identify, or a YouTube/SoundCloud link.',
    ru: 'Отправьте название песни, аудио/голосовое/видео для распознавания или ссылку YouTube/SoundCloud.',
    uz: 'Qo‘shiq nomi, aniqlash uchun audio/ovoz/video fayl yoki YouTube/SoundCloud havolasini yuboring.',
  },
};

export function t(lang, key, params = {}) {
  const entry = TEXTS[key] || EXTRA_TEXTS[key];
  if (!entry) return key;
  let text = entry[lang] || entry[DEFAULT_LANG] || key;
  for (const [name, value] of Object.entries(params)) {
    text = text.split(`{${name}}`).join(String(value ?? ''));
  }
  return text;
}

export function tracksCount(lang, n) {
  if (lang === 'uz') return `${n} ta trek`;
  if (lang === 'ru') {
    const last2 = n % 100;
    const last = n % 10;
    const word =
      last === 1 && last2 !== 11
        ? 'трек'
        : last >= 2 && last <= 4 && !(last2 >= 12 && last2 <= 14)
          ? 'трека'
          : 'треков';
    return `${n} ${word}`;
  }
  return `${n} track${n === 1 ? '' : 's'}`;
}

export function esc(text) {
  return String(text ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;');
}

export function shorten(text, limit = 42) {
  const s = String(text ?? '');
  return s.length > limit ? `${s.slice(0, limit - 1)}…` : s;
}

export function formatDuration(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function safeFilename(name) {
  const cleaned = String(name ?? '')
    .replace(/[^\w\- ]+/gu, '')
    .replace(/\s+/g, ' ')
    .trim();
  return (cleaned || 'track').slice(0, 120);
}

export function sourceKey(track) {
  return `${track?.source || 'youtube'}:${track?.id || ''}`;
}

export function parseSourceKey(key) {
  const idx = String(key || '').indexOf(':');
  if (idx < 0) return null;
  return { source: String(key).slice(0, idx), id: String(key).slice(idx + 1) };
}

const URL_RE = /https?:\/\/[^\s<>"']+/i;

export function findUrl(text) {
  const m = String(text || '').match(URL_RE);
  if (!m) return null;
  return m[0].replace(/[),.;:!?]+$/, '');
}

export function isPrivateChat(chat) {
  return chat?.type === 'private';
}

export function chunkText(text, size = 4000) {
  const chunks = [];
  let rest = String(text || '');
  while (rest.length > size) {
    let cut = rest.lastIndexOf('\n', size);
    if (cut < size * 0.5) cut = size;
    chunks.push(rest.slice(0, cut));
    rest = rest.slice(cut).replace(/^\n/, '');
  }
  if (rest) chunks.push(rest);
  return chunks;
}
