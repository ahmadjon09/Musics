import unittest
from yt_dlp import YoutubeDL
from instagram_media import InstagramMediaIE, is_instagram_post


class InstagramMediaTests(unittest.TestCase):
    def setUp(self):
        self.ydl = YoutubeDL({'quiet': True, 'skip_download': True, 'format': 'best/bestvideo'})
        self.ie = InstagramMediaIE(self.ydl)

    def tearDown(self):
        self.ydl.close()

    def photo(self, pk='123'):
        return {'pk': pk, 'media_type': 1, 'image_versions2': {'candidates': [
            {'url': 'https://cdn.example/small.jpg', 'width': 100, 'height': 100},
            {'url': 'https://cdn.example/full.jpg', 'width': 1080, 'height': 1080}]}}

    def test_single_photo_selects_original_not_small_preview(self):
        raw = self.ie._extract_product(self.photo(), get_comments=False)
        raw.update(extractor='InstagramMedia', extractor_key='InstagramMedia', webpage_url='https://www.instagram.com/p/test/')
        processed = self.ydl.process_ie_result(raw, download=False)
        self.assertEqual(processed['url'], 'https://cdn.example/full.jpg')
        self.assertEqual(processed['ext'], 'jpg')

    def test_mixed_carousel_preserves_order_and_video(self):
        video = {'pk': '124', 'media_type': 2, 'video_versions': [
            {'url': 'https://cdn.example/video.mp4', 'width': 720, 'height': 1280}]}
        raw = self.ie._extract_product({'pk': '122', 'carousel_media': [
            self.photo(), video, self.photo('125')]}, get_comments=False)
        raw.update(extractor='InstagramMedia', extractor_key='InstagramMedia', webpage_url='https://www.instagram.com/p/test/')
        processed = self.ydl.process_ie_result(raw, download=False)
        self.assertEqual([e['ext'] for e in processed['entries']], ['jpg', 'mp4', 'jpg'])

    def test_missing_video_never_becomes_thumbnail(self):
        video = self.photo()
        video['media_type'] = 2
        self.assertEqual(self.ie._extract_product_media(video)['formats'], [])

    def test_host_validation(self):
        self.assertTrue(is_instagram_post('https://www.instagram.com/p/abc/?img_index=2'))
        self.assertFalse(is_instagram_post('https://instagram.com.attacker.test/p/abc'))
        self.assertFalse(is_instagram_post('https://instagram.com@attacker.test/p/abc'))
