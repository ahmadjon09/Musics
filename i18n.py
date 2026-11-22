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
    "btn_try_inline": {"en": "🔎 Try inline search", "ru": "🔎 Inline-поиск", "uz": "🔎 Inline qidiruv"},
    "btn_share_bot": {"en": "↗ Share the bot", "ru": "↗ Поделиться ботом", "uz": "↗ Botni ulashish"},
    "btn_language": {"en": "🌐 Language", "ru": "🌐 Язык", "uz": "🌐 Til"},
    "btn_load_audio": {"en": "▶ Load audio", "ru": "▶ Загрузить аудио", "uz": "▶ Audioni yuklash"},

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
    "cmd_search": {"en": "Find music", "ru": "Найти музыку", "uz": "Musiqa qidirish"},
    "cmd_lyrics": {"en": "Get song lyrics", "ru": "Текст песни", "uz": "Qo'shiq matni"},
    "cmd_lang": {"en": "Change language", "ru": "Сменить язык", "uz": "Tilni o'zgartirish"},
    "cmd_help": {"en": "What I can do", "ru": "Что я умею", "uz": "Nimalar qila olaman"},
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
}
