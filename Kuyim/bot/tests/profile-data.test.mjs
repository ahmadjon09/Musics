import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  COMMAND_DEFS,
  botTextsFor,
  localizedCommands,
  profileLangs,
} from '../tgcloud/lib/profile-data.js';

test('bot profile is fully localized in five languages', () => {
  const langs = profileLangs();
  assert.deepEqual(langs.sort(), ['en', 'ru', 'tg', 'tr', 'uz']);
  for (const lang of langs) {
    const { description, shortDescription } = botTextsFor(lang);
    assert.ok(description.length > 0, `${lang} description`);
    assert.ok(description.length <= 512, `${lang} description too long (${description.length})`);
    assert.ok(shortDescription.length > 0 && shortDescription.length <= 120,
      `${lang} short description ${shortDescription.length} chars`);
  }
});

test('every command has a localized description', () => {
  const names = COMMAND_DEFS.map(([c]) => c);
  assert.ok(names.includes('playlist') && names.includes('round'));
  for (const lang of profileLangs()) {
    const cmds = localizedCommands(lang);
    assert.equal(cmds.length, names.length);
    for (const { command, description } of cmds) {
      assert.ok(description.length > 0, `${lang}:${command}`);
      assert.ok(description.length <= 256, `${lang}:${command} too long`);
    }
  }
});
