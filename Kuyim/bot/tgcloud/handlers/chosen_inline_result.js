// handlers/chosen_inline_result.js — a user picked an inline audio
// result. Our result ids are "<source>:<id>" (see inline_query.js), so
// record the play + search history under the sender. When inline
// feedback is not at 100% Telegram may omit this update entirely;
// nothing here depends on it.

import * as flow from '../lib/flow.js';
import * as store from '../lib/store.js';
import { parseSourceKey } from '../lib/text.js';

export default async function (result) {
  const user = result.from;
  if (!user?.id) return;
  await flow.ensureUser(user);
  const parsed = parseSourceKey(result.result_id);
  if (!parsed) return;
  const track = await store.cacheGet(`track:${result.result_id}`).catch(() => null);
  if (track) await store.bumpUserStat(user.id, 'plays');
  const query = String(result.query || '').trim();
  if (query) await store.addHistory(user.id, 0, query);
}
