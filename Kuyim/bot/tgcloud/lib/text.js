// i18n + small text helpers. Pure module (no sdk imports) so node --test
// can exercise it locally; strings live in texts-data.js (generated —
// see scripts/gen-texts.py; 5 languages: uz/ru/en/tr/tg).

import { TEXTS } from './texts-data.js';

export const LANGS = {
  uz: "🇺🇿 O'zbekcha",
  ru: '🇷🇺 Русский',
  en: '🇬🇧 English',
  tr: '🇹🇷 Türkçe',
  tg: '🇹🇯 Тоҷикӣ',
};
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
  admin_maintenance: { en: '🛠 Maintenance', ru: '🛠 Обслуживание', uz: '🛠 Texnik ishlar', tr: '🛠 Bakım', tg: '🛠 Корҳои техникӣ' },
  admin_clear_cache: { en: '🧹 Clear cache', ru: '🧹 Очистить кэш', uz: '🧹 Keshni tozalash', tr: '🧹 Önbelleği temizle', tg: '🧹 Тоза кардани кэш' },
  admin_btn_stats: { en: '📊 Refresh stats', ru: '📊 Обновить статистику', uz: '📊 Statistikani yangilash', tr: '📊 İstatistikleri yenile', tg: '📊 Нави кардани омор' },
  admin_btn_prune: { en: '🧹 Prune expired now', ru: '🧹 Удалить истёкшее сейчас', uz: '🧹 Muddatini o‘tganlarni hozir o‘chirish', tr: '🛠 Süresi dolanları şimdi sil', tg: '🧹 Ҳоло тоза кардани гузаштаҳо' },
  admin_btn_setup: { en: '🤖 Bot profile setup', ru: '🤖 Настройка профиля бота', uz: '🤖 Bot profilini sozlash', tr: '🤖 Bot profilini kur', tg: '🤖 Танзими профили бот' },
  admin_btn_space: { en: '🔗 Engine URL', ru: '🔗 URL движка', uz: '🔗 Dvigatel manzili', tr: '🔗 Motor URL’si', tg: '🔗 Нишонии муҳаррик' },
  admin_only: { en: 'Admins only.', ru: 'Только для администраторов.', uz: 'Faqat adminlar uchun.', tr: 'Yalnızca yöneticiler için.', tg: 'Танҳо барои маъмурон.' },
  admin_panel: {
    en: '🛠 <b>Admin panel</b>\nMaintenance: {state}\nUsers: {users}\nCache entries: {cache}\nAudio engine: {space}\nBot profile: v{profile}',
    ru: '🛠 <b>Панель администратора</b>\nОбслуживание: {state}\nПользователи: {users}\nЗаписи кэша: {cache}\nАудиодвижок: {space}\nПрофиль бота: v{profile}',
    uz: '🛠 <b>Admin paneli</b>\nTexnik ishlar: {state}\nFoydalanuvchilar: {users}\nKesh yozuvlari: {cache}\nAudio dvigatel: {space}\nBot profili: v{profile}',
    tr: '🛠 <b>Yönetim paneli</b>\nBakım: {state}\nKullanıcılar: {users}\nÖnbellek kayıtları: {cache}\nSes motoru: {space}\nBot profili: v{profile}',
    tg: '🛠 <b>Панели маъмур</b>\nКорҳои техникӣ: {state}\nКорбарон: {users}\nСабтҳои кэш: {cache}\nМуҳаррики аудио: {space}\nПрофили бот: v{profile}',
  },
  maintenance_state_on: { en: 'ON', ru: 'ВКЛ', uz: 'YOQILGAN', tr: 'AÇIK', tg: 'ФАОЛ' },
  maintenance_state_off: { en: 'off', ru: 'выкл', uz: 'o‘chirilgan', tr: 'kapalı', tg: 'хомуш' },
  favorites_empty: {
    en: 'No favorites yet. Tap ⭐ under any track to save it.',
    ru: 'Избранного пока нет. Нажмите ⭐ под любым треком.',
    uz: 'Sevimlilar hali bo‘sh. Istalgan trek ostidagi ⭐ ni bosing.',
    tr: 'Henüz favori yok. Kaydetmek için herhangi bir parçanın altındaki ⭐ simgesine dokunun.',
    tg: 'Ҳоло дӯстдоштаҳо холӣ аст. Барои захира кардани ҳар трек ⭐-ро пахш кунед.',
  },
  favorites_header: { en: '⭐ <b>Favorites</b>', ru: '⭐ <b>Избранное</b>', uz: '⭐ <b>Sevimlilar</b>', tr: '⭐ <b>Favoriler</b>', tg: '⭐ <b>Дӯстдоштаҳо</b>' },
  history_empty: {
    en: 'No search history yet. Just send a song name.',
    ru: 'История поиска пуста. Просто отправьте название песни.',
    uz: 'Qidiruv tarixi bo‘sh. Qo‘shiq nomini yuboring.',
    tr: 'Henüz arama geçmişi yok. Bir şarkı adı göndermeniz yeterli.',
    tg: 'Ҳоло таърихи ҷустуҷӯ холӣ аст. Танҳо номи суруд фиристед.',
  },
  history_header: { en: '🕘 <b>Recent searches</b>', ru: '🕘 <b>Недавние запросы</b>', uz: '🕘 <b>So‘nggi qidiruvlar</b>', tr: '🕘 <b>Son aramalar</b>', tg: '🕘 <b>Ҷустуҷӯҳои охирин</b>' },
  stats_header: {
    en: '📊 Your stats\nSearches: {searches}\nPlays: {plays}\nRecognitions: {recognitions}',
    ru: '📊 Ваша статистика\nПоиск: {searches}\nПрослушиваний: {plays}\nРаспознаваний: {recognitions}',
    uz: '📊 Statistikangiz\nQidiruvlar: {searches}\nTinglashlar: {plays}\nAniqlashlar: {recognitions}',
    tr: '📊 İstatistikleriniz\nAramalar: {searches}\nDinlemeler: {plays}\nTanımalar: {recognitions}',
    tg: '📊 Омори шумо\nҶустуҷӯҳо: {searches}\nНавохтанҳо: {plays}\nШинохтанҳо: {recognitions}',
  },
  fav_added: { en: '⭐ Added to favorites', ru: '⭐ Добавлено в избранное', uz: '⭐ Sevimlilarga qo‘shildi', tr: '⭐ Favorilere eklendi', tg: '⭐ Ба дӯстдоштаҳо илова шуд' },
  fav_removed: { en: 'Removed from favorites', ru: 'Удалено из избранного', uz: 'Sevimlilardan olib tashlandi', tr: 'Favorilerden kaldırıldı', tg: 'Аз дӯстдоштаҳо нест карда шуд' },
  ping_ok: { en: '🏓 Audio engine: {core}, yt-dlp {yt}', ru: '🏓 Аудиодвижок: {core}, yt-dlp {yt}', uz: '🏓 Audio dvigatel: {core}, yt-dlp {yt}', tr: '🏓 Ses motoru: {core}, yt-dlp {yt}', tg: '🏓 Муҳаррики аудио: {core}, yt-dlp {yt}' },
  ping_token_missing: { en: '⚠️ The engine has no API token configured — set KUYIM_API_TOKEN on the Space (same value as the GitHub secret).', ru: '⚠️ На движке не настроен токен API — задайте KUYIM_API_TOKEN на Space (то же значение, что и в секрете GitHub).', uz: '⚠️ Dvigateldа API token sozlanmagan — Space’da KUYIM_API_TOKEN ni qo‘ying (GitHub secret’dagi bilan bir xil qiymat).', tr: '⚠️ Motorda API tokeni ayarlanmamış — Space’te KUYIM_API_TOKEN’i ayarlayın (GitHub gizli değeriyle aynı değer).', tg: '⚠️ Дар муҳаррик токени API танзим нашудааст — дар Space KUYIM_API_TOKEN-ро гузоред (ҳамон қимати сирри GitHub).' },
  ping_fail: { en: '🏓 Audio engine is unreachable right now.', ru: '🏓 Аудиодвижок сейчас недоступен.', uz: '🏓 Audio dvigatel hozircha mavjud emas.', tr: '🏓 Ses motoruna şu an ulaşılamıyor.', tg: '🏓 Муҳаррики аудио ҳоло дастнорас аст.' },
  setspace_usage: { en: 'Usage: /setspace https://your-space.hf.space', ru: 'Использование: /setspace https://your-space.hf.space', uz: 'Ishlatish: /setspace https://your-space.hf.space', tr: 'Kullanım: /setspace https://your-space.hf.space', tg: 'Истифода: /setspace https://your-space.hf.space' },
  setspace_ok: { en: '✅ Audio engine URL updated.', ru: '✅ URL аудиодвижка обновлён.', uz: '✅ Audio dvigatel manzili yangilandi.', tr: '✅ Ses motoru URL’si güncellendi.', tg: '✅ Нишонии муҳаррики аудио нав карда шуд.' },
  cache_cleared: { en: '🧹 Cache cleared ({n} entries).', ru: '🧹 Кэш очищен ({n} записей).', uz: '🧹 Kesh tozalandi ({n} yozuv).', tr: '🧹 Önbellek temizlendi ({n} kayıt).', tg: '🧹 Кэш тоза карда шуд ({n} сабт).' },
  prune_done: { en: '🧹 Cleanup finished.', ru: '🧹 Очистка завершена.', uz: '🧹 Tozalash yakunlandi.', tr: '🧹 Temizlik tamamlandı.', tg: '🧹 Тозакунӣ анҷом ёфт.' },
  setup_done: { en: '✅ Bot profile updated: names, descriptions and commands in all languages.', ru: '✅ Профиль бота обновлён: названия, описания и команды на всех языках.', uz: '✅ Bot profili yangilandi: nomlar, tavsiflar va komandalar barcha tillarda.', tr: '✅ Bot profili güncellendi: adlar, açıklamalar ve komutlar tüm dillerde.', tg: '✅ Профили бот нав карда шуд: номҳо, тавсифҳо ва фармонҳо дар ҳама забонҳо.' },
  setup_failed: { en: '⚠️ Bot profile setup failed — check the logs.', ru: '⚠️ Настройка профиля бота не удалась — смотрите логи.', uz: '⚠️ Bot profilini sozlashda xatolik — loglarni tekshiring.', tr: '⚠️ Bot profili kurulumu başarısız — günlükleri kontrol edin.', tg: '⚠️ Танзими профили бот ноком шуд — журналҳоро санҷед.' },
  playlist_usage: { en: 'Send like this: <code>/playlist YouTube playlist link</code>', ru: 'Отправьте так: <code>/playlist ссылка на плейлист YouTube</code>', uz: 'Shunday yuboring: <code>/playlist YouTube playlist havolasi</code>', tr: 'Şöyle gönderin: <code>/playlist YouTube oynatma listesi bağlantısı</code>', tg: 'Ин тавр фиристед: <code>/playlist пайванди плейлисти YouTube</code>' },
  playlist_hint: { en: '📃 This is a playlist link. Send it with <code>/playlist</code> to load all tracks.', ru: '📃 Это ссылка на плейлист. Отправьте её с <code>/playlist</code>, чтобы загрузить все треки.', uz: '📃 Bu playlist havolasi. Barcha treklarni yuklash uchun uni <code>/playlist</code> bilan yuboring.', tr: '📃 Bu bir oynatma listesi bağlantısı. Tüm parçaları yüklemek için <code>/playlist</code> ile gönderin.', tg: '📃 Ин пайванди плейлист аст. Барои бор кардани ҳама трекҳо онро бо <code>/playlist</code> фиристед.' },
  playlist_header: { en: '📃 <b>{title}</b>', ru: '📃 <b>{title}</b>', uz: '📃 <b>{title}</b>', tr: '📃 <b>{title}</b>', tg: '📃 <b>{title}</b>' },
  playlist_download_all: { en: '⬇️ Download all ({n})', ru: '⬇️ Скачать все ({n})', uz: '⬇️ Hammasini yuklash ({n})', tr: '⬇️ Tümünü indir ({n})', tg: '⬇️ Ҳамаро бор кунед ({n})' },
  playlist_progress: { en: '⬇️ Sending tracks… {done}/{total}', ru: '⬇️ Отправляю треки… {done}/{total}', uz: '⬇️ Treklar yuborilmoqda… {done}/{total}', tr: '⬇️ Parçalar gönderiliyor… {done}/{total}', tg: '⬇️ Трекҳо фириста мешаванд… {done}/{total}' },
  playlist_done: { en: '✅ Sent {sent} of {total} tracks.', ru: '✅ Отправлено треков: {sent} из {total}.', uz: '✅ {total} ta trekdan {sent} tasi yuborildi.', tr: '✅ {total} parçadan {sent} tanesi gönderildi.', tg: '✅ Аз {total} трек {sent} адад фириста шуд.' },
  playlist_failed: { en: 'Could not load this playlist.', ru: 'Не удалось загрузить этот плейлист.', uz: 'Bu playlistni yuklab bo‘lmadi.', tr: 'Bu oynatma listesi yüklenemedi.', tg: 'Ин плейлист бор карда нашуд.' },
  round_usage: { en: 'Reply <code>/round</code> to a video — or send a video with the caption <code>/round</code> — to turn it into a round video message.', ru: 'Ответьте <code>/round</code> на видео — или отправьте видео с подписью <code>/round</code> — чтобы превратить его в круглое видеосообщение.', uz: 'Videoga javoban <code>/round</code> yuboring — yoki videoni <code>/round</code> yozuvi bilan yuboring — uni yumaloq video xabarga aylantirish uchun.', tr: 'Bir videoya <code>/round</code> ile yanıt verin — ya da videoyu <code>/round</code> açıklamasıyla gönderin — onu yuvarlak video mesajına dönüştürmek için.', tg: 'Ба видео бо <code>/round</code> ҷавоб диҳед — ё видеоро бо сарлавҳаи <code>/round</code> фиристед — то онро ба паёми видеоии мудаввар табдил диҳед.' },
  round_failed: { en: 'Could not convert this video.', ru: 'Не удалось преобразовать это видео.', uz: 'Bu videoni aylantirib bo‘lmadi.', tr: 'Bu video dönüştürülemedi.', tg: 'Ин видео табдил дода нашуд.' },
  round_not_video: { en: 'That is not a video file.', ru: 'Это не видеофайл.', uz: 'Bu video fayl emas.', tr: 'Bu bir video dosyası değil.', tg: 'Ин файли видео нест.' },
  listen_hint: {
    en: 'Send me a song name, an audio/voice/video file to identify, or a YouTube/SoundCloud link.',
    ru: 'Отправьте название песни, аудио/голосовое/видео для распознавания или ссылку YouTube/SoundCloud.',
    uz: 'Qo‘shiq nomi, aniqlash uchun audio/ovoz/video fayl yoki YouTube/SoundCloud havolasini yuboring.',
    tr: 'Bana bir şarkı adı, tanımam için bir sesli mesaj/video ya da bir YouTube/SoundCloud bağlantısı gönderin.',
    tg: 'Ба ман номи суруд, файли аудио/овозӣ/видео барои шинохтан ё пайванди YouTube/SoundCloud фиристед.',
  },
  cmd_start: { en: 'Start the bot', ru: 'Запустить бота', uz: 'Botni boshlash', tr: 'Botu başlat', tg: 'Оғози бот' },
  cmd_playlist: { en: 'Load a YouTube playlist', ru: 'Загрузить плейлист YouTube', uz: 'YouTube playlistni yuklash', tr: 'YouTube oynatma listesini yükle', tg: 'Бор кардани плейлисти YouTube' },
  cmd_round: { en: 'Make a round video (reply to a video)', ru: 'Круглое видео (ответ на видео)', uz: 'Yumaloq video qilish (videoga javob)', tr: 'Yuvarlak video yap (videoya yanıt)', tg: 'Видеои мудаввар созед (ба видео ҷавоб)' },
  cmd_favorites: { en: 'My favorite tracks', ru: 'Мои избранные треки', uz: 'Sevimli treklarim', tr: 'Favori parçalarım', tg: 'Трекҳои дӯстдоштаам' },
  cmd_history: { en: 'Recent searches', ru: 'Недавние запросы', uz: 'So‘nggi qidiruvlar', tr: 'Son aramalar', tg: 'Ҷустуҷӯҳои охирин' },
  cmd_stats: { en: 'My stats', ru: 'Моя статистика', uz: 'Statistikam', tr: 'İstatistiklerim', tg: 'Омори ман' },
  cmd_ping: { en: 'Check the audio engine', ru: 'Проверить аудиодвижок', uz: 'Audio dvigatelni tekshirish', tr: 'Ses motorunu kontrol et', tg: 'Санҷидани муҳаррики аудио' },
  cmd_admin: { en: 'Admin panel', ru: 'Панель администратора', uz: 'Admin paneli', tr: 'Yönetim paneli', tg: 'Панели маъмур' },
  cmd_setupbot: { en: 'Set up bot commands & descriptions', ru: 'Настроить команды и описания бота', uz: 'Bot komanda va tavsiflarini sozlash', tr: 'Bot komutlarını ve açıklamalarını kur', tg: 'Танзими фармонҳо ва тавсифи бот' },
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
  if (lang === 'tr') return `${n} parça`;
  if (lang === 'tg') return `${n} трек`;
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

