// Mini App endpoint: mint a playable stream URL for a track.
//
// The Mini App cannot hold the engine bearer token, so registration
// happens here (server-side, with the token) and the client receives
// the HMAC-signed /api/v1/s/<sid> path to play directly. Input is
// either a full public track object or a "source:id" sourceKey whose
// public track is in the bot cache/favorites.

import { EndpointError } from 'sdk';
import * as flow from '../lib/flow.js';
import * as server from '../lib/server.js';
import * as store from '../lib/store.js';
import { parseSourceKey, sourceKey } from '../lib/text.js';

export default async function (input, ctx) {
  const user = ctx.initData.user;
  await flow.ensureUser(user);

  let track = input?.track || null;
  if (!track && input?.sourceKey) {
    track = await store.cacheGet(`track:${input.sourceKey}`).catch(() => null);
    if (!track) {
      const parsed = parseSourceKey(input.sourceKey);
      if (parsed) {
        track = await server.trackById(parsed.source, parsed.id).catch(() => null);
      }
    }
  }
  if (!track?.id) throw new EndpointError('track not found', { code: 'NOT_FOUND' });

  const registered = await server.registerTrack(track).catch((e) => {
    throw new EndpointError(e.message || 'register failed', { code: 'REGISTER_FAILED' });
  });
  await store.cacheSet(`track:${sourceKey(registered)}`, registered, 7 * 86400);
  const base = await server.spaceUrl();
  return {
    track: registered,
    streamUrl: base && registered.stream_path ? `${base}${registered.stream_path}` : null,
  };
}
