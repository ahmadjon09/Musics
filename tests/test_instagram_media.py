import unittest
from unittest.mock import Mock

from yt_dlp import YoutubeDL
from instagram_media import InstagramMediaIE, is_instagram_post, story_media_url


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


class StoryReelsBlockTests(unittest.TestCase):
    """Story page HTML preloads xdt_api__v1__feed__reels_media (yt-dlp#17918):
    yt-dlp's story API 500s even with cookies, the page block still works."""

    @staticmethod
    def _session(html):
        session = Mock()
        session.get.return_value = Mock(status_code=200, text=html,
                                        url="https://www.instagram.com/stories/u/111/")
        return session

    def test_video_item_picked_by_story_id_and_json_unescaped(self):
        html = (
            '<script>{"xdt_api__v1__feed__reels_media":{"reels_media":['
            '{"pk": 999, "video_versions": [{"url": "https:\\/\\/cdn\\/other.mp4"}]},'
            '{"pk": 111, "video_versions": ['
            '{"url": "https:\\/\\/cdn\\/small.mp4", "width": 480, "height": 854},'
            '{"url": "https:\\/\\/cdn\\/story.mp4?a=1\\u0026b=2", "width": 1080, "height": 1920}]}'
            ']}}</script>'
        )
        url = story_media_url("https://www.instagram.com/stories/u/111/",
                              session=self._session(html))
        self.assertEqual(url, "https://cdn/story.mp4?a=1&b=2")

    def test_photo_story_falls_back_to_largest_image_candidate(self):
        html = (
            '{"xdt_api__v1__feed__reels_media":{"reels_media":[{"pk": 111,'
            '"image_versions2": {"candidates": ['
            '{"url": "https:\\/\\/cdn\\/s.jpg", "width": 640, "height": 1136},'
            '{"url": "https:\\/\\/cdn\\/big.jpg", "width": 1080, "height": 1920}]}}]}}'
        )
        url = story_media_url("https://www.instagram.com/stories/u/111/",
                              session=self._session(html))
        self.assertEqual(url, "https://cdn/big.jpg")
