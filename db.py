from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from models import MasterPlaylist, Playlist, User, Video

SAMPLE_STREAMS: list[tuple[str, str, list[str]]] = [
    ("Big Buck Bunny", "https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/720/Big_Buck_Bunny_720_10s_1MB.mp4", ["animation", "comedy", "nature"]),
    ("Sintel", "https://test-videos.co.uk/vids/sintel/mp4/h264/720/Sintel_720_10s_2MB.mp4", ["fantasy", "animation", "film"]),
    ("Flower", "https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4", ["nature", "flowers", "calm"]),
    ("Big Buck Bunny", "https://www.w3schools.com/html/mov_bbb.mp4", ["animation", "comedy", "short"]),
    ("Sintel Trailer", "https://media.w3.org/2010/05/sintel/trailer.mp4", ["fantasy", "animation", "dragon"]),
]

SCHEMA = '''
CREATE TABLE IF NOT EXISTS videos (
 video_id TEXT PRIMARY KEY, creator_id TEXT NOT NULL, title TEXT NOT NULL,
 tags_json TEXT NOT NULL, duration_sec INTEGER NOT NULL, resolution TEXT NOT NULL,
 bitrate_kbps INTEGER NOT NULL, video_url TEXT NOT NULL, created_at TEXT NOT NULL,
 base_popularity REAL NOT NULL, merged_from_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS transcode_videos (
 transcode_id TEXT PRIMARY KEY, source_video_id TEXT NOT NULL REFERENCES videos(video_id),
 profile TEXT NOT NULL, resolution TEXT NOT NULL, bitrate_kbps INTEGER NOT NULL,
 playback_url TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS playlist (
 playlist_id TEXT PRIMARY KEY, name TEXT NOT NULL, video_ids_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS master_playlist (
 master_playlist_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
 playlist_ids_json TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
 user_id TEXT PRIMARY KEY, interests_json TEXT NOT NULL, recent_watched_json TEXT NOT NULL,
 following_json TEXT NOT NULL, follower_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_master_playlist_user ON master_playlist(user_id);
'''


def database_url():
    for name in ('DATABASE_URL', 'POSTGRES_URL', 'DATABASE_URL_POOLED',
                 'POSTGRES_PRISMA_URL', 'PRISMA_DATABASE_URL', 'POSTGRES_URL_NON_POOLING'):
        value = os.getenv(name, '').strip()
        if value and urlsplit(value).scheme in ('postgres', 'postgresql'):
            return value
    if any(os.getenv(n) for n in ('DATABASE_URL', 'POSTGRES_URL', 'PRISMA_DATABASE_URL', 'DATABASE_URL_POOLED', 'POSTGRES_PRISMA_URL', 'POSTGRES_URL_NON_POOLING')):
        raise RuntimeError('Database URL must use postgres:// or postgresql://, not prisma+postgres://.')
    # Vercel's function filesystem is read-only outside /tmp. When no remote
    # database is configured, the API can still serve the seeded demo feed
    # using a temporary SQLite database (writes are not durable across cold starts).
    return None


