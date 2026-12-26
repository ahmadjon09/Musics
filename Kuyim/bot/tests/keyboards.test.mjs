import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  audioKeyboard,
  clampPage,
  pageCount,
  parseCallback,
  resultsKeyboard,
} from '../tgcloud/lib/keyboards.js';

const tracks = (n) => Array.from({ length: n }, (_, i) => ({ id: String(i) }));

test('pagination math', () => {
  assert.equal(pageCount(0), 1);
  assert.equal(pageCount(10), 1);
  assert.equal(pageCount(11), 2);
  assert.equal(clampPage(99, 25), 3);
  assert.equal(clampPage(0, 25), 1);
});

test('results keyboard: number buttons dl:<session>:<index> + nav', () => {
  const kb = resultsKeyboard('en', 42, tracks(25), 2);
  const flat = kb.inline_keyboard.flat();
  const play = flat.filter((b) => b.callback_data?.startsWith('dl:42:'));
  assert.equal(play.length, 10);
  assert.equal(play[0].callback_data, 'dl:42:10');
  assert.equal(play[0].text, '11');
  assert.ok(flat.some((b) => b.callback_data === 'pg:42:1'));
  assert.ok(flat.some((b) => b.callback_data === 'pg:42:3'));
  assert.ok(flat.some((b) => b.text === '2 / 3'));
  for (const b of flat) assert.ok((b.callback_data || '').length <= 64, b.callback_data);
});

test('audio keyboard (inline vs chat)', () => {
  const chat = audioKeyboard('en', 'youtube:yt_x', { shareQuery: 'Artist Title' });
  const chatFlat = chat.inline_keyboard.flat();
  assert.ok(chatFlat.some((b) => b.callback_data === 'lyr:youtube:yt_x'));
  assert.ok(chatFlat.some((b) => b.switch_inline_query === 'Artist Title'));

  const inl = audioKeyboard('en', 'youtube:yt_x', { inline: true, botUsername: 'KuyimUZbot' });
  const inlFlat = inl.inline_keyboard.flat();
  assert.ok(inlFlat.some((b) => b.url === 'https://t.me/KuyimUZbot?start=ly-youtube:yt_x'));
});

test('parseCallback covers every button format', () => {
  assert.deepEqual(parseCallback('noop'), { action: 'noop' });
  assert.deepEqual(parseCallback('dl:7:3'), { action: 'play', sessionId: 7, index: 3 });
  assert.deepEqual(parseCallback('pg:7:2'), { action: 'page', sessionId: 7, page: 2 });
  assert.deepEqual(parseCallback('lang:uz'), { action: 'lang', lang: 'uz' });
  assert.deepEqual(parseCallback('langmenu'), { action: 'langmenu' });
  assert.deepEqual(parseCallback('help:search'), { action: 'help', section: 'search' });
  assert.deepEqual(parseCallback('lyr:soundcloud:sg_9'), { action: 'lyr', sourceKey: 'soundcloud:sg_9' });
  assert.deepEqual(parseCallback('hq:5'), { action: 'history', id: 5 });
  assert.deepEqual(parseCallback('adm:maint'), { action: 'adm_maint' });
  assert.deepEqual(parseCallback('garbage'), { action: 'unknown', raw: 'garbage' });
});
