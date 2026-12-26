// The ONLY module that touches the database. Handlers and flows go
// through these functions; schema lives in ../schema.js (no FKs —
// user/chat ids are plain integers, enforced here in code).

import { db } from 'sdk';
import { and, desc, eq, lt, sql } from 'sdk/db';
import {
  cacheEntries,
  favorites,
  recognitions,
  searchHistory,
  searchSessions,
  settings,
  trackFiles,
  users,
} from '../schema.js';

const now = () => Math.floor(Date.now() / 1000);

// ---------------------------------------------------------------- users

export async function upsertUser({ id, username, firstName, language, isAdmin }) {
  const ts = now();
  const values = {
    id,
    username: username || null,
    firstName: firstName || null,
    language: language || 'en',
    isAdmin: Boolean(isAdmin),
    createdAt: ts,
    lastSeenAt: ts,
  };
  const [row] = await db
    .insert(users)
    .values(values)
    .onConflictDoUpdate({
      target: users.id,
      set: {
        username: values.username,
        firstName: values.firstName,
        isAdmin: values.isAdmin,
        lastSeenAt: ts,
      },
    })
    .returning()
    .run();
  return row;
}

export async function getUser(id) {
  return db.select().from(users).where(eq(users.id, id)).get();
}

export async function setUserLanguage(id, language) {
  await db.update(users).set({ language }).where(eq(users.id, id)).run();
}

export async function bumpUserStat(id, field) {
  const col = { searches: users.searches, plays: users.plays, recognitions: users.recognitions }[field];
  if (!col) return;
  await db.update(users).set({ [field]: sql`${col} + 1`, lastSeenAt: now() })
    .where(eq(users.id, id)).run();
}

export async function countUsers() {
  return db.$count(users);
}

export async function hasAnyAdmin() {
  const [row] = await db
    .select({ id: users.id })
    .from(users)
    .where(eq(users.isAdmin, true))
    .limit(1)
    .run();
  return Boolean(row);
}

export async function promoteUser(userId) {
  await db.update(users).set({ isAdmin: true }).where(eq(users.id, userId)).run();
}

// ---------------------------------------------------------------- sessions

export async function saveSession({ chatId, userId, query, header, tracks }) {
  const [row] = await db
    .insert(searchSessions)
    .values({ chatId, userId: userId ?? null, query, header: header || null, tracksJson: tracks, createdAt: now() })
    .returning({ id: searchSessions.id })
    .run();
  return row.id;
}

export async function getSession(id) {
  return db.select().from(searchSessions).where(eq(searchSessions.id, id)).get();
}

// ---------------------------------------------------------------- history

export async function addHistory(userId, chatId, query) {
  await db.insert(searchHistory).values({ userId, chatId, query, createdAt: now() }).run();
}

export async function listHistory(userId, limit = 8) {
  return db
    .select()
    .from(searchHistory)
    .where(eq(searchHistory.userId, userId))
    .orderBy(desc(searchHistory.id))
    .limit(limit)
    .all();
}

export async function getHistory(id) {
  return db.select().from(searchHistory).where(eq(searchHistory.id, id)).get();
}

// ---------------------------------------------------------------- favorites

export async function addFavorite(userId, track) {
  await db
    .insert(favorites)
    .values({
      userId,
      source: track.source || 'youtube',
      sourceId: String(track.id || ''),
      trackJson: track,
      createdAt: now(),
    })
    .onConflictDoUpdate({
      target: [favorites.userId, favorites.source, favorites.sourceId],
      set: { trackJson: track },
    })
    .run();
}

export async function removeFavorite(userId, track) {
  await db
    .delete(favorites)
    .where(and(
      eq(favorites.userId, userId),
      eq(favorites.source, track.source || 'youtube'),
      eq(favorites.sourceId, String(track.id || '')),
    ))
    .run();
}

export async function isFavorite(userId, track) {
  const row = await db
    .select({ id: favorites.id })
    .from(favorites)
    .where(and(
      eq(favorites.userId, userId),
      eq(favorites.source, track.source || 'youtube'),
      eq(favorites.sourceId, String(track.id || '')),
    ))
    .get();
  return Boolean(row);
}

