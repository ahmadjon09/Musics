// Scheduled prune (see the "cleanup" schedule in tgcloud.jsonc):
// expired cache rows, sessions/history/recognitions past retention.
// Tasks run at most once and never retry, so this stays idempotent.

import * as store from '../lib/store.js';

export default async function () {
  await store.pruneExpired();
}
