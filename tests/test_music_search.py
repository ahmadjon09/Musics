import ast
import functools
import glob
import html
import hashlib
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, TimeoutError as PoolTimeoutError, wait
from contextlib import contextmanager
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qsl, quote_plus, urljoin, urlparse

from instagram_media import InstagramMediaIE, is_instagram_post, is_instagram_story
from x_media import is_x_url, x_format, x_format_sort, x_media_entries, x_media_variants, x_photo_urls
from media_probe import probe_bytes as _probe_media_bytes, sniff_kind
from facebook_media import is_facebook_post, is_facebook_url, is_facebook_video, download_facebook_photos, GalleryDlError
from instagram_music import music_in_post, best_track_in_post
from pinterest_media import is_pinterest_url
from gallery_media import gallery_kind
from threads_media import is_threads_url
from telegram_media import is_telegram_post_url
from ranking import rank_results, relevance_score, pin_exact_match

import requests
import yt_dlp
from telebot import types

# Import the actual search/downloader functions without starting the bot or its GPU UI.
source = ast.parse(Path('app.py').read_text())
FUNCTIONS = {
    'soundcloud_ytdlp_options', 'is_soundcloud_url', 'is_youtube_url', 'youtube_proxy',
    'youtube_egress_scope', '_with_youtube_proxy', 'ytdlp_options_for_url',
    '_pot_extractor_args', '_apply_pot_options', 'sc_get',
    'format_duration', 'strip_emojis', 'split_artist_title', '_is_usable', '_is_opus', 'pick_transcoding',
    'track_from_api', 'ProtectedTrackError', 'soundcloud_cookie_scope', 'youtube_cookie_scope',
    'unavailable_key', 'mark_protected', 'is_downloadable', '_tracks_from_collection',
    '_soundcloud_next_params', '_search_pages', '_search_api', '_search_ytdlp', 'search_soundcloud',
    'is_music_video', 'music_score', 'youtube_track_from_entry', 'inline_eligible', '_youtube_options',
    '_search_youtube', '_merge_search_results', '_merged_search_key',
    '_order_search_results', '_soundcloud_bonus',
    'search_tracks', 'ram_tempdir', 'parse_m3u8', 'download_audio_direct', 'download_audio_ytdlp',
    '_download_audio_ytdlp_once', '_probe_duration', '_probe_bytes_duration', '_check_not_truncated',
    '_fetch_segment', '_availability_reason', 'download_audio', 'remember_tracks', 'get_track', 'related_tracks',
    'MediaError', 'TooBigError', '_ext', 'media_kind', 'media_item', '_media_ytdlp', '_media_ytdlp_once',
    '_audio_cobalt', 'download_media_audio', '_media_audio_ytdlp_once',
    '_ytdlp_error', 'results_page', 'esc', 'shorten', 'fill_inline_message', 'with_retry',
    # per-source media fallbacks (Pinterest / X / Facebook / Instagram Stories)
    '_source_kind', '_run_source', '_source_video_item', '_media_fallbacks',
    '_pinterest_video_fallback', '_x_video_fallback', '_x_media_fallback',
    '_x_gallery_fallback', '_facebook_video_fallback',
    '_instagram_story_fallback', '_SourceTimeout', '_is_timeout_error',
    # wide platform fallbacks (Threads / Telegram / gallery-dl networks)
    '_fetch_items_parallel', '_items_from_media_urls',
    '_threads_fallback', '_telegram_fallback', '_gallery_fallback',
    '_runtime_exe', '_js_runtimes', '_ffmpeg_exe',
}
module = ast.Module(body=[node for node in source.body
                          if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in FUNCTIONS],
                    type_ignores=[])

# Module-level compiled regexes referenced by the extracted functions.
CONSTANTS = ast.Module(
    body=[node for node in source.body if isinstance(node, ast.Assign)
          and any(isinstance(t, ast.Name) and t.id in ('NON_MUSIC_RE', 'MUSIC_HINT_RE') for t in node.targets)],
    type_ignores=[])
const_env = {'re': re}
exec(compile(CONSTANTS, 'app.py', 'exec'), const_env)


def api_track(number, *, policy='ALLOW', protocol='progressive', preset='mp3_128', mime='audio/mpeg',
              snipped=False, url=None, original=False):
    transcoding = {
        'url': url or f'https://api-v2.soundcloud.com/media/{number}/stream',
        'preset': preset, 'format': {'protocol': protocol, 'mime_type': mime}, 'snipped': snipped,
    }
    return {'id': number, 'title': f'Artist - Song {number}', 'duration': 210000,
            'permalink_url': f'https://soundcloud.com/artist/song-{number}', 'policy': policy,
            'downloadable': original, 'has_downloads_left': original,
            'user': {'username': 'Artist'}, 'media': {'transcodings': [transcoding]}}


def youtube_entry(video_id='abcdefghijk', **changes):
    entry = {'id': video_id, 'title': 'Artist - Song (Official Audio)', 'channel': 'Artist - Topic',
             'duration': 211}
    entry.update(changes)
    return entry


