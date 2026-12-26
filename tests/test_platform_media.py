"""Bluesky/Tumblr/Reddit/Imgur/Mastodon (gallery-dl), Threads and public
Telegram post support (first-party scrapers)."""

import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import gallery_media
import telegram_media
import threads_media


class GalleryKindTests(unittest.TestCase):
    def test_bluesky_post(self):
        self.assertEqual(gallery_media.gallery_kind(
            "https://bsky.app/profile/alice.example/post/3lxyz"), "bluesky")
        self.assertIsNone(gallery_media.gallery_kind(
            "https://bsky.app/profile/alice.example"))

    def test_tumblr_post(self):
        self.assertEqual(gallery_media.gallery_kind(
            "https://blog.tumblr.com/post/123456/title"), "tumblr")
        self.assertEqual(gallery_media.gallery_kind(
            "https://www.tumblr.com/blog/view/myblog/123456"), "tumblr")
        self.assertIsNone(gallery_media.gallery_kind("https://www.tumblr.com/blog/myblog"))

    def test_reddit_post_and_gallery_only(self):
        self.assertEqual(gallery_media.gallery_kind(
            "https://www.reddit.com/r/pics/comments/abc/title/"), "reddit")
        self.assertEqual(gallery_media.gallery_kind(
            "https://old.reddit.com/r/pics/gallery/abc"), "reddit")
        self.assertIsNone(gallery_media.gallery_kind(
            "https://www.reddit.com/r/pics/"))
        self.assertIsNone(gallery_media.gallery_kind(
            "https://www.reddit.com/user/someone"))

    def test_imgur_album(self):
        self.assertEqual(gallery_media.gallery_kind(
            "https://imgur.com/a/abcd123"), "imgur")
        self.assertEqual(gallery_media.gallery_kind(
            "https://imgur.com/gallery/abcd123"), "imgur")
        self.assertIsNone(gallery_media.gallery_kind("https://imgur.com/user/bob"))

    def test_mastodon_instance_posts(self):
        self.assertEqual(gallery_media.gallery_kind(
            "https://mastodon.social/@alice/1122334455"), "mastodon")
        self.assertIsNone(gallery_media.gallery_kind("https://mastodon.social/@alice"))
        self.assertIsNone(gallery_media.gallery_kind("https://example.com/@alice"))

    def test_lookalike_hosts_rejected(self):
        self.assertIsNone(gallery_media.gallery_kind(
            "https://evilbsky.app/profile/a/post/1"))
        self.assertIsNone(gallery_media.gallery_kind(
            "https://bsky.app.evil.test/profile/a/post/1"))
        self.assertIsNone(gallery_media.gallery_kind("not a url"))


class GalleryDlJsonTests(unittest.TestCase):
    def _run(self, stdout, returncode=0):
        proc = SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
        with patch.object(gallery_media.subprocess, "run", return_value=proc) as run:
            refs = gallery_media.download_gallery_refs(
                "https://www.reddit.com/r/x/comments/a/b/")
            called = run.call_args[0][0]
        return refs, called

    def test_refs_parsed_in_order_with_names(self):
        out = ('{"url": "https://i.redd.it/a.jpg", "filename": "a.jpg"}\n'
               '{"url": "https://i.redd.it/b.png"}\n'
               'noise line\n'
               '{"url": "https://v.redd.it/c.mp4", "filename": "dir/c.mp4"}\n')
        refs, cmd = self._run(out)
        self.assertEqual([r["url"] for r in refs],
                         ["https://i.redd.it/a.jpg", "https://i.redd.it/b.png",
                          "https://v.redd.it/c.mp4"])
        self.assertEqual(refs[0]["name"], "a.jpg")
        self.assertEqual(refs[2]["name"], "c.mp4")
        self.assertIn("--dump-json", cmd)

    def test_no_media_raises(self):
        with patch.object(gallery_media.subprocess, "run",
                          return_value=SimpleNamespace(returncode=0, stdout="[]", stderr="")):
            with self.assertRaises(gallery_media.GalleryMediaError):
                gallery_media.download_gallery_refs("https://imgur.com/a/x")

    def test_failure_raises_with_detail(self):
        with patch.object(gallery_media.subprocess, "run",
                          return_value=SimpleNamespace(returncode=1, stdout="", stderr="boom")):
            with self.assertRaises(gallery_media.GalleryMediaError):
                gallery_media.download_gallery_refs("https://imgur.com/a/x")

    def test_timeout_raises(self):
        with patch.object(gallery_media.subprocess, "run",
                          side_effect=subprocess.TimeoutExpired("gallery-dl", 40)):
            with self.assertRaises(gallery_media.GalleryMediaError):
                gallery_media.download_gallery_refs("https://imgur.com/a/x")


def _fake_session(text, status=200):
    session = Mock()
    session.get.return_value = Mock(status_code=status, text=text)
    return session


