from __future__ import annotations

import logging
import os
import sys
from dataclasses import asdict
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from db import FeedDatabase
from feed_service import ShortVideoFeedService
from feed_ui import HTML

app = FastAPI(title='Short Video Feed Service', version='0.2.0')
_service = None
_lock = Lock()
logger = logging.getLogger(__name__)
Mode = Literal['auto', 'low', 'medium', 'high']


def get_service():
    global _service
    with _lock:
        if _service is None:
            try:
                default_sqlite_path = '/tmp/tiktok-feed.db' if os.getenv('VERCEL') else 'feed_service.db'
                db = FeedDatabase(os.getenv('SQLITE_PATH', default_sqlite_path))
                db.seed_if_empty(50)
                _service = ShortVideoFeedService(db)
            except Exception:
                logger.exception('Database initialization failed')
                raise HTTPException(503, 'Database unavailable. Check server configuration and logs.') from None
    return _service


class MergeRequest(BaseModel):
    creator_id: str = 'user_001'
    video_ids: list[str] = Field(min_length=2, max_length=3)
    title: str | None = Field(default=None, max_length=200)
    abr_mode: Mode = 'auto'


@app.get('/', response_class=HTMLResponse)
def home():
    return HTML


@app.get('/health')
def health():
    service = get_service()
    service.db.get_user('user_001')
    return {'status': 'ok', 'database': 'postgresql' if service.db.database_url else 'sqlite'}


def source_clips(db, video, ancestors=frozenset()):
    if video.video_id in ancestors or len(ancestors) >= 10:
        raise ValueError('Invalid nested playlist')
    if not video.merged_from_ids:
        return [{'video_id': video.video_id, 'url': video.video_url, 'title': video.title,
                 'duration_sec': video.duration_sec}]
    sources = db.get_videos_by_ids(video.merged_from_ids)
    if len(sources) != len(video.merged_from_ids):
        raise ValueError('Missing source clips')
    return [clip for source in sources for clip in source_clips(db, source, ancestors | {video.video_id})]


@app.get('/feed')
def get_feed(user_id: str = 'user_001', limit: int = Query(5, ge=1, le=25),
             cursor: str | None = Query(None, max_length=1024), abr_mode: Mode = 'auto',
             bandwidth_kbps: int | None = Query(None, gt=0)):
    service = get_service()
    try:
        result = service.get_feed(user_id, limit, cursor, abr_mode, bandwidth_kbps)
        result['items'] = [{**asdict(item), 'clips': source_clips(service.db, item.video)} for item in result['items']]
        return result
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post('/feed/merge')
def merge(req: MergeRequest):
    service = get_service()
    if len(set(req.video_ids)) != len(req.video_ids):
        raise HTTPException(400, 'Select distinct videos.')
    try:
        video, playlist = service.merge_videos(req.video_ids, req.creator_id, req.title, req.abr_mode)
        return {'merged_video': asdict(video), 'playlist': asdict(playlist),
                'clips': source_clips(service.db, video), 'merge_type': 'sequential_playlist'}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