export async function listFavorites(userId, limit = 30) {
  const rows = await db
    .select()
    .from(favorites)
    .where(eq(favorites.userId, userId))
    .orderBy(desc(favorites.id))
    .limit(limit)
    .all();
  return rows.map((r) => r.trackJson);
}

// ---------------------------------------------------------------- file cache

export async function getFileId(sourceKeyValue) {
  const row = await db.select().from(trackFiles)
    .where(eq(trackFiles.sourceKey, sourceKeyValue)).get();
  return row?.fileId || null;
}

export async function setFileId(sourceKeyValue, fileId, track) {
  const ts = now();
  await db
    .insert(trackFiles)
    .values({ sourceKey: sourceKeyValue, fileId, trackJson: track || null, createdAt: ts, updatedAt: ts })
    .onConflictDoUpdate({
      target: trackFiles.sourceKey,
      set: { fileId, trackJson: track || null, updatedAt: ts },
    })
    .run();
}

// ---------------------------------------------------------------- recognitions

export async function getRecognition(fileUniqueId) {
  const row = await db.select().from(recognitions)
    .where(eq(recognitions.fileUniqueId, fileUniqueId)).get();
  return row?.resultJson || null;
}

export async function saveRecognition(fileUniqueId, userId, result) {
  await db
    .insert(recognitions)
    .values({ fileUniqueId, userId: userId ?? null, resultJson: result, createdAt: now() })
    .onConflictDoNothing({ target: recognitions.fileUniqueId })
    .run();
}

// ---------------------------------------------------------------- TTL cache

export async function cacheGet(key) {
  const row = await db.select().from(cacheEntries).where(eq(cacheEntries.key, key)).get();
  if (!row) return null;
  if (row.expiresAt && row.expiresAt <= now()) {
    await db.delete(cacheEntries).where(eq(cacheEntries.key, key)).run();
    return null;
  }
  return row.valueJson;
}

export async function cacheSet(key, value, ttlSeconds = 0) {
  const ts = now();
  await db
    .insert(cacheEntries)
    .values({ key, valueJson: value, expiresAt: ttlSeconds ? ts + ttlSeconds : 0, createdAt: ts })
    .onConflictDoUpdate({
      target: cacheEntries.key,
      set: { valueJson: value, expiresAt: ttlSeconds ? ts + ttlSeconds : 0, createdAt: ts },
    })
    .run();
}

export async function cacheDelete(key) {
  await db.delete(cacheEntries).where(eq(cacheEntries.key, key)).run();
}

export async function countCache() {
  return db.$count(cacheEntries);
}

export async function clearCache() {
  const n = await db.$count(cacheEntries);
  await db.run('DELETE FROM cache_entries');
  return n;
}

// ---------------------------------------------------------------- settings

export async function getSetting(key) {
  const row = await db.select().from(settings).where(eq(settings.key, key)).get();
  return row?.value ?? null;
}

export async function setSetting(key, value) {
  await db
    .insert(settings)
    .values({ key, value: String(value) })
    .onConflictDoUpdate({ target: settings.key, set: { value: String(value) } })
    .run();
}

export async function maintenanceOn() {
  return (await getSetting('maintenance')) === '1';
}

// ---------------------------------------------------------------- pruning

export async function pruneExpired() {
  const ts = now();
  await db.delete(cacheEntries)
    .where(and(lt(cacheEntries.expiresAt, ts), lt(cacheEntries.createdAt, ts)))
    .run();
  // The expiresAt>0 guard: never-expire rows carry 0, which is also < ts.
  await db.delete(cacheEntries)
    .where(and(eq(cacheEntries.expiresAt, 0), lt(cacheEntries.createdAt, ts - 30 * 86400)))
    .run();
  await db.delete(searchSessions).where(lt(searchSessions.createdAt, ts - 30 * 86400)).run();
  await db.delete(searchHistory).where(lt(searchHistory.createdAt, ts - 90 * 86400)).run();
  await db.delete(recognitions).where(lt(recognitions.createdAt, ts - 90 * 86400)).run();
  void asc;
  void or;
}