class ThreadsTests(unittest.TestCase):
    def test_is_threads_url(self):
        self.assertTrue(threads_media.is_threads_url("https://www.threads.net/@u/post/abc"))
        self.assertTrue(threads_media.is_threads_url("https://threads.com/@u/post/abc"))
        self.assertTrue(threads_media.is_threads_url("https://www.threads.net/t/abc123"))
        self.assertFalse(threads_media.is_threads_url("https://www.threads.net/@u"))
        self.assertFalse(threads_media.is_threads_url("https://threads.net.evil.test/@u/post/a"))
        self.assertFalse(threads_media.is_threads_url("https://instagram.com/p/abc"))

    def test_media_urls_in_document_order_and_unescaped(self):
        page = (
            '<html><script>{"avatar":{"url":"https://scontent.cdninstagram.com/t51.2885-15/pic.jpg"},'
            '"xdt_shortcode_media":{"image_versions2":{"candidates":[{"width":1080,"height":1080,'
            '"url":"https://scontent.cdninstagram.com\\/v\\/photo1.jpg?a=1\\u0026b=2"}]},'
            '"carousel_media":[{"video_versions":[{"url":"https://scontent.cdninstagram.com\\/v\\/vid1.mp4"}]},'
            '{"image_versions2":{"candidates":[{"width":1080,"height":1080,'
            '"url":"https://scontent.cdninstagram.com\\/v\\/photo2.jpg"}]}}]}}'
            '</script></html>'
        )
        urls = threads_media.threads_media_urls(
            "https://www.threads.net/@u/post/abc", session=_fake_session(page))
        self.assertEqual(urls, [
            "https://scontent.cdninstagram.com/v/photo1.jpg?a=1&b=2",
            "https://scontent.cdninstagram.com/v/vid1.mp4",
            "https://scontent.cdninstagram.com/v/photo2.jpg",
        ])

    def test_avatar_inside_window_excluded(self):
        page = ('{"media_or_ad":{"author":{"profile_pic_url":'
                '"https://scontent.cdninstagram.com/t51.2885-15/avatar.jpg"},'
                '"image_versions2":{"candidates":[{"width":9,"height":9,'
                '"url":"https://scontent.cdninstagram.com/v/real.jpg"}]}}}')
        urls = threads_media.threads_media_urls(
            "https://threads.com/@u/post/x", session=_fake_session(page))
        self.assertEqual(urls, ["https://scontent.cdninstagram.com/v/real.jpg"])

    def test_network_error_returns_empty(self):
        session = Mock()
        session.get.side_effect = OSError("down")
        self.assertEqual(threads_media.threads_media_urls(
            "https://www.threads.net/@u/post/a", session=session), [])


class TelegramTests(unittest.TestCase):
    def test_is_telegram_post_url(self):
        self.assertTrue(telegram_media.is_telegram_post_url("https://t.me/durov/123"))
        self.assertTrue(telegram_media.is_telegram_post_url("https://t.me/s/durov/123"))
        self.assertTrue(telegram_media.is_telegram_post_url("https://telegram.me/durov/5"))
        self.assertFalse(telegram_media.is_telegram_post_url("https://t.me/durov"))
        self.assertFalse(telegram_media.is_telegram_post_url("https://t.me/+abcdef"))
        self.assertFalse(telegram_media.is_telegram_post_url("https://tgstat.com/channel/x/1"))

    def test_first_message_only_photo_then_video_in_document_order(self):
        page = (
            '<div class="tgme_widget_message_wrap">'
            '<div class="tgme_widget_message_photo" style="background-image:url(\'https://cdn/photo1.jpg\')"></div>'
            '<video class="tgme_widget_message_video" src="https://cdn/clip.mp4"></video>'
            '</div>'
            '<div class="tgme_widget_message_wrap">'
            '<div class="tgme_widget_message_photo" style="background-image:url(\'https://cdn/reply.jpg\')"></div>'
            '</div>'
        )
        session = _fake_session(page)
        urls = telegram_media.telegram_media_urls("https://t.me/channel/42", session=session)
        self.assertEqual(urls, ["https://cdn/photo1.jpg", "https://cdn/clip.mp4"])
        # canonical preview URL was requested
        self.assertEqual(session.get.call_args[0][0], "https://t.me/s/channel/42")

    def test_og_image_fallback(self):
        page = '<meta property="og:image" content="https://cdn/og.jpg?x=1&amp;y=2">'
        urls = telegram_media.telegram_media_urls(
            "https://t.me/s/channel/7", session=_fake_session(page))
        self.assertEqual(urls, ["https://cdn/og.jpg?x=1&y=2"])

    def test_private_channel_404_returns_empty(self):
        self.assertEqual(telegram_media.telegram_media_urls(
            "https://t.me/privatechan/1", session=_fake_session("", status=404)), [])


if __name__ == "__main__":
    unittest.main()