class MusicTests(unittest.TestCase):
    def test_media_download_retries_without_rejected_cookies(self):
        # A configured jar can itself break extraction (rejected session →
        # TikTok 403 / Instagram login-page-as-JSON). The media path must
        # retry once cookie-less before giving up to the fallbacks.
        e = self.env
        attempts = []

        class FlakyCookieDL:
            def __init__(self, options):
                attempts.append("cookiefile" in options)
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True, ie_key=None):
                if "cookiefile" in self.options:
                    raise Exception("HTTP Error 403: Forbidden")
                Path(self.options['outtmpl'].replace('%(autonumber)03d', '001')
                     .replace('%(ext)s', 'mp4')).write_bytes(b'\x00\x00\x00\x18ftypmp42video')
                return {'title': 'TikTok video'}

        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FlakyCookieDL, utils=yt_dlp.utils)
        e['YTDLP_COOKIE_FILE'] = "# Netscape HTTP Cookie File\n.tiktok.com\tTRUE\t/\tFALSE\t0\tsessionid\tx\n"
        result = e['_media_ytdlp_once']("https://www.tiktok.com/@a/video/123", None)
        self.assertEqual(attempts, [True, False])  # with cookies failed, cookie-less worked
        self.assertTrue(result["items"])

    def test_instagram_download_uses_photo_adapter_and_full_carousel_limit(self):
        e = self.env
        seen = {}
        class FakeYoutubeDL:
            def __init__(self, options):
                seen.update(options)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def add_info_extractor(self, extractor):
                seen['extractor'] = type(extractor).__name__
            def extract_info(self, url, download=True, ie_key=None):
                seen['ie_key'] = ie_key
                Path(seen['outtmpl'].replace('%(autonumber)03d', '001').replace('%(ext)s', 'jpg')).write_bytes(b'photo')
                return {'title': 'Instagram photo'}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        e['_pinterest_photo'] = Mock(return_value=None)
        result = e['_media_ytdlp']('https://www.instagram.com/p/abc/')
        self.assertEqual(result['items'][0]['kind'], 'photo')
        self.assertEqual(seen['extractor'], 'InstagramMediaIE')
        self.assertEqual(seen['ie_key'], 'InstagramMedia')
        self.assertEqual(seen['playlistend'], 30)
        self.assertEqual(seen['format'], 'best/bestvideo')

    def test_music_search_filters(self):
        e = self.env
        for changes in ({'duration': 49}, {'duration': 1200},
                        {'title': 'Python dars 1'}, {'title': 'Guitar tutorial'},
                        {'title': 'Урок математики'}, {'title': 'A' * 141}):
            self.assertIsNone(e['youtube_track_from_entry'](youtube_entry(**changes)), changes)
        for seconds in (50, 600):
            self.assertIsNotNone(e['youtube_track_from_entry'](youtube_entry(duration=seconds)))
        track = e['track_from_api'](api_track(1))
        track['duration'] = 49
        self.assertFalse(e['is_downloadable'](track))
        track['duration'] = 50
        self.assertTrue(e['is_downloadable'](track))

    def test_non_music_content_is_filtered_out_of_search(self):
        e = self.env
        for changes in ({'title': 'Podcast episode 12'}, {'title': 'Документальный фильм о войне'},
                        {'title': 'Gaming gameplay walkthrough'}, {'title': 'World news today'},
                        {'title': 'Shorts clip'}, {'title': 'Аудиокнига часть 3'},
                        {'title': 'Python dars 2'}, {'title': 'Interview with the director'},
                        {'title': 'Unboxing the new phone'}, {'title': 'Выпуск 34'}):
            self.assertIsNone(e['youtube_track_from_entry'](youtube_entry(**changes)), changes)
        # plain songs and official music releases still pass
        for changes in ({'title': 'Artist - Song'}, {'title': 'Artist - Song (Official Music Video)'},
                        {'title': 'Artist - Song (Lyrics)'}):
            self.assertIsNotNone(e['youtube_track_from_entry'](youtube_entry(**changes)), changes)

    def test_music_score_prefers_official_music_channels(self):
        e = self.env
        topic = e['youtube_track_from_entry'](youtube_entry(channel='Artist - Topic'))
        vevo = e['youtube_track_from_entry'](youtube_entry(channel='ArtistVEVO'))
        random = e['youtube_track_from_entry'](youtube_entry(channel='Random Vlogs', title='Artist - Song'))
        official = e['youtube_track_from_entry'](
            youtube_entry(channel='Random Vlogs', title='Artist - Song (Official Audio)'))
        self.assertGreater(topic['music_score'], random['music_score'])
        self.assertGreater(vevo['music_score'], random['music_score'])
        self.assertGreater(official['music_score'], random['music_score'])
        self.assertEqual(random['music_score'], 0)

    def test_inline_results_are_strictly_capped_by_duration(self):
        e = self.env
        base = e['track_from_api'](api_track(1))
        base['duration'] = 211
        self.assertTrue(e['inline_eligible'](base))
        self.assertTrue(e['inline_eligible'](dict(base, duration=720)))   # 12:00 allowed
        self.assertFalse(e['inline_eligible'](dict(base, duration=721)))  # 12:01 dropped
        self.assertFalse(e['inline_eligible'](dict(base, duration=49)))   # too short
        yt = e['youtube_track_from_entry'](youtube_entry())
        e['mark_protected'](yt)
        self.assertFalse(e['inline_eligible'](yt))  # protected tracks are not offered inline

    def test_youtube_search_queries_music_first_and_falls_back_to_web(self):
        e = self.env
        seen_queries = []

        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=False, process=False):
                seen_queries.append(url)
                if url.startswith('https://music.youtube.com/'):
                    raise yt_dlp.utils.DownloadError('music search blocked')
                return {'entries': [youtube_entry()]}

        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        tracks = e['_search_youtube']('artist song', 5)
        self.assertEqual([t['id'] for t in tracks], ['yt_abcdefghijk'])
        # Both sources are issued IN PARALLEL: the failing music.youtube.com
        # source must not hide the plain web search results.
        self.assertTrue(any(q.startswith('https://music.youtube.com/search?q=') for q in seen_queries))
        self.assertTrue(any(q.startswith('ytsearch') for q in seen_queries))
        # with music search disabled only the web search runs
        e['YOUTUBE_MUSIC_SEARCH'] = False
        self.cache.clear()
        seen_queries.clear()
        e['_search_youtube']('artist song', 5)
        self.assertEqual(len(seen_queries), 1)
        self.assertTrue(seen_queries[0].startswith('ytsearch'))

    def test_youtube_search_ranks_music_releases_first(self):
        e = self.env
        entries = [youtube_entry('aaaaaaaaaaa', channel='Random Vlogs', title='Song'),
                   youtube_entry('bbbbbbbbbbb', channel='Artist - Topic', title='Song')]
        extractor = Mock()
        extractor.__enter__ = Mock(return_value=extractor)
        extractor.__exit__ = Mock(return_value=False)
        extractor.extract_info.return_value = {'entries': entries}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=Mock(return_value=extractor))
        e['YOUTUBE_MUSIC_SEARCH'] = False
        tracks = e['_search_youtube']('song', 10)
        self.assertEqual([t['id'] for t in tracks], ['yt_bbbbbbbbbbb', 'yt_aaaaaaaaaaa'])

    def test_emoji_are_removed_without_hiding_the_song(self):
        e = self.env
        track = e['youtube_track_from_entry'](youtube_entry(
            title='Artist 👨\u200d👩\u200d👧\u200d👦 - Song 🔥👍🏽🇺🇿 ❤️ ▶️ (Official Audio)'))
        self.assertIsNotNone(track)
        self.assertEqual(track['name'], 'Artist - Song')
        self.assertEqual((track['artist'], track['title']), ('Artist', 'Song'))
        self.assertEqual(e['strip_emojis']('1️⃣ 2️⃣ #️⃣ *️⃣'), '')
        self.assertEqual(e['strip_emojis']('  Text   ✨ stays 🫶 here  '), 'Text stays here')
        self.assertEqual(e['strip_emojis']('12 + 34 = 46 #music *rock* — café'),
                         '12 + 34 = 46 #music *rock* - café')
        self.assertEqual(e['strip_emojis']('Song (Official Video) — Remix (feat. Guest)'),
                         'Song - Remix')
        self.assertEqual(e['strip_emojis']('Song (slowed)'), 'Song slowed')
        self.assertEqual(e['strip_emojis']('Song (Slowed + Reverb)'), 'Song Slowed + Reverb')
        self.assertEqual(e['strip_emojis']('Song (sped up)'), 'Song sped up')
        self.assertEqual(e['strip_emojis']('Song (Live at Wembley)'), 'Song Live at Wembley')
        self.assertEqual(e['strip_emojis']('Song (outer (inner) note)'), 'Song')
        self.assertEqual(e['strip_emojis']('Keep (unclosed'), 'Keep (unclosed')
        self.assertIsNone(e['youtube_track_from_entry'](youtube_entry(title='🔥🎵💿')))

    def test_youtube_registry_cache_is_batched(self):
        e = self.env
        e['cache_set_many'] = Mock()
        tracks = [e['youtube_track_from_entry'](youtube_entry()),
                  e['youtube_track_from_entry'](youtube_entry('12345678901', title='Another song ✨'))]
        e['remember_tracks'](tracks)
        e['cache_set_many'].assert_called_once()
        batch = e['cache_set_many'].call_args.args[0]
        self.assertEqual(set(batch), {'yttrack:yt_abcdefghijk', 'yttrack:yt_12345678901'})
        self.assertEqual(tracks[1]['title'], 'Another song')

    def test_unchanged_youtube_registry_does_not_rewrite_persistent_cache(self):
        e = self.env
        track = e['youtube_track_from_entry'](youtube_entry())
        original_set_many = e['cache_set_many']
        e['cache_set_many'] = Mock(wraps=original_set_many)
        e['remember_tracks']([track])
        e['remember_tracks']([track])
        self.assertEqual(e['cache_set_many'].call_count, 1)
        updated = dict(track, title='Updated title')
        e['remember_tracks']([updated])
        self.assertEqual(e['cache_set_many'].call_count, 2)

    def test_cached_track_cleanup_is_not_skipped_as_an_unchanged_write(self):
        e = self.env
        track = e['youtube_track_from_entry'](youtube_entry())
        legacy = dict(track, name='Artist 🔥 - Song', title='Song 🔥')
        key = 'yttrack:' + legacy['id']
        e['cache_set'](key, legacy)
        e['cache_set_many'] = Mock(wraps=e['cache_set_many'])
        e['remember_tracks']([legacy])
        self.assertEqual(e['cache_set_many'].call_count, 1)
        self.assertEqual(e['cache_get'](key, ttl=None)['name'], 'Artist - Song')
        self.assertEqual(e['cache_get'](key, ttl=None)['title'], 'Song')

    def setUp(self):
        self.now = 1000
        self.cache = {}
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.http = requests.Session()
        self.guest_http = requests.Session()

        def cache_get(key, ttl=None):
            item = self.cache.get(key)
            if item and (ttl is None or self.now - item[0] < ttl):
                return item[1]
            return None

        def cache_set(key, value):
            self.cache[key] = (self.now, value)

        def cache_set_many(values):
            for key, value in values.items():
                cache_set(key, value)

        self.env = {
            'InstagramMediaIE': InstagramMediaIE, 'is_instagram_post': is_instagram_post,
            'is_instagram_story': is_instagram_story,
            'is_x_url': is_x_url, 'x_format': x_format, 'x_format_sort': x_format_sort,
            'x_photo_urls': Mock(return_value=[]), 'x_video_urls': Mock(return_value=[]),
            'is_pinterest_url': is_pinterest_url,
            'pinterest_media_url': Mock(return_value=None),
            'facebook_video_url': Mock(return_value=None),
            'story_media_url': Mock(return_value=None),
            'is_facebook_post': is_facebook_post, 'is_facebook_url': is_facebook_url,
            'is_facebook_video': is_facebook_video,
            'is_threads_url': is_threads_url, 'threads_media_urls': Mock(return_value=[]),
            'is_telegram_post_url': is_telegram_post_url,
            'telegram_media_urls': Mock(return_value=[]),
            'gallery_kind': gallery_kind,
            'download_gallery_refs': Mock(side_effect=Exception('gallery-dl unavailable')),
            'GALLERY_DL_COOKIE_FILE': '',
            'download_facebook_photos': Mock(side_effect=GalleryDlError('not available')),
            'GalleryDlError': GalleryDlError,
            'music_in_post': music_in_post, 'best_track_in_post': Mock(return_value=None),
            '_x_photo_fallback': Mock(return_value=None),
            '_x_media_fallback': Mock(return_value=None),
            '_x_gallery_fallback': Mock(return_value=None),
            'x_media_entries': Mock(return_value=[]),
            '_facebook_photo_fallback': Mock(return_value=None),
            '_pinterest_photo': Mock(return_value=None),
            'rank_results': rank_results, 'relevance_score': relevance_score,
            'pin_exact_match': pin_exact_match,
            'fetch_limited': Mock(return_value=(b'video-bytes', 'video/mp4')),
            'ThreadPoolExecutor': ThreadPoolExecutor, 'PoolTimeoutError': PoolTimeoutError,
            'MEDIA_POOL': self.pool, 'ITEM_POOL': self.pool,
            'SOURCE_TIMEOUTS': {'pinterest': 45, 'x': 45, 'facebook': 60,
                                'instagram': 45, 'default': 60},
            '_bot_status': SimpleNamespace(
                add_search=Mock(), add_request=Mock(), add_track_download=Mock(),
                add_media_download=Mock(), add_error=Mock(), active_job_inc=Mock(),
                active_job_dec=Mock(), attach_log_capture=Mock(),
                get_status_snapshot=Mock(return_value={}), active_jobs=Mock(return_value={'current': 0, 'peak': 0}),
                recent_logs=Mock(return_value=[]),
            ),
            'MAX_CAROUSEL_ITEMS': 30, 're': re, 'os': os, 'shutil': shutil, 'tempfile': tempfile, 'glob': glob,
            '_probe_media_bytes': _probe_media_bytes, 'sniff_kind': sniff_kind,
            'x_media_variants': x_media_variants, 'x_video_urls': Mock(return_value=[]),
            'YTDLP_POT_PROVIDER_URL': '', 'YTDLP_POT_SCRIPT_HOME': '',
            'subprocess': subprocess, '_probe_duration': lambda path: None,
            'functools': functools, 'html': html, 'types': types, 'requests': requests,
            'hashlib': hashlib, 'parse_qsl': parse_qsl, 'quote_plus': quote_plus, 'urlparse': urlparse,
            'urljoin': urljoin,
            'contextmanager': contextmanager, 'MozillaCookieJar': MozillaCookieJar,
            'http': self.http, 'sc_guest_http': self.guest_http, 'yt_dlp': yt_dlp,
            'log': logging.getLogger('test'), 'cache_get': cache_get, 'cache_set': cache_set,
            'cache_set_many': cache_set_many,
            'SOUNDCLOUD_COOKIE': '', 'SC_COOKIES': {}, 'YTDLP_COOKIE_FILE': '', 'COBALT_API_URL': '',
            'YOUTUBE_PROXY': '', 'WARP_MANAGER': SimpleNamespace(proxy_url=lambda: None),
            '_YTDLP_PROXY_LOGGER': SimpleNamespace(debug=Mock(), warning=Mock(), error=Mock()),
            'SEARCH_LIMIT': 30, 'SEARCH_CACHE_TTL': 1800, 'SEARCH_WAIT_SECONDS': 1,
            'FIRST_COMPLETED': FIRST_COMPLETED, 'time': time,
            'SC_SEARCH_PAGES': 3, 'UNAVAILABLE_TTL': 3600, 'MAX_TRACK_SECONDS': 1200,
            'MIN_TRACK_SECONDS': 50, 'MAX_YOUTUBE_MUSIC_SECONDS': 600, 'INLINE_MAX_SECONDS': 720,
            'YOUTUBE_MUSIC_SEARCH': True,
            'MAX_UPLOAD_BYTES': 49 * 1024 * 1024, 'SC_API': 'https://api-v2.soundcloud.com',
            'SEARCH_POOL': self.pool, 'SEGMENT_POOL': self.pool, 'YOUTUBE_SEARCH_ENABLED': True, 'wait': wait,
            'TRACKS_PER_PAGE': 10, 'tracks_count': lambda n: f'{n} tracks',
            'VIDEO_EXT': {'mp4', 'webm'}, 'PHOTO_EXT': {'jpg', 'jpeg', 'png', 'webp'},
            'AUDIO_EXT': {'mp3', 'm4a', 'opus'},
            '_tracks': OrderedDict(), '_tracks_lock': threading.Lock(),
            '_inline_busy': set(), '_inline_lock': threading.Lock(), 'STORAGE_CHAT_ID': None,
            'BOT_USERNAME': 'examplebot', 't': lambda key, **kwargs: key,
            'sc_client_id': lambda refresh=False: 'client-id',
            'NON_MUSIC_RE': const_env['NON_MUSIC_RE'], 'MUSIC_HINT_RE': const_env['MUSIC_HINT_RE'],
        }
        exec(compile(module, 'app.py', 'exec'), self.env)

    def tearDown(self):
        self.pool.shutdown(wait=True, cancel_futures=True)

    def test_full_streams_original_and_opus_but_not_drm_or_previews(self):
        e = self.env
        plain = api_track(1)
        # A BLOCK flag must not discard an actually offered full unencrypted stream.
        blocked_with_stream = api_track(2, policy='BLOCK')
        original = api_track(3, policy='SNIP', original=True, snipped=True)
        opus = api_track(4, protocol='hls', preset='opus_64', mime='audio/ogg; codecs="opus"')
        encrypted = api_track(5, protocol='ctr-encrypted-hls')
        preview = api_track(6, snipped=True)
        preview_url = api_track(7, url='https://api-v2.soundcloud.com/media/preview/7')
        snip = api_track(8, policy='SNIP')
        abr = api_track(9, preset='abr_160')
        result = e['_tracks_from_collection']([plain, blocked_with_stream, original, opus,
                                               encrypted, preview, preview_url, snip, abr])
        self.assertEqual([t['id'] for t in result], ['1', '2', '3', '4'])
        self.assertTrue(e['_is_opus'](result[-1]['transcodings'][0]))
        self.assertEqual(result[2]['policy'], 'SNIP')
        self.assertTrue(result[2]['has_original'])

    def test_pagination_deduplicates_and_scopes_next_page(self):
        e = self.env
        pages = [
            {'collection': [api_track(1, protocol='cbc-encrypted-hls'), api_track(2, snipped=True)],
             'next_href': 'https://api-v2.soundcloud.com/search/tracks?offset=2&q=wrong&client_id=old'},
            {'collection': [api_track(3), api_track(3), api_track(4, preset='opus_64', mime='audio/opus')],
             'next_href': 'https://api-v2.soundcloud.com/search/tracks?offset=4'},
            {'collection': [api_track(5)], 'next_href': None},
        ]
        calls = []

        def fetch(params):
            calls.append(dict(params))
            return pages[len(calls) - 1]

        found = e['_search_pages']('my song', 3, fetch)
        self.assertEqual([t['id'] for t in found], ['3', '4', '5'])
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[1]['offset'], '2')
        self.assertEqual(calls[1]['q'], 'my song')
        self.assertNotIn('client_id', calls[1])
        self.assertEqual(calls[0]['limit'], 50)
        for bad in ('http://api-v2.soundcloud.com/search/tracks?offset=2',
                    'https://api-v2.soundcloud.com.evil.test/search/tracks?offset=2',
                    'https://api-v2.soundcloud.com@evil.test/search/tracks?offset=2',
                    'https://api-v2.soundcloud.com:444/search/tracks?offset=2',
                    'https://api-v2.soundcloud.com/users/me?offset=2'):
            self.assertIsNone(e['_soundcloud_next_params'](bad, 'my song', 50))

    def test_partial_page_failure_keeps_usable_tracks(self):
        pages = iter([{'collection': [api_track(1)],
                       'next_href': 'https://api-v2.soundcloud.com/search/tracks?offset=1'}])
        def fetch(_):
            try:
                return next(pages)
            except StopIteration:
                raise requests.Timeout()
        self.assertEqual([t['id'] for t in self.env['_search_pages']('x', 4, fetch)], ['1'])

    def test_guest_search_is_separate_and_guest_track_downloads_without_cookie(self):
        e = self.env
        e['SOUNDCLOUD_COOKIE'] = 'oauth_token=private'
        e['SC_COOKIES'] = {'oauth_token': 'private'}
        authed = e['_tracks_from_collection']([api_track(1)])
        guest = e['_tracks_from_collection']([api_track(1), api_track(2)], guest=True)
        e['_search_api'] = Mock(side_effect=[authed, guest])
        tracks = e['search_soundcloud']('song', limit=2)
        self.assertEqual([t['id'] for t in tracks], ['1', 'sg_2'])
        self.assertEqual(tracks[1]['auth_mode'], 'guest')
        self.assertTrue(e['_search_api'].call_args_list[1].kwargs['guest'])
        e['download_audio_direct'] = Mock(side_effect=RuntimeError('try extractor'))
        e['download_audio_ytdlp'] = Mock(return_value=(b'audio', 'mp3'))
        self.assertEqual(e['download_audio'](tracks[1]), (b'audio', 'mp3'))
        self.assertTrue(e['download_audio_ytdlp'].call_args.kwargs['guest'])

    def test_guest_and_account_ids_are_distinct_and_restore_as_guest(self):
        e = self.env
        authenticated = e['_tracks_from_collection']([api_track(9)])[0]
        guest = e['_tracks_from_collection']([api_track(9)], guest=True)[0]
        e['remember_tracks']([authenticated, guest])
        self.assertEqual(e['get_track']('9')['id'], '9')
        self.assertEqual(e['get_track']('sg_9')['auth_mode'], 'guest')
        e['_tracks'].clear()
        e['sc_get'] = Mock(return_value=api_track(9))
        restored = e['get_track']('sg_9')
        self.assertEqual(restored['id'], 'sg_9')
        self.assertEqual(e['sc_get'].call_args.args[0], 'https://api-v2.soundcloud.com/tracks/9')
        self.assertTrue(e['sc_get'].call_args.kwargs['_guest'])
        e['sc_get'].return_value = {'collection': [api_track(10)]}
        related = e['related_tracks']('sg_9')
        self.assertEqual(related[0]['id'], 'sg_10')
        self.assertTrue(e['sc_get'].call_args.kwargs['_guest'])
        self.assertIn('/tracks/9/related', e['sc_get'].call_args.args[0])

    def test_explicit_guest_sc_get_does_not_send_oauth_or_cookies(self):
        e = self.env
        e['SC_COOKIES'] = {'oauth_token': 'private'}
        self.http.cookies.set('oauth_token', 'private', domain='.soundcloud.com', path='/', secure=True)
        response = Mock(status_code=200)
        response.json.return_value = {'ok': True}
        self.guest_http.get = Mock(return_value=response)
        self.http.get = Mock(side_effect=AssertionError('authenticated session used'))
        self.assertEqual(e['sc_get']('https://api-v2.soundcloud.com/search', _guest=True), {'ok': True})
        self.assertEqual(self.guest_http.get.call_args.kwargs['headers'], {})
        self.assertEqual(len(self.guest_http.cookies), 0)

    def test_guest_direct_stream_and_segments_never_use_the_login_session(self):
        e = self.env
        track = e['_tracks_from_collection']([api_track(1, protocol='hls')], guest=True)[0]
        e['sc_get'] = Mock(return_value={'url': 'https://soundcloud.com/guest/playlist.m3u8'})
        self.http.get = Mock(side_effect=AssertionError('authenticated session used'))
        response = Mock(text='#EXTM3U\nsegment1.mp3\nsegment2.mp3')
        self.guest_http.get = Mock(return_value=response)
        e['fetch_bytes'] = Mock(side_effect=lambda url, guest=False: (url + str(guest)).encode())
        e['clean_mp3_segment'] = lambda data: data
        data, ext = e['download_audio_direct'](track)
        self.assertEqual(ext, 'mp3')
        self.assertIn(b'segment1.mp3True', data)
        self.assertIn(b'segment2.mp3True', data)
        self.assertTrue(e['sc_get'].call_args.kwargs['_guest'])
        self.assertEqual(e['fetch_bytes'].call_count, 2)
        self.assertTrue(all(call.kwargs['guest'] for call in e['fetch_bytes'].call_args_list))

    def test_yt_dlp_soundcloud_search_uses_account_headers(self):
        e = self.env
        e['SC_COOKIES'] = {'oauth_token': 'secret'}
        self.http.cookies.set('oauth_token', 'secret', domain='.soundcloud.com', path='/', secure=True)
        ie = Mock()
        ie._HEADERS = {'Authorization': 'OAuth secret'}
        ie._call_api.return_value = {'collection': [api_track(1)]}
        ydl = Mock()
        ydl.__enter__ = Mock(return_value=ydl)
        ydl.__exit__ = Mock(return_value=False)
        ydl.get_info_extractor.return_value = ie
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=lambda opts: ydl)
        self.assertEqual([t['id'] for t in e['_search_ytdlp']('song', 1)], ['1'])
        args, kwargs = ie._call_api.call_args
        self.assertEqual(args[0], 'https://api-v2.soundcloud.com/search/tracks')
        self.assertEqual(kwargs['headers'], {'Authorization': 'OAuth secret'})

    def test_unavailable_cache_is_bounded_and_account_scoped(self):
        e = self.env
        track = e['track_from_api'](api_track(1))
        e['mark_protected'](track)
        self.assertFalse(e['is_downloadable'](track))
        e['SOUNDCLOUD_COOKIE'] = 'oauth_token=new'
        e['SC_COOKIES'] = {'oauth_token': 'new'}
        self.assertTrue(e['is_downloadable'](track))
        e['mark_protected'](track)
        self.assertFalse(e['is_downloadable'](track))
        guest = {**track, 'auth_mode': 'guest'}
        self.assertFalse(e['is_downloadable'](guest))  # old guest marker, not new account marker
        self.now += 3601
        self.assertTrue(e['is_downloadable'](track))
        self.assertTrue(e['is_downloadable'](guest))

    def test_youtube_unavailable_scope_changes_when_cookie_file_changes(self):
        e = self.env
        track = e['youtube_track_from_entry'](youtube_entry())
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, 'cookies.txt')
            path.write_text('old-cookie')
            e['YTDLP_COOKIE_FILE'] = str(path)
            e['mark_protected'](track)
            self.assertFalse(e['is_downloadable'](track))
            path.write_text('new-cookie-with-different-size')
            self.assertTrue(e['is_downloadable'](track))

    def test_cookie_files_are_private_copies_and_domains_are_separate(self):
        e = self.env
        e['SC_COOKIES'] = {'oauth_token': 'soundcloud-secret'}
        self.http.cookies.set('oauth_token', 'soundcloud-secret', domain='.soundcloud.com', path='/', secure=True)
        with tempfile.TemporaryDirectory() as d:
            original = Path(d, 'cookies.txt')
            original.write_text('# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tyt-secret\n')
            e['YTDLP_COOKIE_FILE'] = str(original)
            before = original.read_text()
            with e['ytdlp_options_for_url']('https://www.youtube.com/watch?v=abcdefghijk', {}) as opts:
                yt_path = Path(opts['cookiefile'])
                self.assertNotEqual(yt_path, original)
                self.assertEqual(yt_path.stat().st_mode & 0o777, 0o600)
                self.assertNotIn('soundcloud-secret', yt_path.read_text())
                yt_path.write_text('yt-dlp updated copy')
            self.assertFalse(yt_path.exists())
            self.assertEqual(original.read_text(), before)
            with e['ytdlp_options_for_url']('https://api-v2.soundcloud.com/tracks/1', {}) as opts:
                sc_path = Path(opts['cookiefile'])
                jar = MozillaCookieJar(str(sc_path)); jar.load(ignore_discard=True, ignore_expires=True)
                self.assertEqual([(c.name, c.domain) for c in jar], [('oauth_token', '.soundcloud.com')])
            self.assertFalse(sc_path.exists())
            with e['ytdlp_options_for_url']('https://soundcloud.com/a/b', {'x': 1}, guest=True) as opts:
                self.assertEqual(opts, {'x': 1})
            with e['ytdlp_options_for_url']('https://soundcloud.com.evil.test/', {}) as opts:
                self.assertNotIn('soundcloud-secret', Path(opts['cookiefile']).read_text())

    def test_inline_youtube_cookie_secret_uses_a_private_temporary_jar(self):
        e = self.env
        # Many browser exports contain only rows, without the Netscape magic header.
        raw = '.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tinline-secret'
        e['YTDLP_COOKIE_FILE'] = raw
        scope = e['youtube_cookie_scope']()
        self.assertNotIn('inline-secret', scope)
        with e['ytdlp_options_for_url']('https://www.youtube.com/watch?v=abcdefghijk', {}) as opts:
            path = Path(opts['cookiefile'])
            self.assertEqual(path.read_text(), '# Netscape HTTP Cookie File\n' + raw + '\n')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            jar = MozillaCookieJar(str(path))
            jar.load(ignore_discard=True, ignore_expires=True)
            self.assertEqual([(c.name, c.value, c.domain) for c in jar],
                             [('SID', 'inline-secret', '.youtube.com')])
        self.assertFalse(path.exists())
        e['YTDLP_COOKIE_FILE'] = raw.replace('inline-secret', 'new-secret')
        self.assertNotEqual(e['youtube_cookie_scope'](), scope)

    def test_missing_cookie_path_does_not_leak_into_a_download_traceback(self):
        e = self.env
        e['YTDLP_COOKIE_FILE'] = '/definitely/missing/cookies.txt'
        with self.assertRaisesRegex(ValueError, 'download failed') as caught:
            with e['ytdlp_options_for_url']('https://www.youtube.com/watch?v=abcdefghijk', {}) as opts:
                self.assertNotIn('cookiefile', opts)
                raise ValueError('download failed')
        self.assertIsNone(caught.exception.__context__)

    def test_youtube_search_metadata_filter_and_cache(self):
        e = self.env
        entries = [youtube_entry(), youtube_entry(), youtube_entry('12345678901', duration=1500),
                   youtube_entry('23456789012', is_live=True), youtube_entry('34567890123', availability='private'),
                   youtube_entry('not-an-id'), youtube_entry('45678901234', duration=None),
                   youtube_entry('56789012345', title='Another song')]
        extractor = Mock()
        extractor.__enter__ = Mock(return_value=extractor)
        extractor.__exit__ = Mock(return_value=False)
        extractor.extract_info.return_value = {'entries': entries}
        ydl_factory = Mock(return_value=extractor)
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=ydl_factory)
        tracks = e['_search_youtube']('artist song', 5)
        self.assertEqual([t['id'] for t in tracks], ['yt_abcdefghijk', 'yt_56789012345'])
        self.assertEqual(tracks[0]['url'], 'https://www.youtube.com/watch?v=abcdefghijk')
        self.assertEqual((tracks[0]['artist'], tracks[0]['title']), ('Artist', 'Song'))
        self.assertTrue(any(key.startswith('ytsearch6:') for key in self.cache))
        self.assertEqual(ydl_factory.call_args.args[0]['extract_flat'], 'in_playlist')
        self.assertEqual(ydl_factory.call_args.args[0]['retries'], 0)
        # music.youtube.com and ytsearch run in parallel — each query is issued
        # exactly once through its own YoutubeDL instance.
        self.assertEqual(ydl_factory.call_count, 2)
        urls = [call.args[0] for call in extractor.extract_info.call_args_list]
        self.assertTrue(any(u.startswith('ytsearch') for u in urls), urls)
        self.assertTrue(all(call.kwargs['process'] is False for call in extractor.extract_info.call_args_list))
        self.assertEqual(e['_search_youtube']('artist song', 5), tracks)
        self.assertEqual(ydl_factory.call_count, 2)  # second call is a cache hit

    def test_youtube_search_uses_a_small_metadata_overfetch_buffer(self):
        e = self.env
        extractor = Mock()
        extractor.__enter__ = Mock(return_value=extractor)
        extractor.__exit__ = Mock(return_value=False)
        extractor.extract_info.return_value = {'entries': [youtube_entry()]}
        ydl_factory = Mock(return_value=extractor)
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=ydl_factory)
        e['_search_youtube']('artist song', 30)
        self.assertEqual(ydl_factory.call_args.args[0]['playlistend'], 35)
        urls = [call.args[0] for call in extractor.extract_info.call_args_list]
        self.assertTrue(any(u.startswith('ytsearch35:') for u in urls), urls)

    def test_youtube_search_stops_flat_generator_after_enough_tracks(self):
        e = self.env
        consumed = []
        def entries():
            for video_id in ('abcdefghijk', '12345678901', '23456789012'):
                consumed.append(video_id)
                yield youtube_entry(video_id)
        extractor = Mock()
        extractor.__enter__ = Mock(return_value=extractor)
        extractor.__exit__ = Mock(return_value=False)
        # Each parallel query gets its own lazy generator (yt-dlp generators
        # are single-use and must not be shared across threads).
        extractor.extract_info.side_effect = lambda *a, **k: {'entries': entries()}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=Mock(return_value=extractor))
        tracks = e['_search_youtube']('artist song', 1)
        self.assertEqual([track['id'] for track in tracks], ['yt_abcdefghijk'])
        # one entry consumed per query, then the generator is closed
        self.assertEqual(consumed, ['abcdefghijk', 'abcdefghijk'])
        self.assertTrue(all(call.kwargs['process'] is False for call in extractor.extract_info.call_args_list))

    def test_merge_and_provider_failure_do_not_hide_other_results(self):
        e = self.env
        # Provider merge keeps both catalogs: the interleaved SoundCloud /
        # YouTube order with the exact YouTube match ('Song' for query
        # 'song') pinned into the top-3 by pin_exact_match. Ranking itself
        # is covered by test_ranking.py.
        e['rank_results'] = lambda query, tracks, **kwargs: tracks
        sc = e['_tracks_from_collection']([api_track(1), api_track(2), api_track(3)])
        yt = [e['youtube_track_from_entry'](youtube_entry()),
              e['youtube_track_from_entry'](youtube_entry('12345678901'))]
        e['search_soundcloud'] = Mock(return_value=sc)
        e['_search_youtube'] = Mock(return_value=yt)
        found = e['search_tracks']('song', limit=5)
        self.assertEqual([t['id'] for t in found], ['1', '2', 'yt_abcdefghijk', '3', 'yt_12345678901'])
        # every scenario below uses a different provider mix — drop the merged
        # search cache so each sub-case really re-runs the providers
        self.cache.clear()
        e['search_soundcloud'] = Mock(side_effect=RuntimeError('offline'))
        self.assertEqual([t['id'] for t in e['search_tracks']('song')], ['yt_abcdefghijk', 'yt_12345678901'])
        self.cache.clear()
        e['search_soundcloud'] = Mock(return_value=sc)
        e['_search_youtube'] = Mock(side_effect=RuntimeError('offline'))
        self.assertEqual([t['id'] for t in e['search_tracks']('song')], ['1', '2', '3'])
        self.cache.clear()
        e['search_soundcloud'] = Mock(side_effect=RuntimeError('offline'))
        with self.assertRaises(RuntimeError):
            e['search_tracks']('song')

    def test_slow_soundcloud_is_bounded_by_the_search_deadline(self):
        e = self.env
        track = e['youtube_track_from_entry'](youtube_entry())
        release = threading.Event()
        e['SEARCH_WAIT_SECONDS'] = 1
        def slow_soundcloud(*args):
            release.wait(2)
            return []
        e['search_soundcloud'] = slow_soundcloud
        e['_search_youtube'] = Mock(return_value=[track])
        started = time.monotonic()
        try:
            # The still-running SoundCloud provider is waited for up to the
            # deadline (it used to be dropped after a 0.5 s grace, which is
            # why only YouTube results ever showed up) — and a slow peer
            # never delays the answer past SEARCH_WAIT_SECONDS.
            self.assertEqual(e['search_tracks']('song'), [track])
            elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, 0.9)
            self.assertLess(elapsed, 1.6)
        finally:
            release.set()

    def test_fast_soundcloud_does_not_drop_delayed_youtube_results(self):
        e = self.env
        e['rank_results'] = lambda query, tracks, **kwargs: tracks  # assert the provider merge
        soundcloud = e['_tracks_from_collection']([api_track(1)])[0]
        youtube = e['youtube_track_from_entry'](youtube_entry())
        e['SEARCH_WAIT_SECONDS'] = 1
        e['search_soundcloud'] = Mock(return_value=[soundcloud])
        def delayed_youtube(*args):
            time.sleep(0.05)
            return [youtube]
        e['_search_youtube'] = delayed_youtube
        found = e['search_tracks']('song', limit=5)
        self.assertEqual([track['id'] for track in found], ['1', 'yt_abcdefghijk'])

    def test_results_are_mixed_with_soundcloud_preferred_for_the_same_song(self):
        e = self.env
        # The same song on both providers → the SoundCloud copy leads and
        # the YouTube copy follows right after (mixed list, no provider
        # blocks); the closest SoundCloud match is next, and a clearly
        # better YouTube match would still outrank a weaker SoundCloud one.
        sc = e['_tracks_from_collection']([api_track(1), api_track(2)])
        yt = [e['youtube_track_from_entry'](youtube_entry(title='Artist - Song 1'))]
        e['search_soundcloud'] = Mock(return_value=sc)
        e['_search_youtube'] = Mock(return_value=yt)
        found = e['search_tracks']('artist song 1', limit=6)
        self.assertEqual([t['id'] for t in found], ['1', 'yt_abcdefghijk', '2'])
        self.assertEqual([t['source'] for t in found],
                         ['soundcloud', 'youtube', 'soundcloud'])
        # No SoundCloud results at all → YouTube simply leads.
        self.cache.clear()
        e['search_soundcloud'] = Mock(return_value=[])
        found = e['search_tracks']('artist song 1', limit=6)
        self.assertEqual([t['id'] for t in found], ['yt_abcdefghijk'])

    def test_empty_partial_search_reports_failure_instead_of_no_matches(self):
        e = self.env
        e['search_soundcloud'] = Mock(return_value=[])
        e['_search_youtube'] = Mock(side_effect=RuntimeError('offline'))
        with self.assertRaises(RuntimeError):
            e['search_tracks']('song')
        e['_search_youtube'] = Mock(return_value=[])
        self.assertEqual(e['search_tracks']('song'), [])

    def test_youtube_track_can_be_restored_for_inline_after_restart(self):
        e = self.env
        track = e['youtube_track_from_entry'](youtube_entry())
        e['remember_tracks']([track])
        e['_tracks'].clear()
        self.assertEqual(e['get_track']('yt_abcdefghijk'), track)
        self.assertLess(len('il:' + track['id']), 64)
        self.assertLess(len('sim_' + track['id']), 64)

    def test_youtube_label_is_visible_and_similar_excludes_itself(self):
        e = self.env
        sc = e['_tracks_from_collection']([api_track(1)])[0]
        yt = e['youtube_track_from_entry'](youtube_entry())
        text, keyboard = e['results_page']([sc, yt], 1, 'Results')
        self.assertEqual(text.count('<i>YouTube</i>'), 1)
        self.assertEqual([button.callback_data for button in keyboard.keyboard[0]], ['dl:0', 'dl:1'])
        e['remember_tracks']([yt])
        e['search_tracks'] = Mock(return_value=[yt, sc])
        self.assertEqual(e['related_tracks'](yt['id']), [sc])
        self.assertEqual(e['search_tracks'].call_args.args[0], 'Artist')

    def test_inline_protection_is_cached_without_hiding_it_forever(self):
        e = self.env
        track = e['youtube_track_from_entry'](youtube_entry())
        e['get_track'] = Mock(return_value=track)
        e['file_id_for_inline'] = Mock(side_effect=e['ProtectedTrackError']('DRM'))
        e['bot'] = Mock()
        e['fill_inline_message'](track['id'], 'inline-message', 123)
        self.assertFalse(e['is_downloadable'](track))
        e['bot'].edit_message_text.assert_called_once_with('inline_protected', inline_message_id='inline-message')
        self.assertEqual(e['_inline_busy'], set())
        self.now += 3601
        self.assertTrue(e['is_downloadable'](track))

    def test_audio_routing_opus_original_youtube_and_protection(self):
        e = self.env
        opus = e['track_from_api'](api_track(1, protocol='hls', preset='opus_64', mime='audio/opus'))
        e['download_audio_direct'] = Mock(side_effect=AssertionError('opus should use yt-dlp'))
        e['download_audio_ytdlp'] = Mock(return_value=(b'mp3', 'mp3'))
        self.assertEqual(e['download_audio'](opus), (b'mp3', 'mp3'))
        self.assertEqual(e['download_audio_ytdlp'].call_args.kwargs['source'], 'soundcloud')
        e['download_audio_direct'].assert_not_called()
        original = e['track_from_api'](api_track(2, policy='SNIP', original=True, snipped=True))
        e['download_audio'](original)
        self.assertTrue(e['download_audio_ytdlp'].call_args.kwargs['original_only'])
        youtube = e['youtube_track_from_entry'](youtube_entry())
        e['download_audio'](youtube)
        self.assertEqual(e['download_audio_ytdlp'].call_args.kwargs['source'], 'youtube')
        e['download_audio_ytdlp'].side_effect = yt_dlp.utils.DownloadError('This video is DRM protected')
        with self.assertRaises(e['ProtectedTrackError']):
            e['download_audio'](youtube)
        e['download_audio_ytdlp'].side_effect = yt_dlp.utils.DownloadError('HTTP Error 503: Service Unavailable')
        with self.assertRaises(yt_dlp.utils.DownloadError):
            e['download_audio'](youtube)
        format_error = yt_dlp.utils.DownloadError('Requested format is not available')
        e['download_audio_ytdlp'].side_effect = format_error
        with self.assertRaises(yt_dlp.utils.DownloadError) as caught:
            e['download_audio'](youtube)
        self.assertIs(caught.exception, format_error)
        self.assertIsNone(e['_availability_reason'](format_error))

    def test_youtube_can_use_configured_cobalt_when_extractor_fails(self):
        e = self.env
        track = e['youtube_track_from_entry'](youtube_entry())
        e['COBALT_API_URL'] = 'https://cobalt.example/'
        e['download_audio_ytdlp'] = Mock(side_effect=yt_dlp.utils.DownloadError('Sign in to confirm'))
        e['_audio_cobalt'] = Mock(return_value=b'cobalt mp3')
        self.assertEqual(e['download_audio'](track), (b'cobalt mp3', 'mp3'))
        e['_audio_cobalt'].assert_called_once_with(track['url'])
        e['download_audio_ytdlp'].side_effect = yt_dlp.utils.DownloadError('This video is DRM protected')
        e['_audio_cobalt'].side_effect = RuntimeError('also unavailable')
        with self.assertRaises(e['ProtectedTrackError']):
            e['download_audio'](track)
        region = yt_dlp.utils.DownloadError('not available in your country')
        e['download_audio_ytdlp'].side_effect = region
        with self.assertRaises(yt_dlp.utils.DownloadError) as caught:
            e['download_audio'](track)
        self.assertIs(caught.exception, region)  # unknown cobalt failure must not hide the track
        e['_audio_cobalt'].side_effect = e['MediaError']('err_region')
        with self.assertRaises(e['ProtectedTrackError']):
            e['download_audio'](track)

    def test_cobalt_audio_supports_redirect_and_picker_without_changing_media_behavior(self):
        e = self.env
        e['cobalt_request'] = Mock(return_value={'status': 'redirect', 'url': 'https://cdn.test/audio'})
        e['fetch_limited'] = Mock(return_value=(b'mp3', 'audio/mpeg'))
        self.assertEqual(e['_audio_cobalt']('https://youtube.com/watch?v=abcdefghijk'), b'mp3')
        self.assertEqual(e['cobalt_request'].call_args.kwargs['downloadMode'], 'audio')
        self.assertEqual(e['cobalt_request'].call_args.kwargs['audioBitrate'], '256')
        self.assertTrue(e['cobalt_request'].call_args.kwargs['alwaysProxy'])
        e['cobalt_request'].return_value = {'status': 'picker', 'audio': 'https://cdn.test/slide-audio'}
        self.assertEqual(e['_audio_cobalt']('https://video.test/post'), b'mp3')
        self.assertNotIn('alwaysProxy', e['cobalt_request'].call_args.kwargs)
        self.assertEqual(e['fetch_limited'].call_args.args[0], 'https://cdn.test/slide-audio')
        e['cobalt_request'].return_value = {'status': 'picker'}
        with self.assertRaises(e['MediaError']):
            e['_audio_cobalt']('https://video.test/post')

    def test_ytdlp_download_never_selects_soundcloud_preview_and_converts_opus(self):
        e = self.env
        recorded = {}
        class FakeYoutubeDL:
            def __init__(self, options):
                recorded.update(options)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, url, download=True):
                Path(recorded['outtmpl'].replace('%(ext)s', 'opus')).write_bytes(b'opus')
                return {'id': '1'}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        e['to_mp3'] = Mock(return_value=b'converted')
        data, ext = e['download_audio_ytdlp']('https://soundcloud.com/a/b')
        self.assertEqual((data, ext), (b'converted', 'mp3'))
        e['to_mp3'].assert_called_once_with(b'opus')
        self.assertNotIn('concurrent_fragment_downloads', recorded)
        self.assertNotIn('http_chunk_size', recorded)
        selector = yt_dlp.YoutubeDL({'quiet': True}).build_format_selector(recorded['format'])
        preview = {'format_id': 'hls_mp3_128k_preview', 'ext': 'mp3', 'vcodec': 'none', 'acodec': 'mp3'}
        context = {'formats': [preview], 'incomplete_formats': False, 'has_merged_format': False}
        self.assertEqual(list(selector(context)), [])
        full = {**preview, 'format_id': 'hls_mp3_128k'}
        context['formats'] = [preview, full]
        self.assertEqual(list(selector(context))[0]['format_id'], 'hls_mp3_128k')

    def test_youtube_audio_selector_falls_back_to_combined_format(self):
        e = self.env
        recorded = {}
        class FakeYoutubeDL:
            def __init__(self, options):
                recorded.update(options)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, url, download=True):
                Path(recorded['outtmpl'].replace('%(ext)s', 'm4a')).write_bytes(b'audio')
                return {'id': 'abcdefghijk'}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        data, ext = e['download_audio_ytdlp']('https://youtu.be/abcdefghijk', source='youtube')
        self.assertEqual((data, ext), (b'audio', 'm4a'))
        selector = yt_dlp.YoutubeDL({'quiet': True}).build_format_selector(recorded['format'])
        combined = {'format_id': '18', 'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'mp4a'}
        context = {'formats': [combined], 'incomplete_formats': False, 'has_merged_format': False}
        self.assertEqual(list(selector(context))[0]['format_id'], '18')

    def test_truncated_youtube_audio_is_detected_and_retried(self):
        e = self.env
        calls = []

        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                calls.append(url)
                Path(self.options['outtmpl'].replace('%(ext)s', 'm4a')).write_bytes(b'x' * 90000)
                return {'id': 'abcdefghijk', 'duration': 211, 'filesize': 100000}

        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        # first attempt probes as 10s of 211s -> truncated -> one retry; then full
        e['_probe_duration'] = Mock(side_effect=[10, 211])
        data, ext = e['download_audio_ytdlp']('https://youtu.be/abcdefghijk', source='youtube')
        self.assertEqual((data, ext), (b'x' * 90000, 'm4a'))
        self.assertEqual(len(calls), 2)

    def test_youtube_audio_opts_use_parallel_fragments(self):
        e = self.env
        seen_opts = []

        class FakeYoutubeDL:
            def __init__(self, options):
                seen_opts.append(dict(options))
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                Path(self.options['outtmpl'].replace('%(ext)s', 'm4a')).write_bytes(b'audio')
                return {'id': 'abcdefghijk'}

        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        e['download_audio_ytdlp']('https://youtu.be/abcdefghijk', source='youtube')
        yt_opts = seen_opts[-1]
        self.assertEqual(yt_opts['concurrent_fragment_downloads'], 8)
        self.assertEqual(yt_opts['http_chunk_size'], 4 * 1024 * 1024)
        self.assertTrue(yt_opts['hls_prefer_native'])
        self.assertGreaterEqual(yt_opts['fragment_retries'], 5)
        self.assertGreaterEqual(yt_opts['socket_timeout'], 20)
        # ...but SoundCloud downloads keep the plain progressive path
        e['download_audio_ytdlp']('https://soundcloud.com/a/b')
        self.assertNotIn('concurrent_fragment_downloads', seen_opts[-1])

    def test_permanent_audio_errors_are_not_retried(self):
        e = self.env
        calls = []

        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                calls.append(url)
                raise yt_dlp.utils.DownloadError('This video is DRM protected')

        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        with self.assertRaises(yt_dlp.utils.DownloadError):
            e['download_audio_ytdlp']('https://youtu.be/abcdefghijk', source='youtube')
        self.assertEqual(len(calls), 1)  # DRM: no pointless retry

    def test_transient_audio_failure_is_retried_once(self):
        e = self.env
        calls = []

        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                calls.append(url)
                if len(calls) == 1:
                    raise yt_dlp.utils.DownloadError('HTTP Error 503: Service Unavailable')
                Path(self.options['outtmpl'].replace('%(ext)s', 'm4a')).write_bytes(b'ok')
                return {'id': 'abcdefghijk'}

        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        self.assertEqual(e['download_audio_ytdlp']('https://youtu.be/abcdefghijk', source='youtube'),
                         (b'ok', 'm4a'))
        self.assertEqual(len(calls), 2)

    def test_fetch_segment_retries_a_stalled_segment(self):
        e = self.env
        e['fetch_bytes'] = Mock(side_effect=[requests.Timeout('stalled'), b'segment'])
        self.assertEqual(e['_fetch_segment']('https://cdn/seg1.mp3'), b'segment')
        self.assertEqual(e['fetch_bytes'].call_count, 2)

    def test_direct_soundcloud_download_detects_truncation(self):
        e = self.env
        track = e['_tracks_from_collection']([api_track(1, protocol='progressive')])[0]
        e['sc_get'] = Mock(return_value={'url': 'https://cdn.soundcloud.com/stream.mp3'})
        e['fetch_bytes'] = Mock(return_value=b'partial-audio')
        e['_probe_bytes_duration'] = Mock(return_value=10)  # track is 210 s
        with self.assertRaises(RuntimeError) as caught:
            e['download_audio_direct'](track)
        self.assertIn('truncated', str(caught.exception))
        e['_probe_bytes_duration'] = Mock(return_value=210)
        self.assertEqual(e['download_audio_direct'](track), (b'partial-audio', 'mp3'))

    def test_soundcloud_link_fallback_uses_the_sc_cookie_and_rejects_previews(self):
        e = self.env
        e['SC_COOKIES'] = {'oauth_token': 'soundcloud-secret'}
        self.http.cookies.set('oauth_token', 'soundcloud-secret', domain='.soundcloud.com', path='/', secure=True)
        e['_pinterest_photo'] = Mock(return_value=None)
        seen = {}
        class FakeYoutubeDL:
            def __init__(self, options):
                seen.update(options)
                seen['cookie_contents'] = Path(options['cookiefile']).read_text()
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, url, download=True):
                path = seen['outtmpl'].replace('%(autonumber)03d', '001').replace('%(ext)s', 'mp3')
                Path(path).write_bytes(b'song')
                return {'title': 'Song'}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        result = e['_media_ytdlp']('https://soundcloud.com/artist/song')
        self.assertEqual(result['items'][0]['kind'], 'audio')
        self.assertEqual(result['items'][0]['data'], b'song')
        self.assertIn('format_id!*="preview"', seen['format'])
        self.assertIn('soundcloud-secret', seen['cookie_contents'])
        self.assertFalse(Path(seen['cookiefile']).exists())

    def test_youtube_proxy_is_scoped_and_does_not_leak_credentials_into_cache(self):
        e = self.env
        e['YOUTUBE_PROXY'] = 'socks5h://user:secret@127.0.0.1:1080'
        track = e['youtube_track_from_entry'](youtube_entry())
        e['mark_protected'](track)
        key = e['unavailable_key'](track)
        self.assertNotIn('secret', key)
        self.assertFalse(e['is_downloadable'](track))
        e['YOUTUBE_PROXY'] = ''
        self.assertTrue(e['is_downloadable'](track))
        self.assertTrue(e['is_youtube_url']('https://music.youtube.com/watch?v=abcdefghijk'))
        self.assertTrue(e['is_youtube_url']('https://youtu.be/abcdefghijk'))
        self.assertFalse(e['is_youtube_url']('https://youtube.com.attacker.test/'))
        self.assertFalse(e['is_youtube_url']('https://youtube.com@attacker.test/'))
        e['WARP_MANAGER'] = SimpleNamespace(proxy_url=Mock(return_value='socks5h://127.0.0.1:1080'))
        attempt = Mock(return_value='ok')
        self.assertEqual(e['_with_youtube_proxy']('https://soundcloud.com/a/b', attempt), 'ok')
        attempt.assert_called_once_with(None)
        e['WARP_MANAGER'].proxy_url.assert_not_called()

    def test_youtube_search_retries_direct_when_proxy_fails(self):
        e = self.env
        e['YOUTUBE_PROXY'] = 'socks5h://127.0.0.1:1080'
        seen = []
        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options
                seen.append(options.copy())
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, query, download=False, process=True):
                if self.options.get('proxy'):
                    raise yt_dlp.utils.DownloadError('Proxy error')
                return {'entries': [youtube_entry()]}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        tracks = e['_search_youtube']('artist song', 5)
        self.assertEqual(tracks[0]['id'], 'yt_abcdefghijk')
        # Both queries run in parallel on the proxy route (both fail), then both
        # retry direct — two YoutubeDL instances per route.
        proxied = [opts for opts in seen if opts.get('proxy')]
        direct = [opts for opts in seen if not opts.get('proxy')]
        self.assertEqual(len(proxied), 2)
        self.assertEqual(len(direct), 2)
        self.assertTrue(all(opts['socket_timeout'] == 4 for opts in proxied))
        self.assertTrue(all(opts['logger'] is e['_YTDLP_PROXY_LOGGER'] for opts in proxied))
        self.assertTrue(all('logger' not in opts for opts in direct))
        self.assertEqual(e['_search_youtube']('artist song', 5), tracks)
        self.assertEqual(len(seen), 4)  # cached on the same route
        e['YOUTUBE_PROXY'] = ''
        e['_search_youtube']('artist song', 5)
        # changing routes invalidates the search cache — no proxy on the new route
        self.assertTrue(all('proxy' not in opts for opts in seen[-2:]))

    def test_youtube_download_fallback_starts_fresh_and_prefers_native_hls(self):
        e = self.env
        e['YOUTUBE_PROXY'] = 'socks5h://127.0.0.1:1080'
        seen = []
        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options
                seen.append(options.copy())
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, url, download=True):
                path = Path(self.options['outtmpl'].replace('%(ext)s', 'm4a'))
                if self.options.get('proxy'):
                    path.write_bytes(b'partial from proxy')
                    raise yt_dlp.utils.DownloadError('HTTP Error 403')
                self_test.assertFalse(Path(seen[0]['outtmpl'].replace('%(ext)s', 'm4a')).exists())
                path.write_bytes(b'complete direct audio')
                return {'id': 'abcdefghijk'}
        self_test = self
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        result = e['download_audio_ytdlp']('https://youtu.be/abcdefghijk', source='youtube')
        self.assertEqual(result, (b'complete direct audio', 'm4a'))
        self.assertEqual([opt['proxy'] for opt in seen], ['socks5h://127.0.0.1:1080', ''])
        self.assertTrue(seen[0]['hls_prefer_native'])
        self.assertNotEqual(Path(seen[0]['outtmpl']).parent, Path(seen[1]['outtmpl']).parent)

    def test_youtube_link_audio_and_video_use_proxy_but_soundcloud_does_not(self):
        e = self.env
        e['YOUTUBE_PROXY'] = 'socks5h://127.0.0.1:1080'
        e['_pinterest_photo'] = Mock(return_value=None)
        seen = []
        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options
                seen.append(options.copy())
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, url, download=True):
                path = self.options['outtmpl'].replace('%(autonumber)03d', '001').replace('%(ext)s', 'mp3')
                Path(path).write_bytes(b'song')
                return {'title': 'Song'}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        self.assertEqual(e['download_media_audio']('https://youtu.be/abcdefghijk'), b'song')
        self.assertEqual(e['_media_ytdlp']('https://www.youtube.com/watch?v=abcdefghijk')['items'][0]['data'], b'song')
        self.assertEqual([opts['proxy'] for opts in seen], [e['YOUTUBE_PROXY'], e['YOUTUBE_PROXY']])
        self.assertTrue(all(opts['hls_prefer_native'] for opts in seen))
        # Link audio uses the legacy downloader; video retains parallel fragments.
        self.assertNotIn('concurrent_fragment_downloads', seen[0])
        self.assertNotIn('http_chunk_size', seen[0])
        self.assertEqual(seen[1]['concurrent_fragment_downloads'], 8)
        self.assertEqual(seen[1]['http_chunk_size'], 4 * 1024 * 1024)
        e['download_audio_ytdlp']('https://soundcloud.com/a/b')
        self.assertNotIn('proxy', seen[-1])

    def test_youtube_link_fallback_retries_missing_files_but_not_large_files(self):
        e = self.env
        e['YOUTUBE_PROXY'] = 'socks5h://127.0.0.1:1080'
        e['_pinterest_photo'] = Mock(return_value=None)
        seen = []
        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options
                seen.append(options.copy())
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, url, download=True):
                path = self.options['outtmpl'].replace('%(autonumber)03d', '001').replace('%(ext)s', 'mp3')
                if self.options.get('proxy'):
                    Path(path + '.ytdl').write_bytes(b'incomplete sidecar')
                    return {}
                Path(path).write_bytes(b'complete')
                return {'title': 'Song'}
        e['yt_dlp'] = SimpleNamespace(YoutubeDL=FakeYoutubeDL, utils=yt_dlp.utils)
        url = 'https://youtu.be/abcdefghijk'
        self.assertEqual(e['download_media_audio'](url), b'complete')
        self.assertEqual([o['proxy'] for o in seen], [e['YOUTUBE_PROXY'], ''])
        seen.clear()
        self.assertEqual(e['_media_ytdlp'](url)['items'][0]['data'], b'complete')
        self.assertEqual([o['proxy'] for o in seen], [e['YOUTUBE_PROXY'], ''])
        def too_large(self, url, download=True):
            return {'filesize': e['MAX_UPLOAD_BYTES'] + 1}
        FakeYoutubeDL.extract_info = too_large
        seen.clear()
        with self.assertRaises(e['TooBigError']):
            e['download_media_audio'](url)
        self.assertEqual(len(seen), 1)

    def test_youtube_proxy_fallback_does_not_hide_transient_errors_or_retry_drm(self):
        e = self.env
        e['YOUTUBE_PROXY'] = 'socks5h://127.0.0.1:1080'
        url = 'https://youtu.be/abcdefghijk'
        error = yt_dlp.utils.DownloadError('proxy connection failed with secret credentials')
        attempt = Mock(side_effect=[error, yt_dlp.utils.DownloadError('not available in your country')])
        with self.assertRaises(RuntimeError) as caught:
            e['_with_youtube_proxy'](url, attempt)
        self.assertNotIn('secret', str(caught.exception))
        self.assertIsNone(e['_availability_reason'](caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)
        unexpected = Mock(side_effect=[error, ValueError('unexpected direct error')])
        with self.assertRaises(ValueError) as caught:
            e['_with_youtube_proxy'](url, unexpected)
        self.assertIsNone(caught.exception.__context__)
        drm = Mock(side_effect=yt_dlp.utils.DownloadError('DRM protected'))
        with self.assertRaises(yt_dlp.utils.DownloadError):
            e['_with_youtube_proxy'](url, drm)
        drm.assert_called_once()
        missing = Mock(side_effect=[e['MediaError']('err_download'), 'direct'])
        self.assertEqual(e['_with_youtube_proxy'](url, missing), 'direct')
        self.assertEqual(missing.call_count, 2)
        too_big = Mock(side_effect=e['TooBigError']())
        with self.assertRaises(e['TooBigError']):
            e['_with_youtube_proxy'](url, too_big)
        too_big.assert_called_once()

    def test_drm_and_region_link_errors_are_clear(self):
        e = self.env
        self.assertEqual(e['_ytdlp_error']('ERROR: This video is DRM protected').key, 'err_drm')
        self.assertEqual(e['_ytdlp_error']('This video is not available in your country').key, 'err_region')
        self.assertIsNone(e['_availability_reason']('HTTP Error 503: Service Unavailable'))
        with self.assertRaises(RuntimeError):
            e['parse_m3u8']('#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key"\nsegment.ts', 'https://example.test/')


if __name__ == '__main__':
    unittest.main()