// How a link should be handled by the bot:
//   'playlist' -> YouTube playlist: needs the /playlist command
//   'audio'    -> music link (YouTube watch / SoundCloud): extract audio
//   'media'    -> everything else (X, Threads, Instagram, TikTok, ...):
//                 media post with photos/videos/GIFs/carousel
//   'skip'     -> not a parseable URL at all
export function linkKind(url) {
  let u;
  try {
    u = new URL(String(url || ''));
  } catch {
    return 'skip';
  }
  const host = u.hostname.toLowerCase();
  const isYt =
    host === 'youtu.be' || host === 'youtube.com' || host.endsWith('.youtube.com');
  if (host === 'soundcloud.com' || host.endsWith('.soundcloud.com')) return 'audio';
  if (isYt) {
    if (u.searchParams.has('list') || u.pathname === '/playlist') return 'playlist';
    return u.pathname.startsWith('/shorts/') ? 'media' : 'audio';
  }
  return 'media';
}

export function isPlaylistUrl(url) {
  return linkKind(url) === 'playlist';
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

// Does this message carry audio/video media the bot should process?
export function messageHasMedia(message) {
  if (message?.audio || message?.voice || message?.video_note || message?.video) return true;
  const doc = message?.document;
  if (doc?.file_id) {
    const mime = String(doc.mime_type || '');
    if (mime.startsWith('audio/') || mime.startsWith('video/')) return true;
  }
  return false;
}

// Group-noise gate: in non-private chats the bot only reacts to
// commands, media, links, replies to itself, or @mentions.
export function shouldHandleMessage(message, botUsernameValue) {
  const chat = message?.chat || {};
  if (chat.type === 'private' || !chat.type) return true;
  const text = String(message.text || message.caption || '');
  if (text.startsWith('/')) return true;
  if (messageHasMedia(message)) return true;
  if (findUrl(text)) return true;
  if (message.reply_to_message?.from?.is_bot) return true;
  if (botUsernameValue && text.toLowerCase().includes(`@${String(botUsernameValue).toLowerCase()}`)) {
    return true;
  }
  return false;
}

// May this user claim the first admin? Only in a private chat, and only
// when NO admin exists anywhere (neither ADMIN_IDS config nor the DB).
// This unblocks the deadlock where ADMIN_IDS was left empty in CI:
// without a claim path nobody could ever open /admin or /setupbot.
export function canClaimAdmin({ hasConfigAdmins, hasDbAdmin, priv }) {
  return Boolean(priv) && !hasConfigAdmins && !hasDbAdmin;
}
