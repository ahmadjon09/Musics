# -*- coding: utf-8 -*-
"""Turkish (tr) and Tajik (tg) translations for the 86 legacy i18n keys.

Merged with the uz/ru/en snapshot by scripts/gen-texts.py into
tgcloud/lib/texts-data.js. Placeholders ({q}, {me}, {bot}, {n},
{title}, {artist}) and HTML tags must survive translation verbatim.
"""

TR = {
    "choose_lang": "🌐 <b>Dilinizi seçin</b>\nTilni tanlang · Выберите язык",
    "lang_set": "✅ Dil: Türkçe",
    "btn_lyrics": "Şarkı sözleri",
    "btn_similar": "Benzerleri",
    "btn_share": "↗ Paylaş",
    "btn_find_music": "🎵 Müziği bul",
    "btn_audio": "🎧 Ses",
    "btn_try_inline": "🔎 Satır içi aramayı dene",
    "btn_share_bot": "↗️ Botu paylaş",
    "btn_language": "🌐 Dil",
    "btn_load_audio": "▶ Sesi yükle",
    "btn_help_search": "🔎 Müzik arama",
    "btn_help_download": "📥 Video/Hikaye indirme",
    "btn_help_commands": "📋 Komutlar",
    "btn_help_support": "💬 Yardım ve destek",
    "btn_help_back": "◀ Geri",
    "nothing_found": "<b>{q}</b> için bir şey bulunamadı.",
    "search_failed": "Arama başarısız oldu. Lütfen daha sonra tekrar deneyin.",
    "similar_header": "🔁 <b>Benzerleri:</b> {title} — {artist}",
    "similar_failed": "Benzer parçalar yüklenemedi.",
    "similar_none": "Benzer parça bulunamadı.",
    "results_expired": "Bu sonuçların süresi doldu. Tekrar arayın.",
    "no_tracks_left": "İndirilebilir parça kalmadı.",
    "unknown_track": "Bilinmeyen parça",
    "lyrics_none": "Bu parça için şarkı sözleri bulunamadı.",
    "track_failed": "Bu parça indirilemedi. Başka bir tane deneyin.",
    "protected_removed": "Bu sürüm kullanılamıyor. YouTube sürümü gibi başka bir sonuç deneyin.",
    "inline_protected": "Bu sürüm kullanılamıyor. Başka bir sürüm arayın.",
    "inline_press_start": "@{bot} adresini açıp bir kez Başlat'a basın, sonra tekrar deneyin.",
    "inline_failed": "Bu parça yüklenemedi.",
    "inline_hint": "Bir şarkı veya sanatçı adı yazın…",
    "inline_open_bot": "Botu aç",
    "loading": "Yükleniyor…",
    "listening": "Dinleniyor…",
    "card_album": "Albüm",
    "card_released": "Çıkış",
    "card_genre": "Tür",
    "identify_failed": "Bu ses işlenemedi. Başka bir kayıt deneyin.",
    "not_recognized": "Buradaki müzik tanınamadı. Daha uzun veya daha net bir kayıt deneyin.",
    "file_too_big_20": "Bu dosya çok büyük — botlar 20 MB'a kadar indirebilir.",
    "post_music_question": "🎵 Bu gönderideki müziği bilmek ister misin?",
    "link_failed": "Bu bağlantıdan indirilemedi. Lütfen daha sonra tekrar deneyin.",
    "post_audio_failed": "Bu videonun sesi alınamadı.",
    "err_too_big": "Bu dosya 50 MB'den büyük — Telegram botların göndermesine izin vermiyor.",
    "err_private": "Bu gönderi gizli.",
    "err_age": "Bu gönderi yaş kısıtlamalı.",
    "err_too_long": "Bu video çok uzun.",
    "err_unavailable": "Bu içerik kullanılamıyor veya silindi.",
    "err_drm": "Bu sürüm DRM ile korunuyor. Kullanılabilen başka bir sürüm arayın.",
    "err_region": "Bu sürüm sunucunun bulunduğu bölgede kullanılamıyor. Başka bir sürüm deneyin.",
    "err_empty": "Bu gönderide indirilecek bir şey yok.",
    "err_unsupported": "Bu site desteklenmiyor.",
    "err_invalid_link": "Bu bağlantı doğru görünmüyor.",
    "err_rate": "Şu anda çok fazla istek var — bir dakika sonra tekrar deneyin.",
    "err_download": "Bu bağlantıdan indirilemedi. Gönderinin herkese açık olduğundan emin olun.",
    "err_nothing": "Bu gönderiden hiçbir şey indirilemedi.",
    "err_login": "Bu gönderiyi görüntülemek için giriş gerekiyor, indiremiyorum.",
    "err_audio": "Bu bağlantıdan ses alınamadı.",
    "err_old_post": "Bu gönderi çok eski — bağlantıyı tekrar gönderin.",
    "err_timeout": "Site yanıt vermek için çok uzun sürdü — bağlantıyı biraz sonra tekrar deneyin.",
    "err_story_login": "Instagram Hikayeleri giriş yapılmış bir oturum gerektiriyor. Çerezlerinizi ekleyin (YTDLP_COOKIE_FILE gizli değeri) veya herkese açık bir gönderi/reel bağlantısı gönderin.",
    "search_usage": "Şu şekilde gönderin: <code>/search Adele Hello</code>",
    "lyrics_usage": "Şu şekilde gönderin: <code>/lyrics Adele Hello</code>\nveya bir parçaya yanıt olarak <code>/lyrics</code> gönderin.",
    "maintenance_hold": "🛠️ <b>Bakım sürüyor</b> — bot kısa süreliğine çevrimdışı. Lütfen yakında tekrar deneyin.",
    "miniapp_hint": "🎧 <b>Mini Uygulama</b> — müziğinize Telegram içinden göz atın, arayın ve çalın.",
    "miniapp_admin_hint": "📊 <b>Yönetim paneli</b> — bot durumu, günlükler ve kontroller.",
    "btn_open_miniapp": "🎧 Mini Uygulamayı aç",
    "btn_admin_panel": "📊 Yönetim Panelini aç",
    "draft_finding": "🔎 Müzik bulunuyor…",
    "draft_searching": "🎧 Parçalar aranıyor…",
    "items_sent": "⬇️ {n} öğe gönderildi",
    "unknown_command": "Bilinmeyen komut — /help bölümüne bakın",
    "cache_entries": "Önbellek kayıtları: <b>{n}</b>",
    "cmd_search": "Müzik bul",
    "cmd_lyrics": "Şarkı sözlerini al",
    "cmd_lang": "Dili değiştir",
    "cmd_help": "Neler yapabilirim",
    "bot_description": "İsmiyle herhangi bir şarkıyı bulun, sesli mesajdan veya videodan müziği tanıyın, şarkı sözlerini okuyun; TikTok, Instagram, YouTube ve daha fazlasından video ve fotoğraf indirin.",
    "bot_short_description": "Müzik arayın, tanıyın ve paylaşın. Şarkı sözleri ve video indirme dahil.",
    "welcome": "<b>Merhaba! Ben müzik asistanınızım.</b>\n\nBana bir <b>şarkı veya sanatçı adı</b> gönderin, bulayım.\nBana bir <b>sesli mesaj</b> veya video gönderin, ne çaldığını söyleyeyim.\nTikTok, Instagram, YouTube ve daha fazlasından bir <b>bağlantı</b> gönderin — indireyim.\n\nYapabileceklerimin hepsini görmek için /help'i açın.",
    "help": """<b>📖 Yardım</b>

<b>🔎 Arama</b>
Bir şarkı veya sanatçı adı gönderin — veya /search <i>sorgu</i> kullanın. Kapak resmiyle birlikte parçayı almak için bir numaraya dokunun.

<b>🎙 Bir şarkıyı tanıyın</b>
Bir sesli mesaj, ses dosyası, video veya video notu gönderin. Şarkıyı, albümü ve yılı, sonra da parçanın tamamını göstereyim.

<b>📥 Bağlantıdan indirin</b>
TikTok, Instagram, YouTube, X, Facebook, Pinterest, Reddit, VK'dan bir bağlantı gönderin — videoyu, fotoğrafı veya tüm karuseli göndereyim. Bir videonun altında: çalan şarkıyı gösteren <b>Müziği bul</b>, sesi MP3 olarak veren <b>Ses</b>.

<b>💬 Satır içi mod</b>
Herhangi bir sohbette <code>{me} şarkı adı</code> yazın ve bir parça seçin — konuşmadan çıkmadan, tam orada gönderilir.

<b>🎵 Her parçanın altında</b>
<b>Şarkı sözleri</b> — şarkının tam metni
<b>Benzerleri</b> — aynı havadaki parçalar
<b>Paylaş</b> — bir arkadaşınıza gönderin

<b>Komutlar</b>
/search <i>sorgu</i> — müzik bulun
/lyrics <i>şarkı</i> — şarkı sözlerini alın
/lang — dili değiştirin
/help — bu sayfa
<blockquote expandable><b>İpuçları</b>
• Sanatçı + başlık en doğru sonuçları verir: <i>Adele Hello</i>
• Kopyalamak için bir süreye dokunun
• Tanıma için 5–15 saniyelik net ses yeterlidir
• Önceden aldığınız parçalar ve bağlantılar anında geri gelir
• Botlar 50 MB'a kadar dosya gönderebilir, bu yüzden uzun videolar daha düşük kalitede gelir
• Gönderilemeyen korumalı parçalar otomatik gizlenir</blockquote>""",
    "help_menu": """<b>📖 Yardım</b>

Aşağıdan bir bölüm seçin:
🔎 <b>Müzik arama</b> — şarkılar, şarkı sözleri, tanıma
📥 <b>Video/Hikaye indirme</b> — TikTok, Instagram, X, Facebook, Pinterest…
📋 <b>Komutlar</b> — tüm bot komutları ve satır içi mod
💬 <b>Yardım ve destek</b> — ipuçları ve sorun giderme

Veya aramak için bana bir <b>şarkı adı</b> gönderin.""",
    "help_body_search": """<b>🔎 Müzik arama</b>

• Bir <b>şarkı veya sanatçı adı</b> gönderin — veya /search <i>sorgu</i> kullanın
• Kapak resmiyle birlikte parçayı almak için bir numaraya dokunun
• Her parçanın altında: <b>Şarkı sözleri</b>, <b>Benzerleri</b>, <b>Paylaş</b>
• Bir <b>sesli mesaj</b>, ses dosyası veya video gönderin — şarkıyı tanıyayım

<b>İpuçları</b>
• Sanatçı + başlık en doğru sonuçları verir: <i>Adele Hello</i>
• Tam eşleşmeler her zaman önce gösterilir; remiks/yavaşlatılmış sürümler yalnızca istenince
• Kopyalamak için bir süreye dokunun
• Tanıma için 5–15 saniyelik net ses yeterlidir""",
    "help_body_download": """<b>📥 Video/Hikaye indirme</b>

<b>TikTok, Instagram</b> (gönderiler, Reels, <b>Hikayeler</b>), <b>YouTube, X/Twitter, Facebook</b> (videolar ve Reels), <b>Pinterest</b>, Reddit, VK'dan bir bağlantı gönderin — videoyu, fotoğrafları veya tüm karuseli göndereyim.

Bir videonun altında: çalan şarkıyı gösteren <b>🎵 Müziği bul</b>, sesi MP3 olarak veren <b>🎧 Ses</b>.

<b>Notlar</b>
• X gönderileri 720p içinde en iyi bit hızını indirir; GIF'ler animasyon olarak, fotoğraflar fotoğraf olarak gider
• Instagram Hikayeleri ve bazı gönderiler giriş çerezleri gerektirir (YTDLP_COOKIE_FILE)
• Dosyalar 50 MB ile sınırlıdır, bu yüzden çok uzun videolar daha düşük kalitede gelir
• Daha önce gönderilen bağlantılar önbellekten anında geri gelir""",
    "help_body_commands": """<b>📋 Komutlar</b>

/search <i>sorgu</i> — müzik bulun
/lyrics <i>şarkı</i> — şarkı sözlerini alın
/lang — dili değiştirin
/help — bu menü

<b>💬 Satır içi mod</b>
Herhangi bir sohbette <code>{me} şarkı adı</code> yazın ve bir parça seçin — konuşmadan çıkmadan, tam orada gönderilir.""",
    "help_body_support": """<b>💬 Yardım ve destek</b>

• Önceden aldığınız parçalar ve bağlantılar anında geri gelir (veritabanında önbelleğe alınır)
• Gönderilemeyen korumalı parçalar otomatik gizlenir
• Botlar 50 MB'a kadar dosya gönderebilir
• Dili istediğiniz zaman 🌐 <b>Dil</b> düğmesiyle değiştirin

Bir şey çalışmıyor mu? Başarısız bağlantıyı veya kısa bir açıklamayı gönderin.""",
}

