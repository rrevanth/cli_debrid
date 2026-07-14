"""
Read-only pack validation via the debrid cache file list (NO torrent adds).

When the release-name parser can't tell whether a result is a real multi-episode
season pack (e.g. a generically-named "S01" folder), this inspects the torrent's
ACTUAL files through Torbox's `checkcached?list_files=true` endpoint — a read-only
cache query that does NOT add the torrent or consume download slots — and reports
episode coverage, per-file resolution, and sizes so the filter can validate by the
real contents instead of the name alone.
"""
import re
import logging

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

from utilities.settings import get_setting

_VIDEO_EXT = ('.mkv', '.mp4', '.avi', '.m4v', '.ts', '.wmv', '.mov', '.flv', '.webm', '.mpg', '.mpeg')
# Ordered high -> low; first match wins.
_RES_PATTERNS = [
    ('2160p', re.compile(r'(?:2160p|\buhd\b|\b4k\b|\b2160\b)', re.I)),
    ('1080p', re.compile(r'(?:1080p|\b1080\b)', re.I)),
    ('720p',  re.compile(r'(?:720p|\b720\b)', re.I)),
    ('480p',  re.compile(r'(?:480p|\b480\b|dvdrip|\bsd\b)', re.I)),
]
_EP_SXXEXX = re.compile(r's(\d{1,2})[\s._-]*e(\d{1,3})', re.I)
_SAMPLE = re.compile(r'(?<![a-z0-9])sample(?![a-z0-9])', re.I)

# Per-process cache: info_hash -> files list (or None if not cached / error).
_files_cache = {}


def _resolution_of(name):
    for label, pat in _RES_PATTERNS:
        if pat.search(name):
            return label
    return None


def get_cached_files(info_hash):
    """
    Return the file list [{name, size}, ...] for a torrent that is cached on Torbox,
    or None if it's not cached / unavailable / errored. READ-ONLY: uses checkcached,
    which does NOT add the torrent to the account.
    """
    if not info_hash or requests is None:
        return None
    ih = info_hash.strip().lower()
    if ih in _files_cache:
        return _files_cache[ih]
    api_key = get_setting('Debrid Provider', 'api_key', '')
    if not api_key:
        _files_cache[ih] = None
        return None
    try:
        r = requests.get(
            "https://api.torbox.app/v1/api/torrents/checkcached",
            headers={'Authorization': f'Bearer {api_key}'},
            params={'hash': ih, 'format': 'object', 'list_files': 'true'},
            timeout=15,
        )
        if r.status_code != 200:
            _files_cache[ih] = None
            return None
        data = (r.json() or {}).get('data') or {}
        entry = None
        if isinstance(data, dict):
            entry = data.get(ih) or data.get(info_hash)
            if entry is None and 'files' in data:
                entry = data
        files = (entry or {}).get('files') if entry else None
        files = files or [] if entry else None
        _files_cache[ih] = files
        return files
    except Exception as e:
        logging.debug(f"[pack_file_check] checkcached error for {ih}: {e}")
        _files_cache[ih] = None
        return None


def inspect(info_hash, target_season=None, min_size_gb=0.0):
    """
    Inspect a cached torrent's ACTUAL video files.

    Returns None if the torrent isn't cached (unknown -> caller should fall back to
    name-based logic). Otherwise returns a dict of real facts:
        cached, video_count, is_pack, season_episode_numbers, season_episode_count,
        resolution_counts (e.g. {'1080p': 12}), any_resolution_tagged, size_ok_files
    """
    files = get_cached_files(info_hash)
    if files is None:
        return None

    videos = []
    for f in files:
        name = str(f.get('name') or f.get('n') or f.get('path') or '')
        if not name.lower().endswith(_VIDEO_EXT):
            continue
        if _SAMPLE.search(name):
            continue
        size_b = f.get('size') or f.get('s') or 0
        try:
            size_b = int(size_b)
        except Exception:
            size_b = 0
        videos.append((name, size_b))

    season_eps = set()
    res_counts = {}
    for name, _size in videos:
        m = _EP_SXXEXX.search(name)
        if m:
            if target_season is None or int(m.group(1)) == int(target_season):
                season_eps.add(int(m.group(2)))
        res = _resolution_of(name)
        if res:
            res_counts[res] = res_counts.get(res, 0) + 1

    min_bytes = float(min_size_gb) * (1024 ** 3) if min_size_gb else 0
    size_ok = sum(1 for _n, s in videos if s and s >= min_bytes)

    return {
        'cached': True,
        'video_count': len(videos),
        'is_pack': len(videos) >= 2,
        'season_episode_numbers': sorted(season_eps),
        'season_episode_count': len(season_eps),
        'resolution_counts': res_counts,
        'any_resolution_tagged': bool(res_counts),
        'size_ok_files': size_ok,
    }