class FeedDatabase:
    def __init__(self, db_path: str | Path = 'feed_service.db') -> None:
        self.db_path = str(db_path)
        self.database_url = database_url()
        self._init_schema()

    @contextmanager
    def _transaction(self, write=False):
        if self.database_url:
            import psycopg2
            from psycopg2.extras import RealDictCursor
            conn = psycopg2.connect(self.database_url, cursor_factory=RealDictCursor, connect_timeout=10)
        else:
            conn = sqlite3.connect(self.db_path, timeout=15)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
        try:
            if write and not self.database_url:
                conn.execute('BEGIN IMMEDIATE')
            with_cursor = conn.cursor()
            try:
                yield with_cursor
                conn.commit()
            finally:
                with_cursor.close()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _execute(self, cur, sql, params=()):
        if self.database_url:
            sql = sql.replace('?', '%s')
        cur.execute(sql, params)
        return cur

    def _lock_seed(self, cur):
        if self.database_url:
            cur.execute('SELECT pg_advisory_xact_lock(83427195)')

    def _init_schema(self):
        with self._transaction(write=True) as cur:
            self._lock_seed(cur)
            for statement in SCHEMA.split(';'):
                if statement.strip():
                    self._execute(cur, statement)

    def _put(self, cur, table, values, *, preserve=False):
        # Table and column identifiers are supplied exclusively by this module.
        columns = list(values)
        conflict = 'DO NOTHING' if preserve else 'DO UPDATE SET ' + ','.join(
            f'{c}=excluded.{c}' for c in columns[1:])
        sql = (f'INSERT INTO {table} ({",".join(columns)}) VALUES '
               f'({",".join("?" for _ in columns)}) ON CONFLICT ({columns[0]}) {conflict}')
        self._execute(cur, sql, tuple(values.values()))

    def _put_video(self, cur, v, preserve=False):
        self._put(cur, 'videos', dict(video_id=v.video_id, creator_id=v.creator_id,
            title=v.title, tags_json=json.dumps(v.tags), duration_sec=v.duration_sec,
            resolution=v.resolution, bitrate_kbps=v.bitrate_kbps, video_url=v.video_url,
            created_at=v.created_at.isoformat(), base_popularity=v.base_popularity,
            merged_from_json=json.dumps(v.merged_from_ids)), preserve=preserve)
        self._put(cur, 'transcode_videos', dict(transcode_id=f'tr_{v.video_id}',
            source_video_id=v.video_id, profile='passthrough_v1', resolution=v.resolution,
            bitrate_kbps=v.bitrate_kbps, playback_url=v.video_url,
            created_at=v.created_at.isoformat()), preserve=preserve)

    def _put_playlist(self, cur, p, preserve=False):
        self._put(cur, 'playlist', dict(playlist_id=p.playlist_id, name=p.name,
            video_ids_json=json.dumps(p.video_ids), created_at=p.created_at.isoformat()), preserve=preserve)

    def _put_user(self, cur, u, preserve=False):
        self._put(cur, 'users', dict(user_id=u.user_id, interests_json=json.dumps(u.interests),
            recent_watched_json=json.dumps(u.recent_watched_ids), following_json=json.dumps(sorted(u.following_ids)),
            follower_json=json.dumps(sorted(u.follower_ids))), preserve=preserve)

    def _put_master(self, cur, m, preserve=False):
        self._put(cur, 'master_playlist', dict(master_playlist_id=m.master_playlist_id,
            user_id=m.user_id, playlist_ids_json=json.dumps(m.playlist_ids),
            updated_at=m.updated_at.isoformat()), preserve=preserve)

    def seed_if_empty(self, target_video_count=50):
        now = datetime.now(timezone.utc)
        creators = ['creator_alpha', 'creator_beta', 'creator_gamma', 'creator_delta', 'creator_omega']
        resolutions = [('1080x1920', 2500), ('720x1280', 1400), ('540x960', 800)]
        ids = [f'vid_{i+1:03d}' for i in range(target_video_count)]
        with self._transaction(write=True) as cur:
            self._lock_seed(cur)
            for i, vid in enumerate(ids):
                title, source_url, tags = SAMPLE_STREAMS[i % len(SAMPLE_STREAMS)]
                resolution, bitrate = resolutions[i % len(resolutions)]
                duration = 5 + (i % 6)
                url = source_url
                v = Video(video_id=vid, creator_id=creators[i % len(creators)],
                    title=f'{title} · clip {i+1}', tags=tags if i < len(SAMPLE_STREAMS) else [*tags, f'remix_{i}'],
                    duration_sec=duration, resolution=resolution, bitrate_kbps=bitrate,
                    video_url=url, created_at=now-timedelta(hours=i*2),
                    base_popularity=round(max(10.0, 95.0-i*2.8+(i%4)*5.0),2))
                self._put_video(cur, v, preserve=False)
            self._put_playlist(cur, Playlist('pl_default_trending','Default Trending Pool',ids,now), preserve=False)
            self._put_user(cur, User('user_001',['cars','animation','adventure','scifi'],
                ['vid_001','vid_004'],{'creator_alpha','creator_gamma'},{'creator_beta'}), preserve=True)
            self._put_master(cur, MasterPlaylist('mpl_user_001','user_001',['pl_default_trending'],now), preserve=True)

    def insert_video_and_transcode(self, video):
        with self._transaction(write=True) as cur:
            self._put_video(cur, video)

    def _read(self, sql, params=(), *, one=False):
        with self._transaction() as cur:
            self._execute(cur, sql, params)
            return cur.fetchone() if one else cur.fetchall()

    @staticmethod
    def _row_to_video(row):
        return Video(video_id=row['video_id'], creator_id=row['creator_id'], title=row['title'],
            tags=json.loads(row['tags_json']), duration_sec=row['duration_sec'], resolution=row['resolution'],
            bitrate_kbps=row['bitrate_kbps'], video_url=row['video_url'],
            created_at=datetime.fromisoformat(row['created_at']), base_popularity=row['base_popularity'],
            merged_from_ids=json.loads(row['merged_from_json']))

    def get_video(self, video_id):
        row = self._read('SELECT * FROM videos WHERE video_id=?',(video_id,),one=True)
        return self._row_to_video(row) if row else None

    def get_videos_by_ids(self, video_ids):
        if not video_ids:
            return []
        rows = self._read('SELECT * FROM videos WHERE video_id IN ('+','.join('?' for _ in video_ids)+')', video_ids)
        by_id = {r['video_id']:self._row_to_video(r) for r in rows}
        return [by_id[v] for v in video_ids if v in by_id]

    def list_all_videos(self):
        return [self._row_to_video(r) for r in self._read('SELECT * FROM videos')]

    def upsert_playlist(self, playlist):
        with self._transaction(write=True) as cur:
            self._put_playlist(cur, playlist)

    def get_playlist(self, playlist_id):
        r = self._read('SELECT * FROM playlist WHERE playlist_id=?',(playlist_id,),one=True)
        return Playlist(r['playlist_id'],r['name'],json.loads(r['video_ids_json']),datetime.fromisoformat(r['created_at'])) if r else None

    def upsert_master_playlist(self, mp):
        with self._transaction(write=True) as cur:
            self._put_master(cur, mp)

    def get_master_playlist_for_user(self, user_id):
        r = self._read('SELECT * FROM master_playlist WHERE user_id=? ORDER BY master_playlist_id',(user_id,),one=True)
        return MasterPlaylist(r['master_playlist_id'],r['user_id'],json.loads(r['playlist_ids_json']),datetime.fromisoformat(r['updated_at'])) if r else None

    def upsert_user(self, user):
        with self._transaction(write=True) as cur:
            self._put_user(cur, user)

    def get_user(self, user_id):
        r = self._read('SELECT * FROM users WHERE user_id=?',(user_id,),one=True)
        return User(r['user_id'],json.loads(r['interests_json']),json.loads(r['recent_watched_json']),
            set(json.loads(r['following_json'])),set(json.loads(r['follower_json']))) if r else None

    def save_merged_playlist(self, video, playlist):
        # Persist all related rows atomically; serialize updates to the owner's master.
        with self._transaction(write=True) as cur:
            self._put_video(cur, video)
            self._put_playlist(cur, playlist)
            sql = 'SELECT * FROM master_playlist WHERE user_id=? ORDER BY master_playlist_id LIMIT 1'
            if self.database_url:
                sql += ' FOR UPDATE'
            row = self._execute(cur, sql, (video.creator_id,)).fetchone()
            if row:
                ids = json.loads(row['playlist_ids_json'])
                if playlist.playlist_id not in ids:
                    ids.append(playlist.playlist_id)
                self._put_master(cur, MasterPlaylist(row['master_playlist_id'], video.creator_id, ids, video.created_at))
