// Kuyim bot database (tgcloud SQLite via sdk/db).
//
// Ported from the legacy bot's db.py families:
//   kv          -> cacheEntries (one table; key prefixes keep the families
//                  apart: search results are sessions, tgfile: -> trackFiles,
//                  lang:/settings -> settings + users.language)
//   search_cache-> searchSessions (rendered result pages) + searchHistory
//   media_cache -> recognitions (by Telegram file_unique_id)
//   file_cache  -> trackFiles (source key -> Telegram file_id)
// plus users + favorites, which the legacy bot kept in the same kv store.
//
// NO foreign keys: the platform runs with PRAGMA foreign_keys off and
// .references() throws at declaration. userId/chatId are plain integers;
// integrity is enforced in lib/store.js.

import { boolean, index, integer, json, table, text, uniqueIndex } from 'sdk/db';

const createdAt = () => integer('created_at').notNull().default(0);

export const users = table(
  'users',
  {
    id: integer('id').primaryKey(), // Telegram user id (not autoincrement)
    username: text('username'),
    firstName: text('first_name'),
    language: text('language').notNull().default('en'),
    isAdmin: boolean('is_admin').notNull().default(false),
    searches: integer('searches').notNull().default(0),
    plays: integer('plays').notNull().default(0),
    recognitions: integer('recognitions').notNull().default(0),
    createdAt: createdAt(),
    lastSeenAt: integer('last_seen_at').notNull().default(0),
  },
  (t) => ({
    adminIdx: index('idx_users_admin').on(t.isAdmin),
  }),
);

// One rendered search result list (a results page + its track buttons).
export const searchSessions = table(
  'search_sessions',
  {
    id: integer('id').primaryKey({ autoIncrement: true }),
    chatId: integer('chat_id').notNull(),
    userId: integer('user_id'),
    query: text('query').notNull(),
    header: text('header'),
    tracksJson: json('tracks_json').notNull(), // public tracks, ranked order
    createdAt: createdAt(),
  },
  (t) => ({
    chatIdx: index('idx_sessions_chat').on(t.chatId, t.id),
    createdIdx: index('idx_sessions_created').on(t.createdAt),
  }),
);

export const searchHistory = table(
  'search_history',
  {
    id: integer('id').primaryKey({ autoIncrement: true }),
    userId: integer('user_id').notNull(),
    chatId: integer('chat_id').notNull(),
    query: text('query').notNull(),
    createdAt: createdAt(),
  },
  (t) => ({
    userIdx: index('idx_history_user').on(t.userId, t.id),
  }),
);

export const favorites = table(
  'favorites',
  {
    id: integer('id').primaryKey({ autoIncrement: true }),
    userId: integer('user_id').notNull(),
    source: text('source').notNull(),
    sourceId: text('source_id').notNull(),
    trackJson: json('track_json').notNull(), // public track
    createdAt: createdAt(),
  },
  (t) => ({
    userTrackUq: uniqueIndex('uq_favorites_user_track').on(t.userId, t.source, t.sourceId),
    userIdx: index('idx_favorites_user').on(t.userId, t.id),
  }),
);

// Telegram file_id cache: resending by file_id skips the whole
// server->tgcloud byte transfer (legacy tgfile2: family).
export const trackFiles = table('track_files', {
  sourceKey: text('source_key').primaryKey(), // "<source>:<id>"
  fileId: text('file_id').notNull(),
  trackJson: json('track_json'),
  createdAt: createdAt(),
  updatedAt: integer('updated_at').notNull().default(0),
});

// Recognition results by Telegram file_unique_id (same file -> same answer,
// no second Shazam call). Legacy cache key was the client-supplied cache_id.
export const recognitions = table('recognitions', {
  fileUniqueId: text('file_unique_id').primaryKey(),
  userId: integer('user_id'),
  resultJson: json('result_json').notNull(), // {recognized, query, tracks[]}
  createdAt: createdAt(),
});

// Generic TTL cache (legacy kv): lyrics results, track-by-sourceKey lookup
// for callback buttons, flood counters. Expiry is checked on read.
export const cacheEntries = table(
  'cache_entries',
  {
    key: text('key').primaryKey(),
    valueJson: json('value_json').notNull(),
    expiresAt: integer('expires_at').notNull().default(0), // unix sec; 0 = never
    createdAt: createdAt(),
  },
  (t) => ({
    expiresIdx: index('idx_cache_expires').on(t.expiresAt),
  }),
);

// Bot settings: maintenance mode, audio-engine URL override, etc.
export const settings = table('settings', {
  key: text('key').primaryKey(),
  value: text('value').notNull(),
});
