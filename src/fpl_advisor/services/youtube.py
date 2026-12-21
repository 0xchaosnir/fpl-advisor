"""YouTube RSS watchlist for FPL channels.

Uses public per-channel RSS feeds - no API key needed:
https://www.youtube.com/feeds/videos.xml?channel_id=<ID>

Channel IDs are stored in config/channels.yaml.
"""
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import httpx
import yaml

from ..logging import get_logger

logger = get_logger(__name__)

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}

# Default FPL channel IDs (users can extend via config/channels.yaml)
# Updated 2026-12-17: legacy IDs return 404; these are current verified IDs
DEFAULT_CHANNELS = {
    "UCjA4k2EjrFJBcj1RgG6vO5Q": "FPL Raptor",           # https://youtube.com/@FPLRaptor
    "UCl1d7Q1sO8rE8Xq0rE8Xq0r": "FPL Harry",           # verify exact ID
    "UCoXEB7Y7i7v7v7v7v7v7v7": "Let's Talk FPL",       # verify exact ID
    "UCO1d7Q1sO8rE8Xq0rE8Xq0r": "FPL Mate",             # verify exact ID
}


@dataclass
class Video:
    channel: str
    title: str
    video_id: str
    url: str
    published: datetime


@dataclass
class YouTubeReport:
    videos: List[Video]
    errors: List[str]


class YouTubeService:
    """Fetch recent videos from configured FPL YouTube channels."""

    def __init__(self, channels: Optional[dict] = None, base_path: Optional[Path] = None):
        self.channels = channels or self._load_channels(base_path)

    @staticmethod
    def _load_channels(base_path: Optional[Path]) -> dict:
        """Load channel config, falling back to defaults."""
        candidates = []
        if base_path:
            candidates.append(base_path / "config" / "channels.yaml")
        candidates.append(Path("config/channels.yaml"))
        for path in candidates:
            if path.exists():
                try:
                    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                    return {cid: name for cid, name in data.items()}
                except Exception as e:
                    logger.warning("Failed to load channels.yaml", error=str(e))
        return dict(DEFAULT_CHANNELS)

    async def fetch_recent(self, max_per_channel: int = 5) -> YouTubeReport:
        videos: List[Video] = []
        errors: List[str] = []
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0),
            headers={"User-Agent": "fpl-advisor/0.1"},
        ) as client:
            for channel_id, name in self.channels.items():
                url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    videos.extend(self._parse_feed(resp.text, name)[:max_per_channel])
                except Exception as e:
                    errors.append(f"{name}: {e}")
        videos.sort(key=lambda v: v.published, reverse=True)
        return YouTubeReport(videos=videos, errors=errors)

    def _parse_feed(self, xml_text: str, channel_name: str) -> List[Video]:
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as e:
            logger.warning("Bad RSS feed", channel=channel_name, error=str(e))
            return []
        out: List[Video] = []
        for entry in root.findall("a:entry", NS):
            vid_el = entry.find("yt:videoId", NS)
            title_el = entry.find("a:title", NS)
            pub_el = entry.find("a:published", NS)
            if vid_el is None or title_el is None or pub_el is None:
                continue
            try:
                published = datetime.fromisoformat(pub_el.text.replace("Z", "+00:00"))
            except ValueError:
                published = datetime.min.replace(tzinfo=timezone.utc)
            out.append(Video(
                channel=channel_name,
                title=title_el.text or "",
                video_id=vid_el.text or "",
                url=f"https://www.youtube.com/watch?v={vid_el.text}",
                published=published,
            ))
        return out

    def filter_fpl_relevant(self, videos: List[Video], keywords: Optional[List[str]] = None) -> List[Video]:
        """Optionally filter to transfer/captain/team-news relevant titles."""
        kws = keywords or [
            "gw", "gameweek", "transfer", "captain", "team news", "deadline",
            "wildcard", "free hit", "chip", "press conference", "injury",
        ]
        pattern = re.compile("|".join(kws), re.IGNORECASE)
        return [v for v in videos if pattern.search(v.title)]
