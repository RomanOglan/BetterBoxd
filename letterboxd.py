"""Read a Letterboxd data export.

Letterboxd (Settings -> Data -> Export your data) gives you a .zip of CSV
files. Two of them matter here:

  ratings.csv  Date, Name, Year, Letterboxd URI, Rating   (0.5 - 5 stars)
  watched.csv  Date, Name, Year, Letterboxd URI           (every logged film)

Films in watched.csv but not in ratings.csv were logged without a rating.
"""
import csv
import html
import io
import re
import zipfile

import elo


class ExportError(ValueError):
    """The uploaded file isn't a usable Letterboxd export."""


def _rows(text):
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "Name" not in reader.fieldnames:
        raise ExportError("That CSV doesn't look like a Letterboxd export (no “Name” column).")
    return list(reader)


def _decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ExportError("Couldn't read the file as text. Upload the .zip or the CSV from Letterboxd.")


def _film(row):
    title = (row.get("Name") or "").strip()
    if not title:
        return None
    try:
        year = int(row.get("Year") or "")
    except ValueError:
        year = None
    return {
        "title": title,
        "year": year,
        "uri": (row.get("Letterboxd URI") or "").strip() or None,
    }


def _date(text):
    """'2025-08-12' -> '2025-08-12' (validated), anything else -> None."""
    text = (text or "").strip()[:10]
    if len(text) == 10 and text[4] == "-" and text[7] == "-" and text.replace("-", "").isdigit():
        return text
    return None


def clean_review(text):
    """Letterboxd review text -> plain text with paragraph breaks kept.

    The export keeps the little HTML Letterboxd allows (<i>, <b>, <br />,
    links, &amp; entities). Line breaks are kept; other tags are dropped.
    """
    text = (text or "").replace("\r\n", "\n")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>\s*<p[^>]*>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() or None


def film_key(title, year):
    return (title.strip().lower(), year)


# Which file a rating came from; on the same date the later source wins.
_SOURCES = {"diary": 1, "reviews": 2, "ratings": 3}


def _kind(name, header):
    """Work out which export file this is, by name first, then by its columns."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for kind in ("ratings", "watched", "diary", "reviews"):
        if base.startswith(kind):
            return kind
    if "Review" in header:
        return "reviews"
    if "Watched Date" in header:
        return "diary"
    if "Rating" in header:
        return "ratings"
    return "watched"


def read_files(files):
    """Parse uploaded files into (rated, unrated) lists of film dicts.

    `files` is a list of (filename, bytes). Accepts the export .zip, or the
    CSVs uploaded directly (ratings.csv, watched.csv, and optionally
    diary.csv / reviews.csv).

    A film can appear several times (a rewatch logged in the diary with a
    different rating, or the same film in ratings.csv and diary.csv). Only its
    most recent rating is kept, so every film comes out exactly once.
    """
    texts = []  # (kind, csv text)

    for name, raw in files:
        lower = name.lower()
        if lower.endswith(".zip"):
            try:
                archive = zipfile.ZipFile(io.BytesIO(raw))
            except zipfile.BadZipFile:
                raise ExportError("That .zip file couldn't be opened.")
            # Only top-level files; the export also has deleted/ and likes/ folders.
            for member in archive.namelist():
                if member in ("ratings.csv", "watched.csv", "diary.csv", "reviews.csv"):
                    texts.append((member[:-4], _decode(archive.read(member))))
        elif lower.endswith(".csv"):
            text = _decode(raw)
            texts.append((_kind(name, text.splitlines()[0] if text else ""), text))

    if not any(kind in ("ratings", "watched", "diary", "reviews") for kind, _ in texts):
        raise ExportError("Couldn't find ratings.csv or watched.csv. Upload the .zip from Letterboxd.")

    latest = {}   # film key -> (date, source rank, stars)
    films = {}    # film key -> film dict (title, year, uri), first seen wins
    watched = {}  # film key -> earliest date you logged watching it
    rated_on = {} # film key -> earliest rating date (fallback watch date)
    reviews = {}  # film key -> (sort date, review text, date written), newest wins
    for kind, text in texts:
        for row in _rows(text):
            film = _film(row)
            if not film:
                continue
            key = film_key(film["title"], film["year"])
            if kind in ("diary", "reviews"):
                film["uri"] = None  # these link to the log entry, not the film
            known = films.setdefault(key, film)
            if not known["uri"] and film["uri"]:
                known["uri"] = film["uri"]
            # When you watched it: diary "Watched Date", else the date logged.
            day = _date(row.get("Watched Date")) or _date(row.get("Date"))
            if day:
                bucket = rated_on if kind == "ratings" else watched
                if key not in bucket or day < bucket[key]:
                    bucket[key] = day
            if kind == "reviews":
                review = clean_review(row.get("Review"))
                written = _date(row.get("Date"))
                when = _date(row.get("Watched Date")) or written or ""
                if review and (key not in reviews or when >= reviews[key][0]):
                    reviews[key] = (when, review, written)
            if kind == "watched":
                continue
            try:
                stars = float(row.get("Rating") or "")
            except ValueError:
                continue
            if not elo.valid_stars(stars):
                continue
            stamp = ((row.get("Date") or "").strip(), _SOURCES[kind])
            if key not in latest or stamp >= latest[key][:2]:
                latest[key] = (*stamp, stars)

    rated, unrated = [], []
    for key, film in films.items():
        film["watched_on"] = watched.get(key) or rated_on.get(key)
        film["review"] = reviews[key][1] if key in reviews else None
        film["reviewed_on"] = reviews[key][2] if key in reviews else None
        if key in latest:
            rated.append({**film, "stars": latest[key][2]})
        else:
            unrated.append(film)
    return rated, unrated
