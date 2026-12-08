from __future__ import annotations

import uuid
from datetime import datetime, timezone

from abr import AbrMetadataSelector
from db import FeedDatabase
from models import FeedItem, Playlist, User, Video
from pagination import FeedCursor, decode_cursor, encode_cursor


class ShortVideoFeedService:
    def __init__(self, db: FeedDatabase, abr: AbrMetadataSelector | None = None) -> None:
        self.db = db
        self.abr = abr or AbrMetadataSelector()

    def score_candidate(self, video: Video, user: User) -> tuple[float, str]:
        score = video.base_popularity
        reasons: list[str] = [f"pop={video.base_popularity:.1f}"]

        if video.creator_id in user.following_ids:
            score += 25.0
            reasons.append("following")

        overlap = set(video.tags) & set(user.interests)
        if overlap:
            tag_boost = 10.0 * len(overlap)
            score += tag_boost
            reasons.append(f"tags={','.join(sorted(overlap))}(+{tag_boost:.0f})")

        if video.merged_from_ids:
            score += 8.0
            reasons.append("merged_clip(+8)")

        if video.video_id in user.recent_watched_ids:
            score -= 30.0
            reasons.append("watched(-30)")

        return round(score, 6), " | ".join(reasons)

    def generate_candidates(self, user: User) -> list[tuple[Video, float, str]]:
        pool = self.db.list_all_videos()
        scored = []
        for vid in pool:
            s, reason = self.score_candidate(vid, user)
            scored.append((vid, s, reason))

        # Deterministic sort: highest score first, then video_id ascending for tie-breaking
        scored.sort(key=lambda item: (-item[1], item[0].video_id))
        return scored

    def merge_videos(
        self,
        video_ids: list[str],
        creator_id: str,
        title: str | None = None,
        abr_mode: str = "auto",
    ) -> tuple[Video, Playlist]:
        """Backend merge action: takes 2-3 selected video IDs and creates a merged Video + Playlist."""
        if not (2 <= len(video_ids) <= 3):
            raise ValueError("You must select between 2 and 3 videos to merge.")

        sources = self.db.get_videos_by_ids(video_ids)
        if len(sources) != len(video_ids):
            found = {v.video_id for v in sources}
            missing = [vid for vid in video_ids if vid not in found]
            raise LookupError(f"Videos not found: {missing}")

        now = datetime.now(timezone.utc)
        merged_id = f"vid_mrg_{uuid.uuid4().hex[:8]}"
        merged_tags = list(dict.fromkeys(tag for v in sources for tag in v.tags))
        total_duration = sum(v.duration_sec for v in sources)
        avg_pop = round(sum(v.base_popularity for v in sources) / len(sources) + 12.0, 2)

        merged_video = Video(
            video_id=merged_id,
            creator_id=creator_id,
            title=title or f"Merged ({' + '.join(v.video_id for v in sources)})",
            tags=merged_tags,
            duration_sec=total_duration,
            resolution=sources[0].resolution,
            bitrate_kbps=max(v.bitrate_kbps for v in sources),
            video_url=sources[0].video_url,  # Placeholder stream until real concatenation runs
            created_at=now,
            base_popularity=avg_pop,
            merged_from_ids=video_ids,
        )
        merged_playlist = Playlist(
            playlist_id=f"pl_{uuid.uuid4().hex[:8]}",
            name=merged_video.title,
            video_ids=video_ids,
            created_at=now,
        )
        self.db.save_merged_playlist(merged_video, merged_playlist)

        return merged_video, merged_playlist

    def get_feed(
        self,
        user_id: str,
        limit: int = 5,
        cursor_token: str | None = None,
        abr_mode: str = "auto",
        bandwidth_kbps: int | None = None,
    ) -> dict[str, object]:
        user = self.db.get_user(user_id)
        if not user:
            raise LookupError(f"User '{user_id}' not found.")

        cursor: FeedCursor | None = decode_cursor(cursor_token)
        ranked = self.generate_candidates(user)

        if cursor is not None:
            ranked = [
                (vid, s, reason)
                for (vid, s, reason) in ranked
                if (s < cursor.last_score) or (s == cursor.last_score and vid.video_id > cursor.last_video_id)
            ]

        page_slice = ranked[:limit]
        items: list[FeedItem] = [
            FeedItem(
                video=vid,
                score=s,
                reason=reason,
                playback=self.abr.select_rendition(vid, mode=abr_mode, bandwidth_kbps=bandwidth_kbps),
            )
            for vid, s, reason in page_slice
        ]

        next_cursor: str | None = None
        if len(ranked) > limit and items:
            last_item = items[-1]
            next_cursor = encode_cursor(
                FeedCursor(
                    last_score=last_item.score,
                    last_video_id=last_item.video.video_id,
                    page_number=(cursor.page_number + 1) if cursor else 2,
                )
            )

        return {
            "user_id": user_id,
            "count": len(items),
            "next_cursor": next_cursor,
            "items": items,
        }