TG = {
    "choose_lang": "🌐 <b>Забонатонро интихоб кунед</b>\nTilni tanlang · Выберите язык",
    "lang_set": "✅ Забон: Тоҷикӣ",
    "btn_lyrics": "Матни суруд",
    "btn_similar": "Монандҳо",
    "btn_share": "↗ Мубодила",
    "btn_find_music": "🎵 Мусқиқиро ёбед",
    "btn_audio": "🎧 Аудио",
    "btn_try_inline": "🔎 Ҷустуҷӯи дохилии хаттиро санҷед",
    "btn_share_bot": "↗️ Ботро мубодила кунед",
    "btn_language": "🌐 Забон",
    "btn_load_audio": "▶ Бор кардани аудио",
    "btn_help_search": "🔎 Ҷустуҷӯи мусиқӣ",
    "btn_help_download": "📥 Боргирии видео/Сторис",
    "btn_help_commands": "📋 Фармонҳо",
    "btn_help_support": "💬 Ёрӣ ва дастгирӣ",
    "btn_help_back": "◀ Бозгашт",
    "nothing_found": "Барои <b>{q}</b> чизе ёфт нашуд.",
    "search_failed": "Ҷустуҷӯ ноком шуд. Лутфан баъдтар боз кӯшиш кунед.",
    "similar_header": "🔁 <b>Монанд ба</b> {title} — {artist}",
    "similar_failed": "Трекҳои монанд бор карда нашуд.",
    "similar_none": "Трекҳои монанд ёфт нашуд.",
    "results_expired": "Вақти ин натиҷаҳо гузашт. Боз ҷустуҷӯ кунед.",
    "results_expired_fix": "dummy",
    "no_tracks_left": "Трекҳои боршаванда намонд.",
    "unknown_track": "Треки номаълум",
    "lyrics_none": "Барои ин трек матни суруд ёфт нашуд.",
    "track_failed": "Ин трек бор карда нашуд. Дигареро кӯшиш кунед.",
    "protected_removed": "Ин версия дастнорас аст. Натиҷаи дигареро, масалан версияи YouTube-ро кӯшиш кунед.",
    "inline_protected": "Ин версия дастнорас аст. Версияи дигареро ҷустуҷӯ кунед.",
    "inline_press_start": "@{bot}-ро кушода, як маротиба Оғозро пахш кунед, сипас боз кӯшиш кунед.",
    "inline_failed": "Ин трек бор карда нашуд.",
    "inline_hint": "Номи суруд ё овозхонро нависед…",
    "inline_open_bot": "Ботро кушоед",
    "loading": "Бор карда мешавад…",
    "listening": "Гӯш дода мешавад…",
    "card_album": "Албом",
    "card_released": "Баромад",
    "card_genre": "Жанр",
    "identify_failed": "Ин аудио коркард карда нашуд. Сабти дигареро кӯшиш кунед.",
    "not_recognized": "Мусиқи дар ин ҷо шинохта нашуд. Сабти дарозтар ё равшантарро кӯшиш кунед.",
    "file_too_big_20": "Ин файл хеле калон аст — ботҳо то 20 МБ бор карда метавонанд.",
    "post_music_question": "🎵 Мехоҳед, ки мусиқи дар ин пост фаҳмед?",
    "link_failed": "Аз ин пайванд бор карда нашуд. Лутфан баъдтар боз кӯшиш кунед.",
    "post_audio_failed": "Овози ин видео гирифта нашуд.",
    "err_too_big": "Ин файл аз 50 МБ калонтар аст — Telegram ба ботҳо иҷозат намедиҳад, ки онро фиристанд.",
    "err_private": "Ин пост махфӣ аст.",
    "err_age": "Ин пост маҳдудияти синну солӣ дорад.",
    "err_too_long": "Ин видео хеле дароз аст.",
    "err_unavailable": "Ин мундариҷа дастнорас аст ё нест карда шуд.",
    "err_drm": "Ин версия бо DRM ҳифз шудааст. Версияи дастраси дигареро ҷустуҷӯ кунед.",
    "err_region": "Ин версия дар минтақаи сервер дастнорас аст. Версияи дигареро кӯшиш кунед.",
    "err_empty": "Дар ин пост барои бор кардан чизе нест.",
    "err_unsupported": "Ин сайт дастгирӣ намешавад.",
    "err_invalid_link": "Ин пайванд дуруст ба назар намерасад.",
    "err_rate": "Ҳоло дархостҳо аз ҳад зиёд аст — як дақиқа пас боз кӯшиш кунед.",
    "err_download": "Аз ин пайванд бор карда нашуд. Боварӣ ҳосил кунед, ки пост оммавӣ аст.",
    "err_nothing": "Аз ин пост чизе бор карда нашуд.",
    "err_login": "Барои дидани ин пост ворид шудан лозим аст, бинобар ин бор карда наметавонам.",
    "err_audio": "Аз ин пайванд аудио гирифта нашуд.",
    "err_old_post": "Ин пост хеле кӯҳна аст — пайвандро боз фиристед.",
    "err_timeout": "Сайт хеле дароз ҷавоб дод — пайвандро каме пас боз кӯшиш кунед.",
    "err_story_login": "Сторисҳои Instagram ба сеанси воридшуда ниёз доранд. Кукиҳои худро илова кунед (сирри YTDLP_COOKIE_FILE) ё пайванди пости/рилси оммавиро фиристед.",
    "search_usage": "Ин тавр фиристед: <code>/search Adele Hello</code>",
    "lyrics_usage": "Ин тавр фиристед: <code>/lyrics Adele Hello</code>\nё ба трек ҷавобан <code>/lyrics</code> фиристед.",
    "maintenance_hold": "🛠️ <b>Кори техникӣ идома дорад</b> — бот муваққатан офлайн аст. Лутфан ба наздикӣ боз кӯшиш кунед.",
    "miniapp_hint": "🎧 <b>Мини Барнома</b> — мусиқиатонро дар дохили Telegram дида, ҷустуҷӯ кунед ва навозед.",
    "miniapp_admin_hint": "📊 <b>Панели маъмур</b> — ҳолати бот, журналҳо ва назорат.",
    "btn_open_miniapp": "🎧 Мини Барномаро кушоед",
    "btn_admin_panel": "📊 Панели маъмурро кушоед",
    "draft_finding": "🔎 Мусиқӣ ёфта мешавад…",
    "draft_searching": "🎧 Трекҳо ҷустуҷӯ мешаванд…",
    "items_sent": "⬇️ {n} адад фириста шуд",
    "unknown_command": "Фармони номаълум — ба /help нигаред",
    "cache_entries": "Сабтҳои кэш: <b>{n}</b>",
    "cmd_search": "Мусиқӣ ёбед",
    "cmd_lyrics": "Матни сурудро гиред",
    "cmd_lang": "Забонро иваз кунед",
    "cmd_help": "Ман чӣ кор карда метавонам",
    "bot_description": "Ҳар як сурудро бо ном ёбед, мусиқиро аз паёми овозӣ ё видео шиносед, матни сурудҳоро хонед; видео ва аксҳоро аз TikTok, Instagram, YouTube ва ғайра бор кунед.",
    "bot_short_description": "Мусиқӣ ҷустуҷӯ кунед, шиносед ва мубодила кунед. Матни суруд ва боргирии видео низ ҳаст.",
    "welcome": "<b>Салом! Ман ёрдамчии мусиқии шумо ҳастам.</b>\n\nБа ман <b>номи суруд ё овозхон</b> фиристед, ман онро меёбам.\nБа ман <b>паёми овозӣ</b> ё видео фиристед, ман мегӯям, ки чӣ навохта мешавад.\nАз TikTok, Instagram, YouTube ва ғайра <b>пайванд</b> фиристед — ман онро бор мекунам.\n\nБарои дидани ҳамаи имкониятҳоям /help-ро кушоед.",
    "help": """<b>📖 Ёрӣ</b>

<b>🔎 Ҷустуҷӯ</b>
Номи суруд ё овозхонро фиристед — ё /search <i>пурсуҷӯ</i>-ро истифода баред. Барои гирифтани трек бо муқоваи он ба ягон рақам пахш кунед.

<b>🎙 Шинохтани суруд</b>
Паёми овозӣ, файли аудио, видео ё қайди видеоиро фиристед. Ман суруд, албом ва солро нишон медиҳам, сипас треки пурраро мефиристам.

<b>📥 Боргирӣ аз пайванд</b>
Аз TikTok, Instagram, YouTube, X, Facebook, Pinterest, Reddit, VK пайванд фиристед — ман видео, акс ё тамоми каруселро мефиристам. Зери видео: <b>Мусиқиро ёбед</b> — кадом суруд навохта мешавад, <b>Аудио</b> — овоз ба таври MP3.

<b>💬 Реҷаи дохилӣ</b>
Дар ҳар гуна чат <code>{me} номи суруд</code> нависед ва трекро интихоб кунед — он ҳамон ҷо, бе тарк кардани сӯҳбат фириста мешавад.

<b>🎵 Зери ҳар трек</b>
<b>Матни суруд</b> — матни пурраи суруд
<b>Монандҳо</b> — трекҳо бо ҳамон ҳолҳо
<b>Мубодила</b> — ба дӯст фиристед

<b>Фармонҳо</b>
/search <i>пурсуҷӯ</i> — мусиқӣ ёбед
/lyrics <i>суруд</i> — матни сурудро гиред
/lang — забонро иваз кунед
/help — ин саҳифа
<blockquote expandable><b>Маслиҳатҳо</b>
• Овозхон + унвон дақиқтарин натиҷаҳоро медиҳад: <i>Adele Hello</i>
• Барои нусхабардорӣ ба вақт пахш кунед
• Барои шинохтан 5–15 сонияи овози равшан кифоя аст
• Трекҳо ва пайвандҳое, ки аллакай гирифтаед, фавран бармегарданд
• Ботҳо то 50 МБ файл фиристода метавонанд, бинобар ин видеоҳои дароз бо сифати пасттар меоянд
• Трекҳои ҳифзшудае, ки фиристода намешаванд, ба таври худкор пинҳон карда мешаванд</blockquote>""",
    "help_menu": """<b>📖 Ёрӣ</b>

Аз зер қисматеро интихоб кунед:
🔎 <b>Ҷустуҷӯи мусиқӣ</b> — сурудҳо, матни суруд, шинохтан
📥 <b>Боргирии видео/Сторис</b> — TikTok, Instagram, X, Facebook, Pinterest…
📋 <b>Фармонҳо</b> — ҳамаи фармонҳои бот ва реҷаи дохилӣ
💬 <b>Ёрӣ ва дастгирӣ</b> — маслиҳатҳо ва бартараф кардани мушкилот

Ё барои ҷустуҷӯ ба ман <b>номи суруд</b> фиристед.""",
    "help_body_search": """<b>🔎 Ҷустуҷӯи мусиқӣ</b>

• <b>Номи суруд ё овозхон</b> фиристед — ё /search <i>пурсуҷӯ</i>-ро истифода баред
• Барои гирифтани трек бо муқоваи он ба ягон рақам пахш кунед
• Зери ҳар трек: <b>Матни суруд</b>, <b>Монандҳо</b>, <b>Мубодила</b>
• <b>Паёми овозӣ</b>, файли аудио ё видео фиристед — сурудро мешиносам

<b>Маслиҳатҳо</b>
• Овозхон + унвон дақиқтарин натиҷаҳоро медиҳад: <i>Adele Hello</i>
• Мутобиқатҳои дақиқ ҳамеша аввал нишон дода мешаванд; ремикс/версияи суст танҳо ҳангоми дархост
• Барои нусхабардорӣ ба вақт пахш кунед
• Барои шинохтан 5–15 сонияи овози равшан кифоя аст""",
    "help_body_download": """<b>📥 Боргирии видео/Сторис</b>

Аз <b>TikTok, Instagram</b> (постҳо, Рилсҳо, <b>Сторисҳо</b>), <b>YouTube, X/Twitter, Facebook</b> (видеоҳо ва Рилсҳо), <b>Pinterest</b>, Reddit, VK пайванд фиристед — ман видео, аксҳо ё тамоми каруселро мефиристам.

Зери видео: <b>🎵 Мусиқиро ёбед</b> — суруде, ки навохта мешавад, <b>🎧 Аудио</b> — овоз ба таври MP3.

<b>Эзоҳҳо</b>
• Постҳои X беҳтарин битрейтро дар доираи 720p бор мекунанд; GIFҳо ба таври аниматсия, аксҳо ба таври акс фириста мешаванд
• Сторисҳои Instagram ва баъзе постҳо ба кукиҳои воридшавӣ ниёз доранд (YTDLP_COOKIE_FILE)
• Файлҳо то 50 МБ маҳдуданд, бинобар ин видеоҳои хеле дароз бо сифати пасттар меоянд
• Пайвандҳои аллакай фиристашуда аз кэш фавран бармегарданд""",
    "help_body_commands": """<b>📋 Фармонҳо</b>

/search <i>пурсуҷӯ</i> — мусиқӣ ёбед
/lyrics <i>суруд</i> — матни сурудро гиред
/lang — забонро иваз кунед
/help — ин меню

<b>💬 Реҷаи дохилӣ</b>
Дар ҳар гуна чат <code>{me} номи суруд</code> нависед ва трекро интихоб кунед — он ҳамон ҷо, бе тарк кардани сӯҳбат фириста мешавад.""",
    "help_body_support": """<b>💬 Ёрӣ ва дастгирӣ</b>

• Трекҳо ва пайвандҳое, ки аллакай гирифтаед, фавран бармегарданд (дар базаи додаҳо кэш карда мешаванд)
• Трекҳои ҳифзшудае, ки фиристода намешаванд, ба таври худкор пинҳон карда мешаванд
• Ботҳо то 50 МБ файл фиристода метавонанд
• Забонро дар ҳар вақт бо тугмаи 🌐 <b>Забон</b> иваз кунед

Чизе кор намекунад? Пайванди нокомшуда ё тавсифи кӯтоҳро фиристед.""",
}

# Remove the accidental placeholder key if present.
TG.pop("results_expired_fix", None)
