import ast
import logging
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlparse

from media_probe import sniff_kind

# Load only the downloader functions; importing app starts the bot/UI and needs GPU dependencies.
tree = ast.parse(Path('app.py').read_text())
names = {'MediaError', 'TooBigError', 'is_youtube_url', '_ext', 'strip_emojis', 'media_kind', 'media_item', '_fetch_picker_entry', '_media_cobalt', '_pinterest_photo'}
module = ast.Module(body=[n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names], type_ignores=[])
env = {'re': re, 'urlparse': urlparse, 'log': logging.getLogger('test'),
       'VIDEO_EXT': {'mp4', 'webm'}, 'PHOTO_EXT': {'jpg', 'jpeg', 'png', 'webp'},
       'AUDIO_EXT': {'mp3'}, 'PICKER_KINDS': {'photo': 'photo', 'video': 'video', 'gif': 'animation'},
       'PICKER_EXT': {'photo': 'jpg', 'video': 'mp4', 'animation': 'mp4'},
       'MAX_CAROUSEL_ITEMS': 30, 'sniff_kind': sniff_kind, 'MEDIA_POOL': ThreadPoolExecutor(max_workers=2),
       'ITEM_POOL': ThreadPoolExecutor(max_workers=2)}
exec(compile(module, 'app.py', 'exec'), env)

class MediaTests(unittest.TestCase):
    def test_cobalt_image_without_filename(self):
        env['cobalt_request'] = lambda *a, **k: {'status': 'redirect', 'url': 'https://example/image'}
        env['fetch_limited'] = lambda u: (b'image', 'image/jpeg')
        result = env['_media_cobalt']('https://example/post')
        self.assertEqual(result['items'][0]['kind'], 'photo')
        self.assertEqual(result['items'][0]['name'], 'download.jpg')
        self.assertEqual(env['media_kind']('video.mp4', 'image/jpeg'), 'photo')

    def test_youtube_cobalt_requests_a_same_egress_tunnel(self):
        env['cobalt_request'] = Mock(return_value={'status': 'tunnel', 'url': 'https://cobalt.test/tunnel'})
        env['fetch_limited'] = Mock(return_value=(b'video', 'video/mp4'))
        env['_media_cobalt']('https://youtube.com/watch?v=abcdefghijk')
        self.assertTrue(env['cobalt_request'].call_args.kwargs['alwaysProxy'])
        env['_media_cobalt']('https://example.test/video')
        self.assertNotIn('alwaysProxy', env['cobalt_request'].call_args.kwargs)

    def test_carousel_order_and_partial_failure(self):
        env['cobalt_request'] = lambda *a, **k: {'status': 'picker', 'picker': [
            {'type': 'photo', 'url': '1.jpg'}, {'type': 'photo', 'url': 'bad.jpg'},
            {'type': 'video', 'url': '3.mp4'}]}
        def fetch(url):
            if url == 'bad.jpg': raise ValueError('broken')
            return url.encode(), 'image/jpeg' if url.endswith('jpg') else 'video/mp4'
        env['fetch_limited'] = fetch
        self.assertEqual([i['kind'] for i in env['_media_cobalt']('url')['items']], ['photo', 'video'])

    def test_pinterest_image_and_video(self):
        info = {'thumbnails': [{'url': 'small.jpg', 'width': 10, 'height': 10},
                               {'url': 'large.jpg', 'width': 100, 'height': 100}]}
        ydl = Mock(); ydl.__enter__ = Mock(return_value=ydl); ydl.__exit__ = Mock(return_value=False)
        ydl.extract_info.return_value = info
        env['yt_dlp'] = SimpleNamespace(YoutubeDL=lambda opts: ydl)
        env['fetch_limited'] = lambda u: (u.encode(), 'image/jpeg')
        result = env['_pinterest_photo']('https://www.pinterest.com/pin/123/', {})
        self.assertEqual(result['items'][0]['data'], b'large.jpg')
        info['formats'] = [{'url': 'video'}]
        self.assertIsNone(env['_pinterest_photo']('https://pin.it/test', {}))
        self.assertIsNone(env['_pinterest_photo']('https://other.example/', {}))

if __name__ == '__main__': unittest.main()
