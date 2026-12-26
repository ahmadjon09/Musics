// Mini App endpoint: music search (POST /api/search).
// ctx.initData.user is verified by the platform — trust it, never a
// user id from the request body.

import { EndpointError } from 'sdk';
import * as flow from '../lib/flow.js';
import * as server from '../lib/server.js';
import * as store from '../lib/store.js';
import { sourceKey } from '../lib/text.js';

export default async function (input, ctx) {
  const user = ctx.initData.user;
  const query = String(input?.query || '').trim();
  if (!query) throw new EndpointError('query is required', { code: 'BAD_INPUT' });
  const limit = Math.min(30, Math.max(1, Number(input?.limit) || 20));

  await flow.ensureUser(user);
  let tracks;
  try {
    tracks = await server.search(query, limit);
  } catch (e) {
    throw new EndpointError(e.message || 'search failed', { code: (e.code || 'SEARCH_FAILED').toUpperCase() });
  }
  for (const tr of tracks || []) {
    await store.cacheSet(`track:${sourceKey(tr)}`, tr, 7 * 86400);
  }
  if (user?.id) {
    await store.addHistory(user.id, 0, query);
    await store.bumpUserStat(user.id, 'searches');
  }
  return { tracks: tracks || [] };
}
