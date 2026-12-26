import assert from 'node:assert/strict';
import { test } from 'node:test';
import { TEXTS } from '../tgcloud/lib/texts-data.js';
import {
  chunkText,
  detectLang,
  esc,
  findUrl,
  formatDuration,
  parseSourceKey,
  safeFilename,
  shorten,
  sourceKey,
  t,
  tracksCount,
} from '../tgcloud/lib/text.js';

test('every legacy text key exists in uz/ru/en', () => {
  for (const [key, entry] of Object.entries(TEXTS)) {
    for (const lang of ['uz', 'ru', 'en']) {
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
