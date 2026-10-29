"""Extend yt-dlp's authenticated Instagram extraction to retain photo slides.

Upstream intentionally exposes only videos. Reuse its login/API handling rather
than scraping previews or substituting video thumbnails for actual media.
"""
from urllib.parse import urlparse

from yt_dlp.extractor.instagram import InstagramIE


def is_instagram_post(url):
    parsed = urlparse(url)
    host = (parsed.hostname or '').lower()
    return (parsed.scheme in ('http', 'https')
            and (host == 'instagram.com' or host.endswith('.instagram.com'))
            and parsed.path.startswith(('/p/', '/reel/', '/reels/', '/tv/')))


class InstagramMediaIE(InstagramIE):
    def _extract_product_media(self, product_media):
        info = super()._extract_product_media(product_media)
        # Never turn a video with missing streams into a thumbnail download.
        if info.get('formats') or product_media.get('media_type') != 1:
            return info
        candidates = (product_media.get('image_versions2') or {}).get('candidates') or []
        images = [c for c in candidates if isinstance(c, dict)
                  and isinstance(c.get('url'), str) and c['url'].startswith('https://')]
        if not images:
            return info
        image = max(images, key=lambda c: (c.get('width') or 0) * (c.get('height') or 0))
        info['formats'] = [{
            'url': image['url'], 'ext': 'jpg', 'format_id': 'photo',
            'vcodec': 'jpeg', 'acodec': 'none',
            'width': image.get('width'), 'height': image.get('height'),
            'http_headers': {'Referer': 'https://www.instagram.com/'},
        }]
        return info
