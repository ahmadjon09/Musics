// Mini App endpoint: the caller's favorites + recent searches.
// Favorites keep the full public track, so the client can open the
// player via endpoints/stream.js even after a Space restart.

import * as flow from '../lib/flow.js';
import * as store from '../lib/store.js';

export default async function (input, ctx) {
  const user = ctx.initData.user;
  await flow.ensureUser(user);
  const [favorites, history] = await Promise.all([
    store.listFavorites(user.id, 50),
    store.listHistory(user.id, 10),
  ]);
  return {
    favorites,
    history: history.map((h) => ({ id: h.id, query: h.query, createdAt: h.createdAt })),
  };
}
