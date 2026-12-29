"""Movie posters from TMDB (themoviedb.org).

Needs a TMDB "API Read Access Token" in the TMDB_TOKEN environment variable.
Without it, lookups are skipped and the app shows its generated poster tiles.

Only the poster *path* is stored (e.g. "/abc123.jpg"); images are loaded
straight from TMDB's image server.
"""
import json
import os
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p/"
TIMEOUT = 8


class LookupError_(Exception):
    """Network/auth problem: worth retrying later (unlike 'no match')."""


def _saved_windows_token():
    """`setx TMDB_TOKEN ...` only reaches terminals opened afterwards, so also
    read the saved value directly from the Windows user environment."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, "TMDB_TOKEN")[0])
    except (ImportError, OSError):
        return ""


def token():
    return (os.environ.get("TMDB_TOKEN") or _saved_windows_token()).strip()


def enabled():
    return bool(token())


def image_url(path, size="w342"):
    return f"{IMAGE_BASE}{size}{path}" if path else None


def _get(endpoint, params=None):
    url = f"{API}{endpoint}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token()}",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise LookupError_(f"TMDB returned {e.code}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LookupError_(str(e)) from e


def _norm(title):
    """'Star Wars: Episode II – Attack of the Clones' -> 'star wars episode ii attack of the clones'"""
    title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _year(result):
    date = result.get("release_date") or ""
    return int(date[:4]) if date[:4].isdigit() else None


def _best(results, title, year):
    """Pick the most likely match: exact title + year, then year, then title."""
    results = [r for r in results if r.get("poster_path")]
    if not results:
        return None
    want = _norm(title)

    def score(r):
        same_title = want in (_norm(r.get("title", "")), _norm(r.get("original_title", "")))
        same_year = year is not None and _year(r) is not None and abs(_year(r) - year) <= 1
        return (same_title and same_year, same_year, same_title)

    # max() keeps TMDB's popularity order for ties.
    return max(results, key=score)


def search(title, year=None):
    """Return {'tmdb_id', 'poster_path'} or None if TMDB has no match.

    Raises LookupError_ on network/auth problems.
    """
    params = {"query": title, "include_adult": "false"}
    if year:
        data = _get("/search/movie", {**params, "year": year}) or {}
        hit = _best(data.get("results", []), title, year)
        if hit:
            return {"tmdb_id": hit["id"], "poster_path": hit["poster_path"]}
    data = _get("/search/movie", params) or {}
    hit = _best(data.get("results", []), title, year)
    return {"tmdb_id": hit["id"], "poster_path": hit["poster_path"]} if hit else None


def suggest(query, limit=8):
    """Films matching what you've typed so far, most relevant first.

    Returns a list of {'tmdb_id', 'title', 'year', 'poster_path', 'original_title'}.
    Raises LookupError_ on network/auth problems.
    """
    query = (query or "").strip()
    if len(query) < 2:
        return []
    data = _get("/search/movie", {"query": query, "include_adult": "false"}) or {}
    want = _norm(query)

    def rank(r):
        # Like Letterboxd: titles that start with what you typed first, then the
        # films people actually watch (popularity), not obscure exact matches.
        names = (_norm(r.get("title", "")), _norm(r.get("original_title", "")))
        starts = any(n.startswith(want) for n in names)
        return (starts, r.get("popularity") or 0)

    out = []
    for r in sorted(data.get("results", []), key=rank, reverse=True)[:limit]:
        if not r.get("title"):
            continue
        out.append({
            "tmdb_id": r["id"],
            "title": r["title"],
            "original_title": r.get("original_title") if r.get("original_title") != r["title"] else None,
            "year": _year(r),
            "poster_path": r.get("poster_path"),
        })
    return out


def by_id(tmdb_id):
    """Look up one movie by TMDB id. Returns the same shape as search()."""
    data = _get(f"/movie/{int(tmdb_id)}")
    if not data or not data.get("poster_path"):
        return None
    return {"tmdb_id": data["id"], "poster_path": data["poster_path"],
            "title": data.get("title"), "year": _year(data)}


def parse_tmdb_ref(text):
    """Accept a TMDB id or URL like themoviedb.org/movie/438631-dune."""
    text = (text or "").strip()
    m = re.search(r"themoviedb\.org/movie/(\d+)", text) or re.fullmatch(r"(\d+)", text)
    return int(m.group(1)) if m else None


def search_many(films, workers=8):
    """Look up many (key, title, year) at once.

    Returns {key: result_or_None}; keys whose lookup failed (network) are left out.
    """
    def one(film):
        key, title, year = film
        try:
            return key, search(title, year), True
        except LookupError_:
            return key, None, False

    found = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for key, result, ok in pool.map(one, films):
            if ok:
                found[key] = result
    return found
