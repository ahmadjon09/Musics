import assert from 'node:assert/strict';
import { test } from 'node:test';
import { TEXTS } from '../tgcloud/lib/texts-data.js';
import {
  LANGS,
  canClaimAdmin,
  chunkText,
  detectLang,
  esc,
  findUrl,
  formatDuration,
  linkKind,
  parseSourceKey,
  safeFilename,
  shouldHandleMessage,
  shorten,
  sourceKey,
  t,
  tracksCount,
} from '../tgcloud/lib/text.js';

test('every text key exists in all five languages', () => {
  assert.deepEqual(Object.keys(LANGS).sort(), ['en', 'ru', 'tg', 'tr', 'uz']);
  for (const [key, entry] of Object.entries(TEXTS)) {
    for (const lang of ['uz', 'ru', 'en', 'tr', 'tg']) {
      assert.equal(typeof entry[lang], 'string', `${key}.${lang}`);
      assert.ok(entry[lang].length > 0, `${key}.${lang} empty`);
    }
  }
});

test('t() interpolates placeholders and falls back to en', () => {
  assert.match(t('uz', 'nothing_found', { q: 'x' }), /x/);
  assert.equal(t('xx', 'loading'), TEXTS.loading.en);
  assert.equal(t('en', 'admin_only'), 'Admins only.');
});

test('detectLang from Telegram language_code', () => {
  assert.equal(detectLang({ language_code: 'uz' }), 'uz');
  assert.equal(detectLang({ language_code: 'ru-RU' }), 'ru');
  assert.equal(detectLang({ language_code: 'tr' }), 'tr');
  assert.equal(detectLang({ language_code: 'tg' }), 'tg');
  assert.equal(detectLang({ language_code: 'de' }), null);
  assert.equal(detectLang(null), null);
});

test('tracksCount pluralization', () => {
  assert.equal(tracksCount('en', 1), '1 track');
  assert.equal(tracksCount('en', 2), '2 tracks');
  assert.equal(tracksCount('ru', 1), '1 трек');
  assert.equal(tracksCount('ru', 3), '3 трека');
  assert.equal(tracksCount('ru', 5), '5 треков');
  assert.equal(tracksCount('ru', 11), '11 треков');
  assert.equal(tracksCount('uz', 7), '7 ta trek');
  assert.equal(tracksCount('tr', 1), '1 parça');
  assert.equal(tracksCount('tr', 5), '5 parça');
  assert.equal(tracksCount('tg', 4), '4 трек');
});

test('escapes HTML', () => {
  assert.equal(esc('<b>&"x"</b>'), '&lt;b&gt;&amp;"x"&lt;/b&gt;');
});

test('formatDuration / shorten / safeFilename', () => {
  assert.equal(formatDuration(0), '0:00');
  assert.equal(formatDuration(65), '1:05');
  assert.equal(formatDuration(3605), '60:05');
  assert.equal(shorten('abcdef', 4), 'abc…');
  assert.equal(safeFilename('A/B: C*D'), 'AB CD');
});

test('findUrl extracts first http(s) URL without trailing punctuation', () => {
  assert.equal(findUrl('watch https://youtu.be/abc123XYZ_-, please'), 'https://youtu.be/abc123XYZ_-');
  assert.equal(findUrl('no link here'), null);
});

test('sourceKey round-trip (incl. sg_ soundcloud guest ids)', () => {
  const track = { source: 'soundcloud', id: 'sg_123' };
  assert.equal(sourceKey(track), 'soundcloud:sg_123');
  assert.deepEqual(parseSourceKey('soundcloud:sg_123'), { source: 'soundcloud', id: 'sg_123' });
  assert.deepEqual(parseSourceKey('youtube:yt_dQw4w9WgXcQ'), { source: 'youtube', id: 'yt_dQw4w9WgXcQ' });
});

test('chunkText respects the size cap', () => {
  const long = 'line\n'.repeat(2000);
  const chunks = chunkText(long, 4000);
  assert.ok(chunks.length > 1);
  for (const c of chunks) assert.ok(c.length <= 4000);
  assert.equal(chunks.join('').replaceAll('\n', '').length, long.replaceAll('\n', '').length);
});

test('linkKind routing', () => {
  assert.equal(linkKind('https://www.youtube.com/playlist?list=PL123'), 'playlist');
  assert.equal(linkKind('https://www.youtube.com/watch?v=abcdefghijk&list=PL1'), 'playlist');
  assert.equal(linkKind('https://www.youtube.com/watch?v=abcdefghijk'), 'audio');
  assert.equal(linkKind('https://music.youtube.com/watch?v=abcdefghijk'), 'audio');
  assert.equal(linkKind('https://youtu.be/abcdefghijk'), 'audio');
  assert.equal(linkKind('https://www.youtube.com/shorts/abcdefghijk'), 'media');
  assert.equal(linkKind('https://soundcloud.com/a/b'), 'audio');
  assert.equal(linkKind('https://x.com/u/status/123'), 'media');
  assert.equal(linkKind('https://www.threads.net/t/ABC123'), 'media');
  assert.equal(linkKind('https://www.instagram.com/p/ABC123/'), 'media');
  assert.equal(linkKind('https://www.tiktok.com/@u/video/1'), 'media');
  assert.equal(linkKind('not a url'), 'skip');
});

test('group gate silences plain chatter only', () => {
  const group = { chat: { type: 'group', id: 1 } };
  assert.equal(shouldHandleMessage({ ...group, text: 'hello everyone' }, 'KuyimUZbot'), false);
  assert.equal(shouldHandleMessage({ ...group, text: '/help' }, 'KuyimUZbot'), true);
  assert.equal(shouldHandleMessage({ ...group, text: 'check https://x.com/a/status/1' }, 'KuyimUZbot'), true);
  assert.equal(shouldHandleMessage({ ...group, text: '@KuyimUZbot play this' }, 'KuyimUZbot'), true);
  assert.equal(shouldHandleMessage({ ...group, voice: { file_id: 'v' } }, 'KuyimUZbot'), true);
  assert.equal(shouldHandleMessage({ ...group, reply_to_message: { from: { is_bot: true } }, text: 'nice' }, 'KuyimUZbot'), true);
  const priv = { chat: { type: 'private', id: 2 }, text: 'hello' };
  assert.equal(shouldHandleMessage(priv, 'KuyimUZbot'), true);
});

test('first-admin claim rules', () => {
  // nobody configured anywhere + private chat -> claim allowed
  assert.equal(canClaimAdmin({ hasConfigAdmins: false, hasDbAdmin: false, priv: true }), true);
  // config already has admins -> locked
  assert.equal(canClaimAdmin({ hasConfigAdmins: true, hasDbAdmin: false, priv: true }), false);
  // a DB admin already exists -> locked forever
  assert.equal(canClaimAdmin({ hasConfigAdmins: false, hasDbAdmin: true, priv: true }), false);
  // groups never claim
  assert.equal(canClaimAdmin({ hasConfigAdmins: false, hasDbAdmin: false, priv: false }), false);
});

test('ping_token_missing exists in all five languages', () => {
  for (const lang of ['uz', 'ru', 'en', 'tr', 'tg']) {
    const text = t(lang, 'ping_token_missing');
    assert.notEqual(text, 'ping_token_missing', lang);
    assert.match(text, /KUYIM_API_TOKEN/);
  }
});
