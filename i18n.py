"""Bot texts in Uzbek, Russian and English.

The language is set per handler call (thread-local, telebot runs every update in one
worker thread), so `t("key")` anywhere below a handler returns the user's language.
"""

import threading

LANGS = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}
DEFAULT_LANG = "en"

_ctx = threading.local()


def set_lang(lang):
    _ctx.lang = lang if lang in LANGS else DEFAULT_LANG


def current_lang():
    return getattr(_ctx, "lang", DEFAULT_LANG)


def t(key, lang=None, **kwargs):
    entry = TEXTS[key]
    text = entry.get(lang or current_lang()) or entry[DEFAULT_LANG]
    return text.format(**kwargs) if kwargs else text


def tracks_count(n):
    lang = current_lang()
    if lang == "uz":
        return f"{n} ta trek"
    if lang == "ru":
        last2, last = n % 100, n % 10
        word = "трек" if last == 1 and last2 != 11 else \
            "трека" if 2 <= last <= 4 and not 12 <= last2 <= 14 else "треков"
        return f"{n} {word}"
    return f"{n} track" + ("" if n == 1 else "s")


TEXTS = {
    # ---------- language ----------
    "choose_lang": {
        "en": "🌐 <b>Choose your language</b>\nTilni tanlang · Выберите язык",
        "ru": "🌐 <b>Выберите язык</b>\nTilni tanlang · Choose your language",
        "uz": "🌐 <b>Tilni tanlang</b>\nВыберите язык · Choose your language",
    },
    "lang_set": {
        "en": "✅ Language: English",
        "ru": "✅ Язык: Русский",
        "uz": "✅ Til: O'zbekcha",
    },

    # ---------- buttons ----------
    "btn_lyrics": {"en": "Lyrics", "ru": "Текст", "uz": "Matn"},
    "btn_similar": {"en": "Similar", "ru": "Похожие", "uz": "O'xshash"},
    "btn_share": {"en": "↗ Share", "ru": "↗ Поделиться", "uz": "↗ Ulashish"},
    "btn_find_music": {"en": "🎵 Find the music", "ru": "🎵 Найти музыку", "uz": "🎵 Musiqani topish"},
    "btn_audio": {"en": "🎧 Audio", "ru": "🎧 Аудио", "uz": "🎧 Audio"},
    "btn_circle": {"en": "⭕ Circle", "ru": "⭕ Кружок", "uz": "⭕ Circle"},
    "btn_try_inline": {"en": "🔎 Try inline search", "ru": "🔎 Inline-поиск", "uz": "🔎 Inline qidiruv"},
    "btn_share_bot": {"en": "↗ Share the bot", "ru": "↗ Поделиться ботом", "uz": "↗ Botni ulashish"},
    "btn_language": {"en": "🌐 Language", "ru": "🌐 Язык", "uz": "🌐 Til"},
    "btn_load_audio": {"en": "▶ Load audio", "ru": "▶ Загрузить аудио", "uz": "▶ Audioni yuklash"},
    # /help inline section buttons
    "btn_help_search": {"en": "🔎 Music search", "ru": "🔎 Поиск музыки", "uz": "🔎 Musiqa qidirish"},
    "btn_help_download": {"en": "📥 Video/Story download", "ru": "📥 Скачать видео/историю", "uz": "📥 Video/Story yuklash"},
    "btn_help_commands": {"en": "📋 Commands", "ru": "📋 Команды", "uz": "📋 Buyruqlar"},
    "btn_help_support": {"en": "💬 Help & support", "ru": "💬 Помощь и поддержка", "uz": "💬 Yordam va qo'llab-quvvatlash"},
    "btn_help_back": {"en": "◀ Back", "ru": "◀ Назад", "uz": "◀ Orqaga"},

    # ---------- search / lists ----------
    "nothing_found": {
        "en": "Nothing found for <b>{q}</b>.",
        "ru": "По запросу <b>{q}</b> ничего не найдено.",
        "uz": "<b>{q}</b> bo'yicha hech narsa topilmadi.",
    },
    "search_failed": {
        "en": "Search failed. Please try again later.",
        "ru": "Поиск не удался. Попробуйте позже.",
        "uz": "Qidiruvda xatolik. Keyinroq urinib ko'ring.",
    },
    "similar_header": {
        "en": "🔁 <b>Similar to</b> {title} — {artist}",
        "ru": "🔁 <b>Похоже на</b> {title} — {artist}",
        "uz": "🔁 <b>O'xshash:</b> {title} — {artist}",
    },
    "similar_failed": {
        "en": "Could not load similar tracks.",
        "ru": "Не удалось загрузить похожие треки.",
        "uz": "O'xshash treklarni yuklab bo'lmadi.",
    },
    "similar_none": {
        "en": "No similar tracks found.",
        "ru": "Похожих треков не найдено.",
        "uz": "O'xshash treklar topilmadi.",
    },
    "results_expired": {
        "en": "These results expired. Search again.",
        "ru": "Результаты устарели. Повторите поиск.",
        "uz": "Natijalar eskirgan. Qayta qidiring.",
    },
    "no_tracks_left": {
        "en": "No downloadable tracks left.",
        "ru": "Доступных треков не осталось.",
        "uz": "Yuklab olinadigan trek qolmadi.",
    },
    "unknown_track": {"en": "Unknown track", "ru": "Неизвестный трек", "uz": "Noma'lum trek"},

    # ---------- lyrics ----------
    "lyrics_none": {
        "en": "Lyrics not found for this track.",
        "ru": "Текст песни не найден.",
        "uz": "Qo'shiq matni topilmadi.",
    },

    # ---------- tracks ----------
    "track_failed": {
        "en": "Could not download this track. Please try another one.",
        "ru": "Не удалось скачать этот трек. Попробуйте другой.",
        "uz": "Bu trekni yuklab bo'lmadi. Boshqasini tanlang.",
    },
    "protected_removed": {
        "en": "This version is unavailable. Try another result, such as a YouTube version.",
        "ru": "Эта версия недоступна. Попробуйте другой результат, например с YouTube.",
        "uz": "Bu versiya mavjud emas. Boshqa natijani, masalan, YouTube versiyasini tanlang.",
    },
    "inline_protected": {
        "en": "This version is unavailable. Search for another version.",
        "ru": "Эта версия недоступна. Найдите другую версию.",
        "uz": "Bu versiya mavjud emas. Boshqa versiyasini qidiring.",
    },
    "inline_press_start": {
        "en": "Open @{bot} and press Start once, then try again.",
        "ru": "Откройте @{bot}, нажмите «Старт» и попробуйте снова.",
        "uz": "@{bot} ni ochib, bir marta Start bosing va qayta urinib ko'ring.",
    },
    "inline_failed": {
        "en": "Couldn't load this track.",
        "ru": "Не удалось загрузить трек.",
        "uz": "Trekni yuklab bo'lmadi.",
    },
    "inline_hint": {
        "en": "Type a song or artist name…",
        "ru": "Введите название песни или исполнителя…",
        "uz": "Qo'shiq yoki ijrochi nomini yozing…",
    },
    "inline_open_bot": {"en": "Open the bot", "ru": "Открыть бота", "uz": "Botni ochish"},
    "loading": {"en": "Loading…", "ru": "Загрузка…", "uz": "Yuklanmoqda…"},
    "listening": {"en": "Listening…", "ru": "Слушаю…", "uz": "Tinglayapman…"},

    # ---------- recognition ----------
    "card_album": {"en": "Album", "ru": "Альбом", "uz": "Albom"},
    "card_released": {"en": "Released", "ru": "Год", "uz": "Yil"},
    "card_genre": {"en": "Genre", "ru": "Жанр", "uz": "Janr"},
    "identify_failed": {
        "en": "Could not process this audio. Please try another recording.",
        "ru": "Не удалось обработать аудио. Попробуйте другую запись.",
        "uz": "Audioni qayta ishlab bo'lmadi. Boshqa yozuv yuboring.",
    },
    "not_recognized": {
        "en": "Couldn't recognise the music here. Try a longer or clearer recording.",
        "ru": "Не удалось распознать музыку. Попробуйте запись подлиннее или почище.",
        "uz": "Musiqani aniqlab bo'lmadi. Uzunroq yoki tiniqroq yozuv yuboring.",
    },
    "file_too_big_20": {
        "en": "This file is too big — bots can download up to 20 MB.",
        "ru": "Файл слишком большой — боты могут скачивать файлы до 20 МБ.",
        "uz": "Fayl juda katta — botlar 20 MB gacha fayllarni yuklab ola oladi.",
    },

    # ---------- links / media ----------
    "post_music_question": {
        "en": "🎵 Want to know the music in this post?",
        "ru": "🎵 Хотите узнать, какая музыка в этом посте?",
        "uz": "🎵 Bu postdagi musiqani bilmoqchimisiz?",
    },
    "link_failed": {
        "en": "Couldn't download from this link. Please try again later.",
        "ru": "Не удалось скачать по этой ссылке. Попробуйте позже.",
        "uz": "Bu havoladan yuklab bo'lmadi. Keyinroq urinib ko'ring.",
    },
    "post_audio_failed": {
        "en": "Couldn't get the audio from this video.",
        "ru": "Не удалось извлечь аудио из этого видео.",
        "uz": "Bu videodan audioni olib bo'lmadi.",
    },
    "circle_failed": {
        "en": "Couldn't make a round video from this.",
        "ru": "Не удалось сделать кружок из этого видео.",
        "uz": "Bu videodan dumaloq video qilib bo'lmadi.",
    },
    "circle_wait": {
        "en": "📹 Send a video now and I'll send it back as a round video note. (5 minutes — /cancel to stop)",
        "ru": "📹 Пришлите видео сейчас — верну его кружком. (5 минут — /cancel чтобы отменить)",
        "uz": "📹 Endi video yuboring — dumaloq video qilib qaytaraman. (5 daqiqa — bekor qilish uchun /cancel)",
    },
    "cancelled": {"en": "Cancelled.", "ru": "Отменено.", "uz": "Bekor qilindi."},
    "effect_hint": {
        "en": "Reply to an audio or video message with /slow, /nightcore or /bass.",
        "ru": "Ответьте на аудио или видео сообщением /slow, /nightcore или /bass.",
        "uz": "Audio yoki videoga /slow, /nightcore yoki /bass deb javob bering.",
    },
    "effect_failed": {
        "en": "Couldn't apply that effect.",
        "ru": "Не удалось применить эффект.",
        "uz": "Effekt qo'llanilmadi.",
    },
    "btn_fx_slow": {"en": "🐌 Slow", "ru": "🐌 Slow", "uz": "🐌 Slow"},
    "btn_fx_nightcore": {"en": "⚡ Nightcore", "ru": "⚡ Nightcore", "uz": "⚡ Nightcore"},
    "btn_fx_bass": {"en": "🔊 Bass", "ru": "🔊 Бас", "uz": "🔊 Bass"},
    "fx_gone": {
        "en": "That audio is no longer available — please send it again.",
        "ru": "Этот файл больше недоступен — пришлите его ещё раз.",
        "uz": "Bu fayl endi mavjud emas — qayta yuboring.",
    },
    "fx_slow": {"en": "🐌 Slowed + reverb", "ru": "🐌 Slowed + reverb", "uz": "🐌 Slowed + reverb"},
    "fx_nightcore": {"en": "⚡ Nightcore", "ru": "⚡ Nightcore", "uz": "⚡ Nightcore"},
    "fx_bass": {"en": "🔊 Bass boosted", "ru": "🔊 Усиленный бас", "uz": "🔊 Bass kuchaytirildi"},
    "sticker_hint": {
        "en": "Reply to a photo or video with /sticker.",
        "ru": "Ответьте на фото или видео командой /sticker.",
        "uz": "Rasm yoki videoga /sticker deb javob bering.",
    },
    "sticker_failed": {
        "en": "Couldn't make a sticker from this.",
        "ru": "Не удалось сделать стикер из этого.",
        "uz": "Bundan stiker qilib bo'lmadi.",
    },
    "gif_hint": {
        "en": "Reply to a video with /gif.",
        "ru": "Ответьте на видео командой /gif.",
        "uz": "Videoga /gif deb javob bering.",
    },
    "gif_failed": {
        "en": "Couldn't make a GIF from this.",
        "ru": "Не удалось сделать GIF из этого.",
        "uz": "Bundan GIF qilib bo'lmadi.",
    },
    "qr_usage": {
        "en": "Usage: /qr <text or link>",
        "ru": "Использование: /qr <текст или ссылка>",
        "uz": "Ishlatish: /qr <matn yoki havola>",
    },
    "qr_failed": {
        "en": "Couldn't make a QR code.",
        "ru": "Не удалось сделать QR-код.",
        "uz": "QR kod qilib bo'lmadi.",
    },
    "info_hint": {
        "en": "Reply to a photo, video or audio message with /info.",
        "ru": "Ответьте на фото, видео или аудио командой /info.",
        "uz": "Rasm, video yoki audioga /info deb javob bering.",
    },
    "info_failed": {
        "en": "Couldn't inspect that media.",
        "ru": "Не удалось проверить этот файл.",
        "uz": "Bu faylni tekshirib bo'lmadi.",
    },
    "info_media": {"en": "📄 Media info", "ru": "📄 Информация о файле", "uz": "📄 Fayl ma'lumoti"},
    "info_kind": {"en": "Type", "ru": "Тип", "uz": "Turi"},
    "info_size": {"en": "Size", "ru": "Размер", "uz": "Hajmi"},
    "info_dimensions": {"en": "Dimensions", "ru": "Разрешение", "uz": "O'lchamlari"},
    "info_duration": {"en": "Duration", "ru": "Длительность", "uz": "Davomiyligi"},
    "info_frames": {"en": "Frames", "ru": "Кадры", "uz": "Kadrlar"},
    "info_bitrate": {"en": "Bitrate", "ru": "Битрейт", "uz": "Bitreyt"},
    "info_animated": {"en": "Animated", "ru": "Анимированный", "uz": "Animatsiyali"},
    "coin_heads": {"en": "🪙 Heads!", "ru": "🪙 Орёл!", "uz": "🪙 Gerb!"},
    "coin_tails": {"en": "🪙 Tails!", "ru": "🪙 Решка!", "uz": "🪙 Raqam!"},
    "roll_result": {"en": "🎲 You rolled <b>{n}</b>", "ru": "🎲 Вам выпало <b>{n}</b>", "uz": "🎲 Sizga <b>{n}</b> tushdi"},
    "err_too_big": {
        "en": "This file is larger than 50 MB — Telegram doesn't let bots send it.",
        "ru": "Файл больше 50 МБ — Telegram не позволяет ботам отправлять такие файлы.",
        "uz": "Fayl 50 MB dan katta — Telegram botlarga bunday fayl yuborishga ruxsat bermaydi.",
    },
    "err_private": {"en": "This post is private.", "ru": "Это закрытый пост.", "uz": "Bu post yopiq."},
    "err_age": {
        "en": "This post is age-restricted.",
        "ru": "У этого поста возрастное ограничение.",
        "uz": "Bu postda yosh cheklovi bor.",
    },
    "err_too_long": {"en": "This video is too long.", "ru": "Видео слишком длинное.", "uz": "Video juda uzun."},
    "err_unavailable": {
        "en": "This content is unavailable or was deleted.",
        "ru": "Контент недоступен или удалён.",
        "uz": "Kontent mavjud emas yoki o'chirilgan.",
    },
    "err_drm": {
        "en": "This version is DRM-protected. Search for another available version.",
        "ru": "Эта версия защищена DRM. Поищите другую доступную версию.",
        "uz": "Bu versiya DRM bilan himoyalangan. Boshqa mavjud versiyasini qidiring.",
    },
    "err_region": {
        "en": "This version is unavailable in the server's region. Try another version.",
        "ru": "Эта версия недоступна в регионе сервера. Попробуйте другую версию.",
        "uz": "Bu versiya server hududida mavjud emas. Boshqa versiyasini tanlang.",
    },
    "err_empty": {
        "en": "There is nothing to download in this post.",
        "ru": "В этом посте нечего скачивать.",
        "uz": "Bu postda yuklab olinadigan narsa yo'q.",
    },
    "err_unsupported": {
        "en": "This site isn't supported.",
        "ru": "Этот сайт не поддерживается.",
        "uz": "Bu sayt qo'llab-quvvatlanmaydi.",
    },
    "err_invalid_link": {
        "en": "This link doesn't look right.",
        "ru": "Ссылка выглядит неправильно.",
        "uz": "Havola noto'g'ri ko'rinadi.",
    },
    "err_rate": {
        "en": "Too many requests right now — try again in a minute.",
        "ru": "Слишком много запросов — попробуйте через минуту.",
        "uz": "So'rovlar juda ko'p — bir daqiqadan keyin urinib ko'ring.",
    },
    "err_download": {
        "en": "Couldn't download from this link. Make sure the post is public.",
        "ru": "Не удалось скачать по ссылке. Убедитесь, что пост открыт.",
        "uz": "Havoladan yuklab bo'lmadi. Post ochiq ekanini tekshiring.",
    },
    "err_nothing": {
        "en": "Couldn't download anything from this post.",
        "ru": "Не удалось ничего скачать из этого поста.",
        "uz": "Bu postdan hech narsa yuklab bo'lmadi.",
    },
    "err_login": {
        "en": "This post needs a login to view, so I can't download it.",
        "ru": "Для просмотра поста нужен вход в аккаунт, поэтому скачать его нельзя.",
        "uz": "Bu postni ko'rish uchun akkauntga kirish kerak, shuning uchun uni yuklab bo'lmaydi.",
    },
    "err_audio": {
        "en": "Couldn't get the audio from this link.",
        "ru": "Не удалось получить аудио по этой ссылке.",
        "uz": "Bu havoladan audioni olib bo'lmadi.",
    },
    "err_old_post": {
        "en": "This post is too old — send the link again.",
        "ru": "Пост устарел — отправьте ссылку ещё раз.",
        "uz": "Post eskirgan — havolani qayta yuboring.",
    },
    "err_timeout": {
        "en": "The site took too long to respond — try the link again in a moment.",
        "ru": "Сайт слишком долго не отвечал — попробуйте ссылку ещё раз через минуту.",
        "uz": "Sayt javob berishda juda sekin bo'ldi — havolani bir daqiqadan so'ng qayta urinib ko'ring.",
    },
    "err_story_login": {
        "en": "Instagram Stories need a logged-in session. Add your cookies "
              "(YTDLP_COOKIE_FILE secret) or send a public post/reel link instead.",
        "ru": "Instagram Stories требуют входа в аккаунт. Добавьте cookies "
              "(секрет YTDLP_COOKIE_FILE) или отправьте ссылку на публичный пост/reel.",
        "uz": "Instagram Story'lar akkauntga kirishni talab qiladi. Cookie'larni qo'shing "
              "(YTDLP_COOKIE_FILE secret) yoki ommaviy post/reel havolasini yuboring.",
    },

    # ---------- commands ----------
    "search_usage": {
        "en": "Send it like this: <code>/search Adele Hello</code>",
        "ru": "Отправьте так: <code>/search Adele Hello</code>",
        "uz": "Shunday yuboring: <code>/search Adele Hello</code>",
    },
    "lyrics_usage": {
        "en": "Send it like this: <code>/lyrics Adele Hello</code>\nor reply <code>/lyrics</code> to a track.",
        "ru": "Отправьте так: <code>/lyrics Adele Hello</code>\nили ответьте <code>/lyrics</code> на трек.",
        "uz": "Shunday yuboring: <code>/lyrics Adele Hello</code>\nyoki trekka <code>/lyrics</code> deb javob yozing.",
    },
    "maintenance_hold": {
        "en": "🛠️ <b>Maintenance in progress</b> — the bot is briefly offline. Please try again soon.",
        "ru": "🛠️ <b>Техническое обслуживание</b> — бот временно недоступен. Попробуйте позже.",
        "uz": "🛠️ <b>Texnik xizmat davom etmoqda</b> — bot vaqtincha mavjud emas. Keyinroq urinib ko'ring.",
    },
    "miniapp_hint": {
        "en": "🎧 <b>Mini App</b> — browse, search and play your music inside Telegram.",
        "ru": "🎧 <b>Mini App</b> — поиск и воспроизведение музыки прямо в Telegram.",
        "uz": "🎧 <b>Mini App</b> — musiqani Telegram ichida qidiring va tinglang.",
    },
    "miniapp_admin_hint": {
        "en": "📊 <b>Admin panel</b> — bot status, logs and controls.",
        "ru": "📊 <b>Панель администратора</b> — статус, логи и управление ботом.",
        "uz": "📊 <b>Admin paneli</b> — bot holati, loglar va boshqaruv.",
    },
    "btn_open_miniapp": {
        "en": "🎧 Open Mini App",
        "ru": "🎧 Открыть Mini App",
        "uz": "🎧 Mini App'ni ochish",
    },
    "btn_admin_panel": {
        "en": "📊 Open Admin Panel",
        "ru": "📊 Открыть панель администратора",
        "uz": "📊 Admin panelini ochish",
    },
    "draft_finding": {
        "en": "🔎 Finding the music…",
        "ru": "🔎 Ищу музыку…",
        "uz": "🔎 Musiqani qidiryapman…",
    },
    "draft_searching": {
        "en": "🎧 Searching for tracks…",
        "ru": "🎧 Ищу треки…",
        "uz": "🎧 Treklarni qidiryapman…",
    },
    "items_sent": {
        "en": "⬇️ Sent {n} items",
        "ru": "⬇️ Отправлено: {n}",
        "uz": "⬇️ Yuborildi: {n} ta",
    },
    "unknown_command": {
        "en": "Unknown command — see /help",
        "ru": "Неизвестная команда — см. /help",
        "uz": "Noma'lum buyruq — /help ni ko'ring",
    },
    "cache_entries": {
        "en": "Cache entries: <b>{n}</b>",
        "ru": "Записей в кэше: <b>{n}</b>",
        "uz": "Keshdagi yozuvlar: <b>{n}</b>",
    },
    # --- admin panel (/admin) ---
    "adm_title": {
        "en": "🛠 <b>Admin panel</b>\n\nStatus, connected bots and webhook — everything runs in this one process.",
        "ru": "🛠 <b>Панель администратора</b>\n\nСтатус, подключённые боты и вебхук — всё в одном процессе.",
        "uz": "🛠 <b>Admin panel</b>\n\nHolat, ulangan botlar va webhook — hammasi bitta jarayonda ishlaydi.",
    },
    "adm_status": {"en": "📊 Status", "ru": "📊 Статус", "uz": "📊 Holat"},
    "adm_bots": {"en": "🤖 Bots", "ru": "🤖 Боты", "uz": "🤖 Botlar"},
    "adm_add": {"en": "➕ Add bot", "ru": "➕ Добавить бота", "uz": "➕ Bot qo'shish"},
    "adm_webhook": {"en": "🔗 Webhook", "ru": "🔗 Вебхук", "uz": "🔗 Webhook"},
    "adm_back": {"en": "⬅️ Back", "ru": "⬅️ Назад", "uz": "⬅️ Orqaga"},
    "adm_status_header": {
        "en": "📊 <b>Server status</b>",
        "ru": "📊 <b>Статус сервера</b>",
        "uz": "📊 <b>Server holati</b>",
    },
    "adm_main_bot": {
        "en": "Main bot (polling): @{username}",
        "ru": "Главный бот (polling): @{username}",
        "uz": "Asosiy bot (polling): @{username}",
    },
    "adm_extra_bots": {
        "en": "Extra bots (webhook): {n}",
        "ru": "Дополнительные боты (webhook): {n}",
        "uz": "Qo'shimcha botlar (webhook): {n} ta",
    },
    "adm_cobalt": {
        "en": "Cobalt: {state}",
        "ru": "Cobalt: {state}",
        "uz": "Cobalt: {state}",
    },
    "adm_on": {"en": "on", "ru": "включён", "uz": "yoqilgan"},
    "adm_off": {"en": "off", "ru": "выключен", "uz": "o'chirilgan"},
    "adm_cache": {
        "en": "Cache entries: {n}",
        "ru": "Записей в кэше: {n}",
        "uz": "Keshdagi yozuvlar: {n} ta",
    },
    "adm_bots_header": {
        "en": "🤖 <b>Connected bots</b>",
        "ru": "🤖 <b>Подключённые боты</b>",
        "uz": "🤖 <b>Ulangan botlar</b>",
    },
    "adm_bot_line": {
        "en": "• @{username} (id {bot_id}, webhook)",
        "ru": "• @{username} (id {bot_id}, webhook)",
        "uz": "• @{username} (id {bot_id}, webhook)",
    },
    "adm_no_bots": {
        "en": "No extra bots yet — use «Add bot» and paste a bot token.",
        "ru": "Дополнительных ботов пока нет — нажмите «Добавить бота» и отправьте токен.",
        "uz": "Hozircha qo'shimcha bot yo'q — «Bot qo'shish» ni bosib token yuboring.",
    },
    "adm_remove": {
        "en": "❌ Remove @{username}",
        "ru": "❌ Удалить @{username}",
        "uz": "❌ O'chirish @{username}",
    },
    "adm_webhook_on": {
        "en": "🔗 Webhook receiver is mounted. Public base: <code>{url}</code>\n\nEach extra bot gets <code>{url}/tgw/&lt;bot_id&gt;</code> with its own secret — one server can serve many bots at once.",
        "ru": "🔗 Приёмник вебхука смонтирован. Публичная база: <code>{url}</code>\n\nКаждый дополнительный бот получает <code>{url}/tgw/&lt;bot_id&gt;</code> со своим секретом — один сервер обслуживает много ботов одновременно.",
        "uz": "🔗 Webhook qabul qilgichi ulangan. Ochiq baza: <code>{url}</code>\n\nHar bir qo'shimcha bot <code>{url}/tgw/&lt;bot_id&gt;</code> manzilini o'z secreti bilan oladi — bitta server bir vaqtda ko'plab botlarga xizmat qiladi.",
    },
    "adm_webhook_off": {
        "en": "🔗 Webhook public URL is <b>not set</b>.\n\nOn Hugging Face Spaces it is derived from SPACE_ID automatically; if that fails, set the <code>WEBHOOK_PUBLIC_URL</code> secret (e.g. https://your-space.hf.space).",
        "ru": "🔗 Публичный URL вебхука <b>не задан</b>.\n\nНа Hugging Face Spaces он выводится из SPACE_ID автоматически; если не выходит — задайте секрет <code>WEBHOOK_PUBLIC_URL</code> (например, https://your-space.hf.space).",
        "uz": "🔗 Webhook ochiq URL'i <b>o'rnatilmagan</b>.\n\nHugging Face Spaces'da u SPACE_ID dan avtomatik olinadi; bo'lmasa <code>WEBHOOK_PUBLIC_URL</code> secret'ini o'rnating (masalan https://your-space.hf.space).",
    },
    "adm_send_token": {
        "en": "🤖 Send the new bot's <b>token</b> now (it will be deleted from the chat; valid for 3 minutes). The bot gets all main-bot features via webhook.",
        "ru": "🤖 Отправьте <b>токен</b> нового бота сейчас (он будет удалён из чата; действует 3 минуты). Бот получит все функции главного через вебхук.",
        "uz": "🤖 Yangi botning <b>token</b>ini hozir yuboring (chatdan o'chiriladi; 3 daqiqa amal qiladi). Bot asosiy botdagi barcha imkoniyatlarni webhook orqali oladi.",
    },
    "adm_added": {
        "en": "✅ Connected @{username} (id {bot_id}) via webhook — it now mirrors the main bot.",
        "ru": "✅ Подключён @{username} (id {bot_id}) через вебхук — теперь он зеркалит главного бота.",
        "uz": "✅ @{username} (id {bot_id}) webhook orqali ulandi — endi u asosiy botning to'liq nusxasi.",
    },
    "adm_wh_bot_header": {
        "en": "🤖 @{username} (id {bot_id})",
        "ru": "🤖 @{username} (id {bot_id})",
        "uz": "🤖 @{username} (id {bot_id})",
    },
    "adm_wh_down": {
        "en": "⚠️ Registered, but the bot process is not running here (restart pending?).",
        "ru": "⚠️ Зарегистрирован, но процесс бота здесь не запущен (ожидается перезапуск?).",
        "uz": "⚠️ Ro'yxatda bor, lekin bot jarayoni bu yerda ishlamayapti (qayta ishga tushish kutilmoqda?).",
    },
    "adm_wh_url": {
        "en": "Webhook: <code>{url}</code>",
        "ru": "Вебхук: <code>{url}</code>",
        "uz": "Webhook: <code>{url}</code>",
    },
    "adm_wh_mismatch": {
        "en": "⚠️ Expected: <code>{url}</code>",
        "ru": "⚠️ Ожидается: <code>{url}</code>",
        "uz": "⚠️ Kutilgan manzil: <code>{url}</code>",
    },
    "adm_wh_pending": {
        "en": "Pending updates: {n}",
        "ru": "Ожидающие обновления: {n}",
        "uz": "Kutilayotgan yangilanishlar: {n}",
    },
    "adm_wh_error": {
        "en": "Last delivery error: {error} ({date})",
        "ru": "Последняя ошибка доставки: {error} ({date})",
        "uz": "Oxirgi yetkazish xatosi: {error} ({date})",
    },
    "adm_wh_delivery_ok": {
        "en": "Delivery: no errors ✅",
        "ru": "Доставка: без ошибок ✅",
        "uz": "Yetkazish: xatosiz ✅",
    },
    "adm_wh_check_failed": {
        "en": "getWebhookInfo failed ({error})",
        "ru": "getWebhookInfo не удался ({error})",
        "uz": "getWebhookInfo ishlamadi ({error})",
    },
    "adm_wh_reconnect": {
        "en": "🔁 Reconnect @{username}",
        "ru": "🔁 Переподключить @{username}",
        "uz": "🔁 Qayta ulash @{username}",
    },
    "adm_wh_refresh": {
        "en": "🔄 Refresh",
        "ru": "🔄 Обновить",
        "uz": "🔄 Yangilash",
    },
    "adm_wh_reconnected": {
        "en": "✅ Webhook re-set for @{username} — Telegram will retry pending updates.",
        "ru": "✅ Вебхук заново установлен для @{username} — Telegram повторит ожидающие обновления.",
        "uz": "✅ @{username} uchun webhook qayta o'rnatildi — Telegram kutilayotgan yangilanishlarni qayta yuboradi.",
    },
    "adm_removed": {
        "en": "🗑 Disconnected @{username} (webhook removed, token forgotten).",
        "ru": "🗑 Отключён @{username} (вебхук снят, токен забыт).",
        "uz": "🗑 @{username} uzildi (webhook olib tashlandi, token unutildi).",
    },
    "adm_not_found": {
        "en": "That bot is not connected.",
        "ru": "Этот бот не подключён.",
        "uz": "Bu bot ulanmagan.",
    },
    "adm_err_same": {
        "en": "This is the main bot's token — it already runs here via polling.",
        "ru": "Это токен главного бота — он уже работает здесь через polling.",
        "uz": "Bu asosiy bot tokeni — u allaqachon polling orqali shu yerda ishlaydi.",
    },
    "adm_err_bad_token": {
        "en": "❌ That doesn't look like a working bot token (getMe failed). Check the token and try again.",
        "ru": "❌ Похоже, это нерабочий токен бота (getMe не прошёл). Проверьте токен и попробуйте снова.",
        "uz": "❌ Bu ishlamaydigan bot tokeniga o'xshaydi (getMe o'tmadi). Tokenni tekshirib qayta urinib ko'ring.",
    },
    "adm_err_no_webhook_url": {
        "en": "❌ Webhook public URL is not set (see the Webhook section) — cannot register the bot.",
        "ru": "❌ Публичный URL вебхука не задан (см. раздел «Вебхук») — нельзя зарегистрировать бота.",
        "uz": "❌ Webhook ochiq URL'i o'rnatilmagan (Webhook bo'limiga qarang) — botni ro'yxatdan o'tkazib bo'lmaydi.",
    },
    "adm_err_exists": {
        "en": "This bot is already connected.",
        "ru": "Этот бот уже подключён.",
        "uz": "Bu bot allaqachon ulangan.",
    },
    "cmd_search": {"en": "Find music", "ru": "Найти музыку", "uz": "Musiqa qidirish"},
    "cmd_lyrics": {"en": "Get song lyrics", "ru": "Текст песни", "uz": "Qo'shiq matni"},
    "cmd_lang": {"en": "Change language", "ru": "Сменить язык", "uz": "Tilni o'zgartirish"},
    "cmd_help": {"en": "What I can do", "ru": "Что я умею", "uz": "Nimalar qila olaman"},
    "cmd_circle": {"en": "Round video note from a video", "ru": "Кружок из видео", "uz": "Videodan dumaloq video"},
    "cmd_sticker": {"en": "Sticker from a photo/video (reply)", "ru": "Стикер из фото/видео (ответом)", "uz": "Rasm/videodan stiker (javob)"},
    "cmd_gif": {"en": "GIF from a video (reply)", "ru": "GIF из видео (ответом)", "uz": "Videodan GIF (javob)"},
    "cmd_qr": {"en": "QR code from text", "ru": "QR-код из текста", "uz": "Matndan QR kod"},
    "cmd_info": {"en": "Media properties (reply)", "ru": "Свойства файла (ответом)", "uz": "Fayl xususiyatlari (javob)"},
    "cmd_slow": {"en": "Slowed + reverb (reply to audio)", "ru": "Slowed + reverb (ответом на аудио)", "uz": "Slowed + reverb (audioga javob)"},
    "cmd_nightcore": {"en": "Nightcore (reply to audio)", "ru": "Nightcore (ответом на аудио)", "uz": "Nightcore (audioga javob)"},
    "cmd_bass": {"en": "Bass boost (reply to audio)", "ru": "Усиление баса (ответом на аудио)", "uz": "Bass kuchaytirish (audioga javob)"},
    "cmd_roll": {"en": "Roll a dice", "ru": "Бросить кубик", "uz": "Toshlama"},
    "cmd_coin": {"en": "Flip a coin", "ru": "Подбросить монетку", "uz": "Tanga o'ynash"},
    "cmd_cancel": {"en": "Cancel waiting mode", "ru": "Отменить ожидание", "uz": "Kutishni bekor qilish"},
    "bot_description": {
        "en": "Find any song by name, recognise music from a voice message or video, read lyrics, "
              "download videos and photos from TikTok, Instagram, YouTube and more.",
        "ru": "Найду любую песню по названию, распознаю музыку из голосового или видео, покажу текст, "
              "скачаю видео и фото из TikTok, Instagram, YouTube и других сайтов.",
        "uz": "Istalgan qo'shiqni nomi bo'yicha topaman, ovozli xabar yoki videodagi musiqani aniqlayman, "
              "matnini ko'rsataman, TikTok, Instagram, YouTube va boshqa saytlardan video va rasmlarni yuklayman.",
    },
    "bot_short_description": {
        "en": "Search, recognise and share music. Lyrics and video downloads included.",
        "ru": "Поиск, распознавание музыки, тексты песен и скачивание видео.",
        "uz": "Musiqa qidirish, aniqlash, qo'shiq matni va video yuklash.",
    },

    # ---------- welcome / help ----------
    "welcome": {
        "en": "<b>Hi! I'm your music assistant.</b>\n\n"
              "Send me a <b>song or artist name</b> and I'll find it.\n"
              "Send a <b>voice message</b> or video and I'll tell you what's playing.\n"
              "Send a <b>link</b> from TikTok, Instagram, YouTube and more — I'll download it.\n\n"
              "Open /help to see everything I can do.",
        "ru": "<b>Привет! Я твой музыкальный помощник.</b>\n\n"
              "Отправь <b>название песни или исполнителя</b> — я найду.\n"
              "Отправь <b>голосовое</b> или видео — скажу, что играет.\n"
              "Отправь <b>ссылку</b> из TikTok, Instagram, YouTube и других — скачаю.\n\n"
              "Все возможности — в /help.",
        "uz": "<b>Salom! Men sizning musiqa yordamchingizman.</b>\n\n"
              "<b>Qo'shiq yoki ijrochi nomini</b> yuboring — topib beraman.\n"
              "<b>Ovozli xabar</b> yoki video yuboring — qaysi qo'shiq ekanini aytaman.\n"
              "TikTok, Instagram, YouTube va boshqa saytlardan <b>havola</b> yuboring — yuklab beraman.\n\n"
              "Barcha imkoniyatlar — /help da.",
    },
    "help": {
        "en": "<b>📖 Help</b>\n\n"
              "<b>🔎 Search</b>\n"
              "Send a song or artist name — or use /search <i>query</i>. "
              "Tap a number to get the track with cover art.\n\n"
              "<b>🎙 Recognise a song</b>\n"
              "Send a voice message, audio file, video or video note. "
              "I'll show the song, album and year, then the full track.\n\n"
              "<b>📥 Download from a link</b>\n"
              "Send a link from TikTok, Instagram, YouTube, X, Facebook, Pinterest, Reddit, VK… "
              "I'll send the video, photo or the whole carousel. "
              "Under a video: <b>Find the music</b> — what song is playing, <b>Audio</b> — the sound as MP3.\n\n"
              "<b>💬 Inline mode</b>\n"
              "In any chat type <code>{me} song name</code> and pick a track — "
              "it's sent right there, no need to leave the conversation.\n\n"
              "<b>🎵 Under every track</b>\n"
              "<b>Lyrics</b> — full song text\n"
              "<b>Similar</b> — tracks with the same vibe\n"
              "<b>Share</b> — send it to a friend\n\n"
              "<b>Commands</b>\n"
              "/search <i>query</i> — find music\n"
              "/lyrics <i>song</i> — get lyrics\n"
              "/lang — change language\n"
              "/help — this page\n"
              "<blockquote expandable><b>Tips</b>\n"
              "• Artist + title gives the most accurate results: <i>Adele Hello</i>\n"
              "• Tap a duration to copy it\n"
              "• For recognition, 5–15 seconds of clear sound is enough\n"
              "• Tracks and links you've already received come back instantly\n"
              "• Bots can send files up to 50 MB, so long videos come in lower quality\n"
              "• Protected tracks that can't be sent are hidden automatically</blockquote>",
        "ru": "<b>📖 Помощь</b>\n\n"
              "<b>🔎 Поиск</b>\n"
              "Отправь название песни или исполнителя — или /search <i>запрос</i>. "
              "Нажми на номер, чтобы получить трек с обложкой.\n\n"
              "<b>🎙 Распознать песню</b>\n"
              "Отправь голосовое, аудиофайл, видео или кружок. "
              "Покажу песню, альбом и год, а затем сам трек.\n\n"
              "<b>📥 Скачать по ссылке</b>\n"
              "Отправь ссылку из TikTok, Instagram, YouTube, X, Facebook, Pinterest, Reddit, VK… "
              "Пришлю видео, фото или всю карусель. "
              "Под видео: <b>Найти музыку</b> — что за песня играет, <b>Аудио</b> — звук в MP3.\n\n"
              "<b>💬 Inline-режим</b>\n"
              "В любом чате напиши <code>{me} название песни</code> и выбери трек — "
              "он отправится прямо туда, не выходя из переписки.\n\n"
              "<b>🎵 Под каждым треком</b>\n"
              "<b>Текст</b> — полный текст песни\n"
              "<b>Похожие</b> — треки в том же настроении\n"
              "<b>Поделиться</b> — отправить другу\n\n"
              "<b>Команды</b>\n"
              "/search <i>запрос</i> — найти музыку\n"
              "/lyrics <i>песня</i> — текст песни\n"
              "/lang — сменить язык\n"
              "/help — эта страница\n"
              "<blockquote expandable><b>Советы</b>\n"
              "• Исполнитель + название дают самый точный результат: <i>Adele Hello</i>\n"
              "• Нажми на длительность, чтобы скопировать её\n"
              "• Для распознавания хватит 5–15 секунд чистого звука\n"
              "• Уже полученные треки и ссылки приходят мгновенно\n"
              "• Боты могут отправлять файлы до 50 МБ, поэтому длинные видео приходят в меньшем качестве\n"
              "• Защищённые треки, которые нельзя отправить, скрываются автоматически</blockquote>",
        "uz": "<b>📖 Yordam</b>\n\n"
              "<b>🔎 Qidiruv</b>\n"
              "Qo'shiq yoki ijrochi nomini yuboring — yoki /search <i>so'rov</i>. "
              "Trekni muqovasi bilan olish uchun raqamni bosing.\n\n"
              "<b>🎙 Qo'shiqni aniqlash</b>\n"
              "Ovozli xabar, audio fayl, video yoki dumaloq video yuboring. "
              "Qo'shiq, albom va yilini ko'rsataman, keyin trekning o'zini yuboraman.\n\n"
              "<b>📥 Havoladan yuklash</b>\n"
              "TikTok, Instagram, YouTube, X, Facebook, Pinterest, Reddit, VK… havolasini yuboring. "
              "Video, rasm yoki butun karuselni yuboraman. "
              "Video ostida: <b>Musiqani topish</b> — qaysi qo'shiq yangrayapti, <b>Audio</b> — ovozi MP3 da.\n\n"
              "<b>💬 Inline rejim</b>\n"
              "Istalgan chatda <code>{me} qo'shiq nomi</code> deb yozing va trekni tanlang — "
              "u suhbatdan chiqmasdan o'sha yerga yuboriladi.\n\n"
              "<b>🎵 Har bir trek ostida</b>\n"
              "<b>Matn</b> — qo'shiqning to'liq matni\n"
              "<b>O'xshash</b> — shu kayfiyatdagi treklar\n"
              "<b>Ulashish</b> — do'stingizga yuborish\n\n"
              "<b>Buyruqlar</b>\n"
              "/search <i>so'rov</i> — musiqa qidirish\n"
              "/lyrics <i>qo'shiq</i> — qo'shiq matni\n"
              "/lang — tilni o'zgartirish\n"
              "/help — shu sahifa\n"
              "<blockquote expandable><b>Maslahatlar</b>\n"
              "• Ijrochi + nom eng aniq natija beradi: <i>Adele Hello</i>\n"
              "• Davomiylikni nusxalash uchun ustiga bosing\n"
              "• Aniqlash uchun 5–15 soniya tiniq ovoz yetarli\n"
              "• Avval olingan treklar va havolalar darhol keladi\n"
              "• Botlar 50 MB gacha fayl yubora oladi, shuning uchun uzun videolar pastroq sifatda keladi\n"
              "• Yuborib bo'lmaydigan himoyalangan treklar avtomatik yashiriladi</blockquote>",
    },

    # ---------- /help inline sections (callback buttons) ----------
    "help_menu": {
        "en": "<b>📖 Help</b>\n\n"
              "Pick a section below:\n"
              "🔎 <b>Music search</b> — find songs, lyrics, recognition\n"
              "📥 <b>Video/Story download</b> — TikTok, Instagram, X, Facebook, Pinterest…\n"
              "📋 <b>Commands</b> — all bot commands and inline mode\n"
              "💬 <b>Help &amp; support</b> — tips and troubleshooting\n\n"
              "Or just send me a <b>song name</b> to search.",
        "ru": "<b>📖 Помощь</b>\n\n"
              "Выбери раздел ниже:\n"
              "🔎 <b>Поиск музыки</b> — песни, тексты, распознавание\n"
              "📥 <b>Видео/истории</b> — TikTok, Instagram, X, Facebook, Pinterest…\n"
              "📋 <b>Команды</b> — все команды и inline-режим\n"
              "💬 <b>Помощь</b> — советы и решение проблем\n\n"
              "Или просто пришли мне <b>название песни</b>.",
        "uz": "<b>📖 Yordam</b>\n\n"
              "Quyidagi bo'limni tanlang:\n"
              "🔎 <b>Musiqa qidirish</b> — qo'shiqlar, matnlar, aniqlash\n"
              "📥 <b>Video/Story yuklash</b> — TikTok, Instagram, X, Facebook, Pinterest…\n"
              "📋 <b>Buyruqlar</b> — barcha buyruqlar va inline rejim\n"
              "💬 <b>Yordam</b> — maslahatlar va muammolar yechimi\n\n"
              "Yoki menga <b>qo'shiq nomini</b> yuboring.",
    },
    "help_body_search": {
        "en": "<b>🔎 Music search</b>\n\n"
              "• Send a <b>song or artist name</b> — or use /search <i>query</i>\n"
              "• Tap a number to get the track with cover art\n"
              "• Under every track: <b>Lyrics</b>, <b>Similar</b>, <b>Share</b>\n"
              "• Send a <b>voice message</b>, audio file or video — I'll recognise the song\n\n"
              "<b>Tips</b>\n"
              "• Artist + title gives the most accurate results: <i>Adele Hello</i>\n"
              "• Exact matches are always shown first; remixes/slowed versions only when asked\n"
              "• Tap a duration to copy it\n"
              "• For recognition, 5–15 seconds of clear sound is enough",
        "ru": "<b>🔎 Поиск музыки</b>\n\n"
              "• Отправь <b>название песни или исполнителя</b> — или /search <i>запрос</i>\n"
              "• Нажми на номер, чтобы получить трек с обложкой\n"
              "• Под каждым треком: <b>Текст</b>, <b>Похожие</b>, <b>Поделиться</b>\n"
              "• Отправь <b>голосовое</b>, аудиофайл или видео — я распознаю песню\n\n"
              "<b>Советы</b>\n"
              "• Исполнитель + название дают самый точный результат: <i>Adele Hello</i>\n"
              "• Точные совпадения всегда первыми; ремиксы/slowed — только по запросу\n"
              "• Нажми на длительность, чтобы скопировать её\n"
              "• Для распознавания хватит 5–15 секунд чистого звука",
        "uz": "<b>🔎 Musiqa qidirish</b>\n\n"
              "• <b>Qo'shiq yoki ijrochi nomini</b> yuboring — yoki /search <i>so'rov</i>\n"
              "• Trekni muqovasi bilan olish uchun raqamni bosing\n"
              "• Har bir trek ostida: <b>Matn</b>, <b>O'xshash</b>, <b>Ulashish</b>\n"
              "• <b>Ovozli xabar</b>, audio fayl yoki video yuboring — qo'shiqni aniqlayman\n\n"
              "<b>Maslahatlar</b>\n"
              "• Ijrochi + nom eng aniq natija beradi: <i>Adele Hello</i>\n"
              "• Aniq mos keladigan treklar doimo birinchi bo'ladi; remix/slowed faqat so'ralsa\n"
              "• Davomiylikni nusxalash uchun ustiga bosing\n"
              "• Aniqlash uchun 5–15 soniya tiniq ovoz yetarli",
    },
    "help_body_download": {
        "en": "<b>📥 Video/Story download</b>\n\n"
              "Send a link from <b>TikTok, Instagram</b> (posts, Reels, <b>Stories</b>), "
              "<b>YouTube, X/Twitter, Facebook</b> (videos &amp; Reels), <b>Pinterest</b>, "
              "Reddit, VK… — I send the video, photos or the whole carousel.\n\n"
              "Under a video: <b>🎵 Find the music</b> — the song playing in it, "
              "<b>🎧 Audio</b> — the sound as MP3.\n\n"
              "<b>Notes</b>\n"
              "• X posts download the best bitrate within 720p; Pinterest picks the pin's MP4/m3u8\n"
              "• Instagram Stories and some posts need login cookies (YTDLP_COOKIE_FILE)\n"
              "• Files are capped at 50 MB, so very long videos come in lower quality\n"
              "• Already-sent links come back instantly from the cache",
        "ru": "<b>📥 Скачать видео/историю</b>\n\n"
              "Отправь ссылку из <b>TikTok, Instagram</b> (посты, Reels, <b>Stories</b>), "
              "<b>YouTube, X/Twitter, Facebook</b> (видео и Reels), <b>Pinterest</b>, "
              "Reddit, VK… — пришлю видео, фото или всю карусель.\n\n"
              "Под видео: <b>🎵 Найти музыку</b> — что за песня играет, "
              "<b>🎧 Аудио</b> — звук в MP3.\n\n"
              "<b>Примечания</b>\n"
              "• Для X выбирается лучший bitrate до 720p; для Pinterest — MP4/m3u8 пина\n"
              "• Instagram Stories и часть постов требуют cookies (YTDLP_COOKIE_FILE)\n"
              "• Файлы ограничены 50 МБ, поэтому очень длинные видео идут в меньшем качестве\n"
              "• Уже отправленные ссылки приходят мгновенно из кэша",
        "uz": "<b>📥 Video/Story yuklash</b>\n\n"
              "<b>TikTok, Instagram</b> (postlar, Reels, <b>Stories</b>), <b>YouTube, "
              "X/Twitter, Facebook</b> (video va Reels), <b>Pinterest</b>, Reddit, VK… "
              "havolasini yuboring — video, rasm yoki butun karuselni yuboraman.\n\n"
              "Video ostida: <b>🎵 Musiqani topish</b> — qaysi qo'shiq yangrayapti, "
              "<b>🎧 Audio</b> — ovozi MP3 da.\n\n"
              "<b>Eslatmalar</b>\n"
              "• X postlarda 720p gacha eng yuqori bitrate tanlanadi; Pinterest'da pin MP4/m3u8 si\n"
              "• Instagram Story va ba'zi postlar uchun cookie kerak (YTDLP_COOKIE_FILE)\n"
              "• Fayllar 50 MB bilan cheklangan, shuning uchun juda uzun videolar pastroq sifatda\n"
              "• Yuborilgan havolalar keshdan darhol keladi",
    },
    "help_body_commands": {
        "en": "<b>📋 Commands</b>\n\n"
              "/search <i>query</i> — find music\n"
              "/lyrics <i>song</i> — get lyrics\n"
              "/lang — change language\n"
              "/help — this menu\n"
              "/circle — reply to a video for a round video note (or send /circle, then a video)\n"
              "/sticker · /gif — reply to a photo/video\n"
              "/slow · /nightcore · /bass — reply to audio for an effect\n"
              "/qr <i>text</i> — QR code · /info — reply to media for its properties\n"
              "/roll · /coin — just for fun\n\n"
              "<b>💬 Inline mode</b>\n"
              "In any chat type <code>{me} song name</code> and pick a track — "
              "it's sent right there, no need to leave the conversation.",
        "ru": "<b>📋 Команды</b>\n\n"
              "/search <i>запрос</i> — найти музыку\n"
              "/lyrics <i>песня</i> — текст песни\n"
              "/lang — сменить язык\n"
              "/help — это меню\n"
              "/circle — ответьте на видео (или пришлите /circle, затем видео) — кружок\n"
              "/sticker · /gif — ответьте на фото/видео\n"
              "/slow · /nightcore · /bass — ответьте на аудио для эффекта\n"
              "/qr <i>текст</i> — QR-код · /info — свойства файла ответом на медиа\n"
              "/roll · /coin — просто для веселья\n\n"
              "<b>💬 Inline-режим</b>\n"
              "В любом чате напиши <code>{me} название песни</code> и выбери трек — "
              "он отправится прямо туда, не выходя из переписки.",
        "uz": "<b>📋 Buyruqlar</b>\n\n"
              "/search <i>so'rov</i> — musiqa qidirish\n"
              "/lyrics <i>qo'shiq</i> — qo'shiq matni\n"
              "/lang — tilni o'zgartirish\n"
              "/help — shu menyu\n"
              "/circle — videoga javob (yoki avval /circle, keyin video) — dumaloq video\n"
              "/sticker · /gif — rasm/videoga javob\n"
              "/slow · /nightcore · /bass — audioga javob bilan effekt\n"
              "/qr <i>matn</i> — QR kod · /info — mediaga javob bilan fayl xususiyatlari\n"
              "/roll · /coin — shunchaki qiziq uchun\n\n"
              "<b>💬 Inline rejim</b>\n"
              "Istalgan chatda <code>{me} qo'shiq nomi</code> deb yozing va trekni tanlang — "
              "u suhbatdan chiqmasdan o'sha yerga yuboriladi.",
    },
    "help_body_support": {
        "en": "<b>💬 Help &amp; support</b>\n\n"
              "• Tracks and links you've already received come back instantly (cached in the database)\n"
              "• Protected tracks that can't be sent are hidden automatically\n"
              "• Bots can send files up to 50 MB\n"
              "• Use the 🌐 <b>Language</b> button to switch uz/ru/en any time\n\n"
              "Something not working? Send the failing link or a short description — "
              "the Mini App admin panel shows live status and logs.",
        "ru": "<b>💬 Помощь и поддержка</b>\n\n"
              "• Уже полученные треки и ссылки приходят мгновенно (кэш в базе)\n"
              "• Защищённые треки, которые нельзя отправить, скрываются автоматически\n"
              "• Боты могут отправлять файлы до 50 МБ\n"
              "• Кнопка 🌐 <b>Язык</b> переключает uz/ru/en в любой момент\n\n"
              "Что-то не работает? Пришли нерабочую ссылку или короткое описание — "
              "в админ-панели Mini App видны статус и логи.",
        "uz": "<b>💬 Yordam va qo'llab-quvvatlash</b>\n\n"
              "• Avval olingan treklar va havolalar bazadagi keshdan darhol keladi\n"
              "• Yuborib bo'lmaydigan himoyalangan treklar avtomatik yashiriladi\n"
              "• Botlar 50 MB gacha fayl yubora oladi\n"
              "• 🌐 <b>Til</b> tugmasi bilan istalgan vaqtda uz/ru/en o'zgartiriladi\n\n"
              "Ishlamayaptimi? Ishlamayotgan havolani yoki qisqa tavsif yuboring — "
              "Mini App admin panelida holat va loglar ko'rinadi.",
    },
}
