from models import AbrSelection, Video

class AbrMetadataSelector:
    def select_rendition(self, video: Video, mode: str = 'auto', bandwidth_kbps: int | None = None) -> AbrSelection:
        mode = mode.lower().strip()
        if mode not in {'auto', 'low', 'medium', 'high'}:
            raise ValueError('Unsupported playback mode.')
        return AbrSelection(video.video_id, mode, video.resolution, video.bitrate_kbps,
                            video.video_url, 'Source passthrough; metadata is illustrative. No alternate encoded renditions are available.')
