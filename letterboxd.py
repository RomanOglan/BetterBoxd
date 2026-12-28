"""Read a Letterboxd data export.

Letterboxd (Settings -> Data -> Export your data) gives you a .zip of CSV
files. Two of them matter here:

  ratings.csv  Date, Name, Year, Letterboxd URI, Rating   (0.5 - 5 stars)
  watched.csv  Date, Name, Year, Letterboxd URI           (every logged film)

Films in watched.csv but not in ratings.csv were logged without a rating.
"""
import csv
import io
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


def film_key(title, year):
    return (title.strip().lower(), year)


def read_files(files):
    """Parse uploaded files into (rated, unrated) lists of film dicts.

    `files` is a list of (filename, bytes). Accepts the export .zip, or
    ratings.csv / watched.csv uploaded directly.
    """
    ratings_text = watched_text = None

    for name, raw in files:
        lower = name.lower()
        if lower.endswith(".zip"):
            try:
                archive = zipfile.ZipFile(io.BytesIO(raw))
            except zipfile.BadZipFile:
                raise ExportError("That .zip file couldn't be opened.")
            # Use the top-level files; the export also has deleted/ and likes/ folders.
            for member in archive.namelist():
                if member == "ratings.csv":
                    ratings_text = _decode(archive.read(member))
                elif member == "watched.csv":
                    watched_text = _decode(archive.read(member))
        elif lower.endswith(".csv"):
            text = _decode(raw)
            header = text.split("\n", 1)[0]
            if "Rating" in header:
                ratings_text = text
            else:
                watched_text = text

    if ratings_text is None and watched_text is None:
        raise ExportError("Couldn't find ratings.csv or watched.csv. Upload the .zip from Letterboxd.")

    rated, seen = [], set()
    for row in _rows(ratings_text) if ratings_text else []:
        film = _film(row)
        try:
            stars = float(row.get("Rating") or "")
        except ValueError:
            stars = None
        if not film or stars is None or not elo.valid_stars(stars):
            continue
        key = film_key(film["title"], film["year"])
        if key in seen:
            continue
        seen.add(key)
        film["stars"] = stars
        rated.append(film)

    unrated = []
    for row in _rows(watched_text) if watched_text else []:
        film = _film(row)
        if not film:
            continue
        key = film_key(film["title"], film["year"])
        if key in seen:
            continue
        seen.add(key)
        unrated.append(film)

    return rated, unrated
