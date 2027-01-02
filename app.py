import math
import os
import random
import secrets
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import click
from markupsafe import Markup, escape
from flask import (Flask, flash, g, has_request_context, jsonify, make_response, redirect,
                   render_template, request, session, url_for)
from flask_sqlalchemy import SQLAlchemy
from flask_sqlalchemy.session import Session
from sqlalchemy import create_engine, func, or_, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

import elo
import letterboxd
import posters


class LibrarySession(Session):
    """Sends every query to the signed-in account's own library file.

    Accounts live in accounts.db; everything else (films, matches, lists) is in
    one file per account, so one account's queries can't reach another's films.
    """

    def get_bind(self, mapper=None, clause=None, bind=None, **kwargs):
        if bind is None and (mapper is None or mapper.class_ is not Account):
            library = g.get("library")
            if library is None:
                raise RuntimeError("No account is signed in, so there is no library to read.")
            return library
        return super().get_bind(mapper=mapper, clause=clause, bind=bind, **kwargs)


db = SQLAlchemy(session_options={"class_": LibrarySession})
app = Flask(__name__)
# The library from before accounts existed. Accounts, other libraries and the
# secret key are kept in the same folder as it.
ORIGINAL_LIBRARY = Path(app.instance_path) / (
    make_url(os.environ.get("MOVIE_RANKER_DB", "sqlite:///Movie.db")).database)
DATA_DIR = ORIGINAL_LIBRARY.parent
DATA_DIR.mkdir(parents=True, exist_ok=True)


def secret_key():
    """The key that signs login cookies: random, made once, kept out of git."""
    path = DATA_DIR / "secret_key"
    if not path.exists():
        # Write it fully under another name first, so a second server process
        # starting at the same moment never reads half a key.
        draft = DATA_DIR / f"secret_key.{secrets.token_hex(4)}"
        with open(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_hex(32))
        try:
            os.link(draft, path)  # fails if the other process got there first
        except OSError:
            if not path.exists():  # a disk without hard links
                os.replace(draft, path)
        draft.unlink(missing_ok=True)
    return path.read_text().strip()


app.config["SQLALCHEMY_BINDS"] = {
    "accounts": URL.create("sqlite", database=str(DATA_DIR / "accounts.db"))}
app.config["SECRET_KEY"] = secret_key()
# Its own name, so other apps on the same home server don't overwrite it.
app.config["SESSION_COOKIE_NAME"] = "betterboxd_session"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"  # other sites can't submit forms as you
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=90)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # Letterboxd exports are small
db.init_app(app)

# How many matches a freshly added (or re-rated) movie plays to find its spot.
# Each placement match roughly halves where it could belong, and 7 halvings
# narrow ~128 films down to one spot. Smaller lists play fewer.
PLACEMENT_MATCHES = 7
# Used for the "how long will re-ranking take" estimate.
SECONDS_PER_MATCH = 5
RERANK_OPTIONS = (1, 2)
# A "session" is a run of matches with no break longer than this. Within a
# session the same two films never meet twice; across sessions they can.
SESSION_GAP = timedelta(minutes=30)
# Most picks are close in rating; this share reaches for a much higher or
# lower rated film instead, so big misrankings get caught too.
EXPLORE_CHANCE = 0.15
# Films from before accounts existed belong to this account.
OWNER_NAME = os.environ.get("OWNER_NAME", "Roman")
# Set SIGNUPS=off to stop new accounts being created.
SIGNUPS_OPEN = os.environ.get("SIGNUPS", "on").lower() not in ("off", "0", "false", "no")
MIN_PASSWORD = 8
# Wrong passwords allowed per account and device before a pause.
MAX_LOGIN_FAILS = 8
LOGIN_PAUSE = 5 * 60  # seconds


def utcnow():
    return datetime.now(timezone.utc)


class Account(db.Model):
    """Someone who can log in. Their films are in their own library file."""

    __bind_key__ = "accounts"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(40), nullable=False)
    name_key = db.Column(db.String(80), nullable=False, unique=True)  # any-case login
    password_hash = db.Column(db.String(255), nullable=False)
    # Stored in the login cookie; changing it logs the account out everywhere.
    session_key = db.Column(db.String(64), nullable=False)
    library = db.Column(db.String(100), nullable=False, unique=True)  # file in DATA_DIR
    created = db.Column(db.DateTime, default=utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
        self.session_key = secrets.token_hex(16)


class Movie(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    year = db.Column(db.Integer, nullable=True)
    letterboxd_uri = db.Column(db.String(200), nullable=True)
    stars = db.Column(db.Float, nullable=False)  # the star rating you entered
    rating = db.Column(db.Float, nullable=False)  # current Elo, 100-3000 (5 stars starts at 2750)
    matches = db.Column(db.Integer, nullable=False, default=0)
    wins = db.Column(db.Integer, nullable=False, default=0)
    losses = db.Column(db.Integer, nullable=False, default=0)
    draws = db.Column(db.Integer, nullable=False, default=0)
    created = db.Column(db.DateTime, default=utcnow)
    # When you watched it: from your Letterboxd diary on import, or the date
    # you give (default: the day you log it) when adding by hand.
    watched_on = db.Column(db.Date, nullable=True)
    import_batch_id = db.Column(db.Integer, db.ForeignKey("import_batch.id"), nullable=True)
    tmdb_id = db.Column(db.Integer, nullable=True)
    poster_path = db.Column(db.String(100), nullable=True)
    poster_checked = db.Column(db.Boolean, nullable=False, default=False)
    # Your written review: imported from Letterboxd or typed in the app.
    review = db.Column(db.Text, nullable=True)
    reviewed_on = db.Column(db.Date, nullable=True)  # when the review was written

    @property
    def starting_rating(self):
        return elo.stars_to_elo(self.stars)

    @property
    def current_stars(self):
        return elo.elo_to_stars(self.rating)

    @property
    def provisional(self):
        return self.matches < PLACEMENT_MATCHES

    def __repr__(self):
        return f"<Movie {self.title!r} {self.rating:.0f}>"


class Match(db.Model):
    """One head-to-head result. Before-ratings are kept so it can be undone."""

    id = db.Column(db.Integer, primary_key=True)
    winner_id = db.Column(db.Integer, db.ForeignKey("movie.id"), nullable=False)
    loser_id = db.Column(db.Integer, db.ForeignKey("movie.id"), nullable=False)
    winner_before = db.Column(db.Float, nullable=False)
    loser_before = db.Column(db.Float, nullable=False)
    winner_after = db.Column(db.Float, nullable=False)
    loser_after = db.Column(db.Float, nullable=False)
    played = db.Column(db.DateTime, default=utcnow)
    # A draw stores the two films as winner/loser in no particular order.
    draw = db.Column(db.Boolean, nullable=False, default=False)

    winner = db.relationship("Movie", foreign_keys=[winner_id])
    loser = db.relationship("Movie", foreign_keys=[loser_id])


class ImportBatch(db.Model):
    """One Letterboxd import, so its films can be re-ranked together."""

    id = db.Column(db.Integer, primary_key=True)
    created = db.Column(db.DateTime, default=utcnow)
    skipped = db.Column(db.Integer, nullable=False, default=0)  # already in your list
    target = db.Column(db.Integer, nullable=True)  # re-rank matches per film, if chosen

    movies = db.relationship("Movie", backref="import_batch", lazy=True)
    pending = db.relationship("PendingFilm", backref="batch", lazy=True,
                              cascade="all, delete-orphan")


class WatchlistFilm(db.Model):
    """A film you want to see. It isn't ranked; logging it takes it off the list."""

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    year = db.Column(db.Integer, nullable=True)
    tmdb_id = db.Column(db.Integer, nullable=True)
    poster_path = db.Column(db.String(100), nullable=True)
    added = db.Column(db.DateTime, default=utcnow)


class HiddenList(db.Model):
    """A list you deleted from Lists. Deleting only hides it: films in your
    diary and rankings are never touched, and a hidden watchlist keeps its films."""

    key = db.Column(db.String(20), primary_key=True)  # "watchlist" or a year like "2026"


class PendingFilm(db.Model):
    """A film from an import that needs a decision.

    - movie_id empty: logged on Letterboxd without a rating, waiting for stars.
    - movie_id set: already in your list, but Letterboxd has a different (newer)
      rating in `stars`; you choose whether to overwrite.
    """

    id = db.Column(db.Integer, primary_key=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("import_batch.id"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    year = db.Column(db.Integer, nullable=True)
    letterboxd_uri = db.Column(db.String(200), nullable=True)
    stars = db.Column(db.Float, nullable=True)
    movie_id = db.Column(db.Integer, db.ForeignKey("movie.id"), nullable=True)
    watched_on = db.Column(db.Date, nullable=True)
    review = db.Column(db.Text, nullable=True)
    reviewed_on = db.Column(db.Date, nullable=True)

    movie = db.relationship("Movie")


def migrate():
    """Add columns that newer versions introduced to an existing Movie.db."""
    existing = {row[1] for row in db.session.execute(text("PRAGMA table_info(movie)"))}
    for column, kind in (("year", "INTEGER"), ("letterboxd_uri", "VARCHAR(200)"),
                         ("import_batch_id", "INTEGER"), ("tmdb_id", "INTEGER"),
                         ("poster_path", "VARCHAR(100)"),
                         ("poster_checked", "BOOLEAN NOT NULL DEFAULT 0"),
                         ("draws", "INTEGER NOT NULL DEFAULT 0"), ("watched_on", "DATE"),
                         ("review", "TEXT"), ("reviewed_on", "DATE")):
        if column not in existing:
            db.session.execute(text(f"ALTER TABLE movie ADD COLUMN {column} {kind}"))
    existing = {row[1] for row in db.session.execute(text("PRAGMA table_info(pending_film)"))}
    for column, kind in (("stars", "FLOAT"), ("movie_id", "INTEGER"), ("watched_on", "DATE"),
                         ("review", "TEXT"), ("reviewed_on", "DATE")):
        if column not in existing:
            db.session.execute(text(f"ALTER TABLE pending_film ADD COLUMN {column} {kind}"))
    existing = {row[1] for row in db.session.execute(text("PRAGMA table_info(match)"))}
    if "draw" not in existing:
        db.session.execute(text("ALTER TABLE match ADD COLUMN draw BOOLEAN NOT NULL DEFAULT 0"))
    db.session.commit()

    # Version 1: 5 stars now starts at 2750 instead of 3000. Rescale existing
    # scores (and match history, so undo still lines up) exactly once.
    version = db.session.execute(text("PRAGMA user_version")).scalar() or 0
    if version < 1:
        for movie in Movie.query.all():
            movie.rating = elo.rescale_from_old(movie.rating)
        for m in Match.query.all():
            m.winner_before = elo.rescale_from_old(m.winner_before)
            m.winner_after = elo.rescale_from_old(m.winner_after)
            m.loser_before = elo.rescale_from_old(m.loser_before)
            m.loser_after = elo.rescale_from_old(m.loser_after)
        db.session.commit()
        db.session.execute(text("PRAGMA user_version = 1"))
        version = 1

    # Version 2: films get a watch date. Ones you added by hand count as
    # watched the day you logged them; imported ones are filled in from your
    # Letterboxd diary the next time you import.
    if version < 2:
        for movie in Movie.query.filter(Movie.watched_on.is_(None), Movie.import_batch_id.is_(None)):
            if movie.created:
                movie.watched_on = movie.created.date()
        db.session.commit()
        db.session.execute(text("PRAGMA user_version = 2"))
    db.session.commit()
    # One row per film: the database itself refuses a second copy.
    try:
        db.session.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_movie_title_year "
            "ON movie (lower(title), coalesce(year, 0))"))
        db.session.commit()
    except Exception:  # an old database that already has duplicates
        db.session.rollback()


_libraries = {}
_libraries_lock = threading.Lock()


def open_library(filename):
    """The database for one account's library, created or upgraded on first use."""
    with _libraries_lock:
        if filename not in _libraries:
            engine = create_engine(URL.create("sqlite", database=str(DATA_DIR / filename)))
            db.metadata.create_all(engine)
            with app.app_context():
                g.library = engine
                migrate()
            _libraries[filename] = engine
        return _libraries[filename]


with app.app_context():
    db.create_all(bind_key="accounts")


# ---------------------------------------------------------------- accounts

_login_fails = {}  # (name, address) -> [failures, time of the last one]


def unclaimed_library():
    """True when there are films from before accounts and nobody has an account yet."""
    return ORIGINAL_LIBRARY.exists() and Account.query.count() == 0


def sign_in(account):
    session.clear()
    session.permanent = True
    session["account"] = account.id
    session["key"] = account.session_key


@app.before_request
def require_login():
    """Every page needs an account except logging in, signing up and static files."""
    g.account = None
    if request.endpoint == "static":
        return None
    account = db.session.get(Account, session["account"]) if "account" in session else None
    if account and secrets.compare_digest(session.get("key", ""), account.session_key):
        g.account = account
        g.library = open_library(account.library)
        return None
    if request.endpoint in ("login", "signup"):
        return None
    after = request.full_path.rstrip("?") if request.method == "GET" else None
    return redirect(url_for("login", next=after if after != "/" else None))


@app.route("/login", methods=["GET", "POST"])
def login():
    after = local_url(request.values.get("next"), url_for("index"))
    if g.account:
        return redirect(after)
    if Account.query.count() == 0:
        return redirect(url_for("signup"))
    if request.method == "GET":
        return render_template("login.html", next=after, signups=SIGNUPS_OPEN)

    name = request.form.get("name", "").strip()
    attempt = (name.casefold()[:80], request.remote_addr)
    now = time.monotonic()
    for old in [k for k, (_, at) in list(_login_fails.items()) if now - at > LOGIN_PAUSE]:
        _login_fails.pop(old, None)
    fails = _login_fails.get(attempt, (0, now))[0]
    if fails >= MAX_LOGIN_FAILS:
        flash("Too many wrong passwords. Wait 5 minutes and try again.", "error")
        return render_template("login.html", next=after, name=name, signups=SIGNUPS_OPEN), 429
    account = Account.query.filter_by(name_key=name.casefold()).first()
    if not account or not check_password_hash(account.password_hash,
                                              request.form.get("password", "")):
        _login_fails[attempt] = (fails + 1, now)
        flash("That username and password don't match.", "error")
        return render_template("login.html", next=after, name=name, signups=SIGNUPS_OPEN), 401
    _login_fails.pop(attempt, None)
    sign_in(account)
    return redirect(after)


@app.route("/signup", methods=["GET", "POST"])
def signup():
    """Create an account. The very first one takes over the films that were
    here before accounts existed, and is always named OWNER_NAME."""
    if g.account:
        return redirect(url_for("index"))
    first = Account.query.count() == 0
    owner = OWNER_NAME if unclaimed_library() else None
    if not first and not SIGNUPS_OPEN:
        flash("New accounts are turned off on this server.", "error")
        return redirect(url_for("login"))
    if request.method == "GET":
        return render_template("signup.html", owner=owner, first=first, min_password=MIN_PASSWORD)

    name = owner or request.form.get("name", "").strip()
    password = request.form.get("password", "")
    error = None
    if not name or len(name) > 40:
        error = "Pick a username of up to 40 characters."
    elif len(password) < MIN_PASSWORD:
        error = f"Use a password of at least {MIN_PASSWORD} characters."
    elif password != request.form.get("confirm", ""):
        error = "The two passwords don't match."
    elif Account.query.filter_by(name_key=name.casefold()).first():
        error = "That username is taken."
    if not error:
        account = Account(name=name, name_key=name.casefold(), library=(
            ORIGINAL_LIBRARY.name if owner else f"library-{secrets.token_hex(8)}.db"))
        account.set_password(password)
        db.session.add(account)
        try:
            db.session.commit()
        except IntegrityError:  # someone else signed up at the same moment
            db.session.rollback()
            error = "Someone else just signed up with that. Try again."
    if error:
        flash(error, "error")
        return render_template("signup.html", owner=owner, first=first, name=name,
                               min_password=MIN_PASSWORD), 400
    sign_in(account)
    return redirect(url_for("index"))


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.cli.command("reset-password")
@click.argument("name")
@click.password_option()
def reset_password(name, password):
    """Set a new password for NAME and log it out on every device."""
    account = Account.query.filter_by(name_key=name.strip().casefold()).first()
    if not account:
        raise click.ClickException(f"There is no account named {name}.")
    if len(password) < MIN_PASSWORD:
        raise click.ClickException(f"Use at least {MIN_PASSWORD} characters.")
    account.set_password(password)
    db.session.commit()
    click.echo(f"Password changed for {account.name}.")


@app.template_filter("starstr")
def starstr(stars):
    """3.5 -> '★★★½'"""
    full = int(stars)
    return "★" * full + ("½" if stars - full >= 0.5 else "")


@app.template_filter("hue")
def hue(title):
    """Stable colour per title for the generated poster tiles."""
    return sum(ord(ch) * (i + 1) for i, ch in enumerate(title.lower())) % 360


@app.template_filter("record")
def record(movie):
    """Win–loss, plus draws when there are any: '3–1' or '3–1–2'."""
    text = f"{movie.wins}–{movie.losses}"
    return f"{text}–{movie.draws}" if movie.draws else text


@app.template_filter("stars_elo")
def stars_elo(stars):
    return elo.stars_to_elo(stars)


@app.template_filter("poster_url")
def poster_url(path, size="w342"):
    return posters.image_url(path, size)


def elo_mode():
    """True when the corner switch is set to show stars from each film's Elo."""
    return has_request_context() and request.cookies.get("stars") == "elo"


def shown_stars(movie):
    """The stars the switch is set to: the ones you gave it, or the half-star
    band its current Elo falls in (each ½★ is ~294 points). Pages carry both
    sets so the switch flips instantly; this is only for server-side sorting."""
    return movie.current_stars if elo_mode() else movie.stars


@app.template_global()
def dual(mine, by_elo):
    """Both versions of something star-based; CSS shows the one the switch picks."""
    if mine == by_elo:
        return mine
    return Markup(f'<span class="when-mine">{escape(mine)}</span>'
                  f'<span class="when-elo">{escape(by_elo)}</span>')


def star_summary(films):
    """Chart, average and five-star count, for your stars and for Elo stars."""
    out = {}
    for mode, get in (("mine", lambda m: m.stars), ("elo", lambda m: m.current_stars)):
        counts = {s / 2: 0 for s in range(1, 11)}
        for m in films:
            if get(m) in counts:
                counts[get(m)] += 1
        peak = max(counts.values(), default=0)
        out[mode] = {
            "chart": [{"stars": s, "count": n, "pct": (n / peak * 100) if peak else 0,
                       "peak": n == peak and n > 0} for s, n in counts.items()],
            "avg": (sum(get(m) for m in films) / len(films)) if films else None,
            "five": sum(1 for m in films if get(m) == 5),
        }
    return out


@app.route("/stars/toggle", methods=["POST"])
def toggle_stars():
    """Flip the switch. The page flips itself; this just remembers the choice."""
    on = request.form.get("on") == "1" if "on" in request.form else not elo_mode()
    if request.headers.get("X-Requested-With") == "fetch":
        resp = make_response("", 204)
    else:
        resp = make_response(redirect(local_url(request.form.get("next"), url_for("index"))))
    if on:
        resp.set_cookie("stars", "elo", max_age=60 * 60 * 24 * 365 * 5, samesite="Lax")
    else:
        resp.delete_cookie("stars")
    return resp


@app.context_processor
def star_mode_context():
    return {"elo_stars": elo_mode()}


@app.context_processor
def poster_context():
    account = g.get("account")
    return {"tmdb_enabled": posters.enabled(), "today": date.today().isoformat(),
            "account": account,
            "film_count": Movie.query.count() if account else 0}  # ranks show as "12/126"


def fetch_posters(movies):
    """Look up posters for movies not checked yet. Returns how many were found.

    Quietly does nothing without a TMDB token; network failures are left
    unchecked so they're retried next time.
    """
    if not posters.enabled():
        return 0
    todo = {m.id: m for m in movies if not m.poster_checked}
    if not todo:
        return 0
    results = posters.search_many([(m.id, m.title, m.year) for m in todo.values()])
    found = 0
    for movie_id, hit in results.items():
        movie = todo[movie_id]
        movie.poster_checked = True
        if hit:
            movie.tmdb_id, movie.poster_path = hit["tmdb_id"], hit["poster_path"]
            found += 1
    db.session.commit()
    return found


@app.template_filter("duration")
def duration(seconds):
    """Rough, friendly duration: 'under a minute', 'about 6 minutes', 'about 1 hr 10 min'."""
    if seconds < 60:
        return "under a minute"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"about {minutes} minute{'s' if minutes != 1 else ''}"
    hours, minutes = divmod(minutes, 60)
    return f"about {hours} hr {minutes} min" if minutes else f"about {hours} hr"


# ---------------------------------------------------------------- matchmaking

def calibration_rounds():
    """Placement matches for a new movie: up to 7, fewer for a small list.

    About log2(films) + 1 matches places a film among the others, so 10 films
    need 5 and you never face more than everyone else once.
    """
    others = Movie.query.count() - 1
    if others < 1:
        return 1
    return max(1, min(PLACEMENT_MATCHES, math.ceil(math.log2(others + 1)) + 1, others))


def opponents_faced(movie_id):
    """{opponent_id: times played} for one movie, in a single query."""
    counts = {}
    rows = Match.query.with_entities(Match.winner_id, Match.loser_id).filter(
        or_(Match.winner_id == movie_id, Match.loser_id == movie_id)
    )
    for w, l in rows:
        other = l if w == movie_id else w
        counts[other] = counts.get(other, 0) + 1
    return counts


def shuffled(a, b):
    pair = [a, b]
    random.shuffle(pair)  # don't always put the same movie on the left
    return tuple(pair)


def current_session():
    """Matches in the current session: newest first, back to the first break
    longer than SESSION_GAP. Empty if the last match was a while ago."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    session, newer = [], now
    for m in Match.query.order_by(Match.id.desc()).limit(1000):
        played = m.played.replace(tzinfo=None) if m.played else newer
        if newer - played > SESSION_GAP:
            break
        session.append(m)
        newer = played
    return session


def session_state(avoid=()):
    """(pairs already played this session, films to rest right now, films played this session)."""
    session = current_session()
    pairs = {frozenset((m.winner_id, m.loser_id)) for m in session}
    seen = {i for m in session for i in (m.winner_id, m.loser_id)}
    recent = set(avoid)
    if session:  # the films from the match you just played
        recent |= {session[0].winner_id, session[0].loser_id}
    return pairs, recent, seen


def choose_opponent(focus, everyone, pairs, recent, preferred=()):
    """Pick focus's opponent without repeating a matchup this session.

    Tries, in order: preferred films (e.g. ones that still need a match),
    then anyone, always skipping films focus already met this session and
    films just shown. Usually picks among the closest ratings, so a session
    works outward through films near the same rating; now and then it picks
    a much higher or lower rated film instead.
    """
    preferred_ids = {m.id for m in preferred}
    fresh = [m for m in everyone if frozenset((focus.id, m.id)) not in pairs]
    tiers = (
        [m for m in fresh if m.id in preferred_ids and m.id not in recent],
        [m for m in fresh if m.id in preferred_ids],
        [m for m in fresh if m.id not in recent],
        fresh,
        [m for m in everyone if m.id not in recent],  # met everyone already this session
        everyone,
    )
    for tier in tiers:
        if not tier:
            continue
        tier = sorted(tier, key=lambda o: abs(o.rating - focus.rating))
        if len(tier) >= 8 and random.random() < EXPLORE_CHANCE:
            return random.choice(tier[len(tier) // 2:])  # a far-off rating
        return random.choice(tier[:3])
    return None


def pick_pair(focus=None, avoid=()):
    """Next match for free play (focus=None) or placement (focus = the film
    being placed). Returns (movie_a, movie_b) or None."""
    movies = Movie.query.all()
    if len(movies) < 2:
        return None
    pairs, recent, seen = session_state(avoid)

    settled = ()
    placing = [m for m in movies if m.provisional and m.id not in avoid]
    if focus is None and placing:
        # Films still "Placing" (under 7 matches) come first: every match has one
        # of them until they're all placed, fewest matches first, against films
        # that are already settled where possible.
        fewest = min(m.matches for m in placing)
        focus = random.choice([m for m in placing if m.matches == fewest])
        recent = recent - {focus.id}
        settled = [m for m in movies if not m.provisional]
    elif focus is None:
        # Prefer films not played yet this session, then the least-played.
        pool = ([m for m in movies if m.id not in seen and m.id not in recent]
                or [m for m in movies if m.id not in recent] or movies)
        fewest = min(m.matches for m in pool)
        focus = random.choice([m for m in pool if m.matches <= fewest + 2])
    else:
        recent = recent - {focus.id}  # placement keeps the same film on purpose

    everyone = [m for m in movies if m.id != focus.id]
    opponent = choose_opponent(focus, everyone, pairs, recent, preferred=settled)
    return shuffled(focus, opponent) if opponent else None


def placement_results(focus, round_no):
    """This placement's results so far, oldest first: [(opponent, +1 win / -1 loss / 0 draw)].

    A re-rated film keeps its old match history, so only the latest
    round_no - 1 matches belong to the placement in progress.
    """
    if not round_no or round_no < 2:
        return []
    rows = (Match.query.filter(or_(Match.winner_id == focus.id, Match.loser_id == focus.id))
            .order_by(Match.id.desc()).limit(round_no - 1).all())
    results = []
    for m in reversed(rows):
        if m.draw:
            outcome = 0
        else:
            outcome = 1 if m.winner_id == focus.id else -1
        results.append((m.loser if m.winner_id == focus.id else m.winner, outcome))
    return results


def placement_opponent(focus, round_no, avoid=()):
    """Pick the next placement opponent for the film being placed.

    Works like a guessing game with higher/lower answers:
    - First match: a film right next to its current score.
    - Only wins so far (or only losses): keep climbing (or dropping) from its
      current score, skipping further each time the streak goes on
      (1, 2, 4, 8... films), in case its star rating was well off.
    - Mixed results: the film it beat and the film that beat it box it in;
      pick the film in the middle of that range, halving it each time.
    Never repeats an opponent within the placement, and never picks a random
    far-off film like free play does.
    """
    results = placement_results(focus, round_no)
    faced = {opp.id for opp, _ in results}
    others = [m for m in Movie.query.all() if m.id != focus.id]
    pool = [m for m in others if m.id not in faced and m.id not in avoid]
    pool = pool or [m for m in others if m.id not in faced] or others
    if not pool:
        return None

    beat = [opp.rating for opp, r in results if r == 1]
    lost = [opp.rating for opp, r in results if r == -1]
    lo = max(beat) if beat else None   # it's better than this
    hi = min(lost) if lost else None   # it's worse than this

    by_rating = sorted(pool, key=lambda m: m.rating)
    if lo is not None and hi is not None:
        window = [m for m in by_rating if lo < m.rating < hi]
        if window:
            return window[len(window) // 2]  # halve the range
        return min(pool, key=lambda m: abs(m.rating - focus.rating))  # inconsistent picks

    # Length of the current run of wins (or losses) at the end.
    streak, last = 0, results[-1][1] if results else 0
    for _, r in reversed(results):
        if r != last or r == 0:
            break
        streak += 1

    if last == 1 and hi is None:      # only wins: look higher
        side = [m for m in by_rating if m.rating > focus.rating]
    elif last == -1 and lo is None:   # only losses: look lower
        side = sorted((m for m in by_rating if m.rating < focus.rating),
                      key=lambda m: -m.rating)
    else:                             # first match, or only draws
        closest = sorted(pool, key=lambda m: abs(m.rating - focus.rating))
        return random.choice(closest[:2])
    if not side:  # already at the very top (or bottom)
        return min(pool, key=lambda m: abs(m.rating - focus.rating))
    step = 2 ** max(0, streak - 1) - 1  # 0, 1, 3, 7... films past the next one
    return side[min(step, len(side) - 1)]


def settle_placement(focus, rounds):
    """After the last placement match, make the score agree with your picks.

    Elo moves in fixed-size steps, so a film can finish above a film that beat
    it (or below one it beat). If so, put it between the best film it beat and
    the worst film that beat it. The change is saved as part of the last match,
    so Undo still restores everything.
    """
    results = placement_results(focus, rounds + 1)
    beat = [opp.rating for opp, r in results if r == 1]
    lost = [opp.rating for opp, r in results if r == -1]
    lo = max(beat) if beat else None
    hi = min(lost) if lost else None
    if lo is not None and hi is not None and lo >= hi:
        return  # contradictory picks: leave it to Elo
    new = focus.rating
    if hi is not None and new >= hi:
        new = (lo + hi) / 2 if lo is not None else hi - 15
    elif lo is not None and new <= lo:
        new = (lo + hi) / 2 if hi is not None else lo + 15
    new = elo.clamp(new)
    if new == focus.rating:
        return
    last = (Match.query.filter(or_(Match.winner_id == focus.id, Match.loser_id == focus.id))
            .order_by(Match.id.desc()).first())
    if last.winner_id == focus.id:
        last.winner_after = new
    else:
        last.loser_after = new
    focus.rating = new
    db.session.commit()


def placement_pair(focus, round_no, avoid=()):
    opponent = placement_opponent(focus, round_no, avoid)
    return shuffled(focus, opponent) if opponent else None


# ---------------------------------------------------------------- re-ranking an import

def estimate_matches(film_count, per_film):
    """Each match counts for two films, so N films x k matches needs ~N*k/2 matches."""
    return math.ceil(film_count * per_film / 2)


def rerank_remaining(batch):
    """Matches still needed until every imported film has played `target` times."""
    short = sum(max(0, batch.target - m.matches) for m in batch.movies)
    return math.ceil(short / 2)


def import_progress(batch):
    """Where an import stands, for the resume list and summary page."""
    unrated = sum(1 for p in batch.pending if p.movie_id is None)
    changed = sum(1 for p in batch.pending if p.movie_id is not None)
    info = {"batch": batch, "films": len(batch.movies), "unrated": unrated,
            "changed": changed, "left": 0, "done": 0, "total": 0, "seconds": 0}
    if batch.target is None:
        info["rerank"] = "not_started"
    elif batch.target == 0:
        info["rerank"] = "dismissed"
    else:
        info["total"] = estimate_matches(len(batch.movies), batch.target)
        info["left"] = rerank_remaining(batch)
        info["done"] = max(0, info["total"] - info["left"])
        info["seconds"] = info["left"] * SECONDS_PER_MATCH
        info["rerank"] = "in_progress" if info["left"] else "done"
    can_rank = info["films"] and Movie.query.count() >= 2
    info["unfinished"] = bool(
        unrated or changed or (can_rank and info["rerank"] in ("in_progress", "not_started")))
    return info


def rerank_pair(batch, avoid=()):
    """Pair two imported films that still need matches.

    Same no-repeat rules as every other match (see choose_opponent), and it
    prefers an opponent that also still needs a match, so one pick counts
    for both films.
    """
    needy = [m for m in batch.movies if m.matches < batch.target]
    if not needy:
        return None
    pairs, recent, _ = session_state(avoid)
    pool = [m for m in needy if m.id not in recent] or needy
    fewest = min(m.matches for m in pool)
    focus = random.choice([m for m in pool if m.matches == fewest])
    everyone = [m for m in Movie.query.all() if m.id != focus.id]
    preferred = [m for m in needy if m.id != focus.id]
    opponent = choose_opponent(focus, everyone, pairs, recent, preferred)
    return shuffled(focus, opponent) if opponent else None


def record_match(winner, loser, draw=False):
    """Save a result. For a draw, winner/loser are just the two films."""
    play = elo.play_draw if draw else elo.play_match
    new_w, new_l = play(winner.rating, loser.rating, winner.matches, loser.matches)
    db.session.add(Match(
        winner_id=winner.id, loser_id=loser.id,
        winner_before=winner.rating, loser_before=loser.rating,
        winner_after=new_w, loser_after=new_l, draw=draw,
    ))
    winner.rating, loser.rating = new_w, new_l
    winner.matches += 1
    loser.matches += 1
    if draw:
        winner.draws += 1
        loser.draws += 1
    else:
        winner.wins += 1
        loser.losses += 1
    db.session.commit()


# ---------------------------------------------------------------- routes

@app.route("/")
def index():
    movies = Movie.query.order_by(Movie.rating.desc(), Movie.title).all()
    total_matches = Match.query.count()
    last_match = Match.query.order_by(Match.id.desc()).first()
    swap_id = request.args.get("swap", type=int)
    return render_template(
        "index.html",
        movies=movies,
        swap_from=db.session.get(Movie, swap_id) if swap_id else None,
        unchecked_posters=sum(1 for m in movies if not m.poster_checked),
        total_matches=total_matches,
        last_match=last_match,
    )


def parse_stars(raw):
    try:
        stars = float(raw)
    except (TypeError, ValueError):
        return None
    return stars if elo.valid_stars(stars) else None


def parse_date(raw):
    """'2025-08-12' -> date, anything else -> None (never in the future)."""
    try:
        day = date.fromisoformat((raw or "").strip()[:10])
    except ValueError:
        return None
    return day if day <= date.today() else None


def parse_year(raw):
    try:
        year = int(raw)
    except (TypeError, ValueError):
        return None
    return year if 1870 <= year <= 2100 else None


def find_existing(title, year):
    """Same title (any case) and same year; a missing year matches any year."""
    query = Movie.query.filter(func.lower(Movie.title) == title.strip().lower())
    if year is not None:
        query = query.filter(or_(Movie.year == year, Movie.year.is_(None)))
    return query.first()


def rerate(movie, stars):
    """Overwrite a film's rating: new starting score from the stars, and a fresh
    match record so placement matches move it quickly. Old matches stay in
    the history but no longer count for this film."""
    movie.stars = stars
    movie.rating = elo.stars_to_elo(stars)
    movie.matches = movie.wins = movie.losses = movie.draws = 0


def set_review(movie, raw):
    """Save a review typed in the app; it counts as written today if it changed."""
    review = parse_review(raw)
    if review != movie.review:
        movie.review = review
        movie.reviewed_on = date.today() if review else None


def local_url(url, fallback):
    """Only follow links back into this app."""
    url = url or ""
    # Browsers read "/\\site.com" as "//site.com" and ignore tabs and newlines.
    if "\\" in url or any(ord(ch) < 32 for ch in url):
        return fallback
    return url if url.startswith("/") and not url.startswith("//") else fallback


def parse_review(raw):
    """Form text -> stored review (None when blank)."""
    text = (raw or "").replace("\r\n", "\n").strip()
    return text[:20000] or None


@app.template_global()
def letterboxd_url(movie):
    """The film's Letterboxd page: the imported link, else by TMDB id, else a title search."""
    if movie.letterboxd_uri:
        return movie.letterboxd_uri
    if movie.tmdb_id:
        return f"https://letterboxd.com/tmdb/{movie.tmdb_id}/"
    return "https://letterboxd.com/search/films/" + urllib.parse.quote(movie.title) + "/"


@app.template_filter("rank")
def rank_of(movie):
    return Movie.query.filter(Movie.rating > movie.rating).count() + 1


def after_rerate(movie):
    """Send a re-rated film to placement matches (or home if it's alone)."""
    if Movie.query.count() < 2:
        flash(f"Re-rated “{movie.title}” to {movie.stars}★ ({movie.rating:.0f}).", "info")
        return redirect(url_for("index"))
    flash(f"Re-rated “{movie.title}” to {movie.stars}★ ({movie.rating:.0f}). "
          "Its old ranking is overwritten; a few matches will place it again.", "info")
    return redirect(url_for("match", focus=movie.id, round=1))


@app.route("/rerate/<int:id>", methods=["POST"])
def rerate_confirm(id):
    movie = db.get_or_404(Movie, id)
    stars = parse_stars(request.form.get("stars"))
    if stars is None:
        flash("Pick a star rating.", "error")
        return redirect(url_for("edit", id=id))
    rerate(movie, stars)
    if parse_review(request.form.get("review")):
        set_review(movie, request.form.get("review"))
    db.session.commit()
    return after_rerate(movie)


@app.route("/search")
def search_films():
    """Films matching the title being typed on the Log page (from TMDB)."""
    if not posters.enabled():
        return jsonify(enabled=False, results=[])
    try:
        hits = posters.suggest(request.args.get("q", ""))
    except posters.LookupError_:
        return jsonify(enabled=True, error="Couldn't reach TMDB.", results=[]), 502
    have = {(m.title.strip().lower(), m.year): m for m in Movie.query.all()}
    by_tmdb = {m.tmdb_id: m for m in have.values() if m.tmdb_id}
    for hit in hits:
        mine = by_tmdb.get(hit["tmdb_id"]) or have.get((hit["title"].lower(), hit["year"]))
        hit["in_list"] = bool(mine)
        hit["poster"] = posters.image_url(hit["poster_path"], "w92")
    return jsonify(enabled=True, results=hits)


@app.route("/add", methods=["GET", "POST"])
def add():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        year = parse_year(request.form.get("year"))
        stars = parse_stars(request.form.get("stars"))
        # The date can be left blank ("No date"); a form without the field means today.
        watched_on = (parse_date(request.form.get("watched_on"))
                      if "watched_on" in request.form else date.today())
        date_value = watched_on.isoformat() if watched_on else ""
        review = parse_review(request.form.get("review"))
        tmdb_id = request.form.get("tmdb_id", type=int)

        if not title:
            flash("Give the movie a title.", "error")
            return render_template("add.html", title=title, year=year, tmdb_id=tmdb_id,
                                   watched_on=date_value, review=review), 400
        if stars is None:
            flash("Pick a star rating (half stars are fine).", "error")
            return render_template("add.html", title=title, year=year, tmdb_id=tmdb_id,
                                   watched_on=date_value, review=review), 400
        exists = find_existing(title, year)
        if exists:
            # Never a second copy: offer to overwrite the existing rating instead.
            return render_template("rerate_warning.html", movie=exists, new_stars=stars,
                                   rank=rank_of(exists), source="add", review=review), 409

        movie = Movie(title=title, year=year, stars=stars, rating=elo.stars_to_elo(stars),
                      watched_on=watched_on, review=review,
                      reviewed_on=date.today() if review else None)
        if tmdb_id and posters.enabled():
            # Picked from search: use exactly that film's poster instead of guessing.
            try:
                hit = posters.by_id(tmdb_id)
            except posters.LookupError_:
                hit = None
            if hit:
                movie.tmdb_id, movie.poster_path = hit["tmdb_id"], hit["poster_path"]
                movie.poster_checked = True
        db.session.add(movie)
        db.session.commit()
        fetch_posters([movie])
        if clear_from_watchlist([movie]):
            flash(f"Took “{title}” off your watchlist.", "info")

        if Movie.query.count() < 2:
            flash(f"Added “{title}” at {movie.rating:.0f}. Add another movie to start matches.", "info")
            return redirect(url_for("index"))

        flash(f"Added “{title}” at {movie.rating:.0f}. Now a few matches to place it.", "info")
        return redirect(url_for("match", focus=movie.id, round=1))

    # "Log" from the watchlist arrives with the film already picked.
    return render_template("add.html", title=request.args.get("title", ""),
                           year=parse_year(request.args.get("year")),
                           tmdb_id=request.args.get("tmdb_id", type=int))


@app.route("/match", methods=["GET", "POST"])
def match():
    focus_id = request.values.get("focus", type=int)
    round_no = request.values.get("round", type=int)
    batch_id = request.values.get("batch", type=int)
    # Set when re-ranking a film you already have (the Match link on Rankings):
    # its rank when the round started, so the end can say where it moved.
    was = request.values.get("was", type=int)
    # Where to go when the round ends (the Diary or Edit page it started from).
    back = local_url(request.values.get("back"), "")
    focus = db.session.get(Movie, focus_id) if focus_id else None
    batch = db.session.get(ImportBatch, batch_id) if batch_id else None
    if batch and not batch.target:
        batch = None

    if request.method == "POST":
        winner = db.session.get(Movie, request.form.get("winner", type=int))
        loser = db.session.get(Movie, request.form.get("loser", type=int))
        if winner is None or loser is None or winner.id == loser.id:
            flash("That match didn't make sense, here's a new one.", "error")
            return redirect(url_for("match"))

        record_match(winner, loser, draw=bool(request.form.get("draw")))

        if batch:
            return redirect(url_for("match", batch=batch.id))
        if focus and round_no:
            if round_no >= calibration_rounds():
                settle_placement(focus, round_no)
                place = Movie.query.filter(Movie.rating > focus.rating).count() + 1
                total = Movie.query.count()
                if not was:
                    flash(f"“{focus.title}” placed at {place}/{total} ({focus.rating:.0f}).", "info")
                elif place == was:
                    flash(f"“{focus.title}” stays at {place}/{total} ({focus.rating:.0f}).", "info")
                else:
                    flash(f"“{focus.title}” moved from {was}/{total} to {place}/{total} "
                          f"({focus.rating:.0f}).", "info")
                return redirect(back or url_for("index") + f"#movie-{focus.id}")
            extra = {"was": was} if was else {}
            if back:
                extra["back"] = back
            return redirect(url_for("match", focus=focus.id, round=round_no + 1, **extra))
        return redirect(url_for("match"))

    # The pair you just skipped isn't shown again straight away.
    avoid = {int(x) for x in request.args.get("avoid", "").split(",") if x.isdigit()}
    # Hidden fields that keep the current mode going between matches.
    carry = {}
    progress = None
    # Coming back from a film's page: show the same two films again.
    pinned = [db.session.get(Movie, int(x)) for x in request.args.get("pair", "").split(",")
              if x.isdigit()]
    pinned = pinned if len(pinned) == 2 and all(pinned) and pinned[0].id != pinned[1].id else None
    if batch:
        pair = pinned or rerank_pair(batch, avoid)
        if pair is None:
            flash("Re-ranking done. Your imported films are sorted.", "info")
            return redirect(url_for("index"))
        carry = {"batch": batch.id}
        total = estimate_matches(len(batch.movies), batch.target)
        left = rerank_remaining(batch)
        progress = {"done": max(0, total - left), "total": total, "left": left}
    else:
        if focus and round_no:
            pair = pinned or placement_pair(focus, round_no, avoid)
        else:
            pair = pinned or pick_pair(focus, avoid)
        if focus and round_no:
            carry = {"focus": focus.id, "round": round_no}
            if was:
                carry["was"] = was
            if back:
                carry["back"] = back

    if pair is None:
        flash("You need at least two movies to play a match.", "error")
        return redirect(url_for("add"))

    a, b = pair
    a_wins = elo.play_match(a.rating, b.rating, a.matches, b.matches)
    b_wins = elo.play_match(b.rating, a.rating, b.matches, a.matches)
    drawn = elo.play_draw(a.rating, b.rating, a.matches, b.matches)
    outcomes = [  # (label, change for a, change for b)
        (f"{a.title} wins", a_wins[0] - a.rating, a_wins[1] - b.rating),
        ("Draw", drawn[0] - a.rating, drawn[1] - b.rating),
        (f"{b.title} wins", b_wins[1] - a.rating, b_wins[0] - b.rating),
    ]
    return render_template(
        "match.html",
        a=a, b=b, outcomes=outcomes,
        here=url_for("match", pair=f"{a.id},{b.id}", **carry),
        focus=focus, round_no=round_no,
        batch=batch, progress=progress, carry=carry,
        calibration=calibration_rounds(),
        placing_left=Movie.query.filter(Movie.matches < PLACEMENT_MATCHES).count(),
        placement_matches=PLACEMENT_MATCHES,
        seconds_per_match=SECONDS_PER_MATCH,
        expected_a=elo.expected_score(pair[0].rating, pair[1].rating),
    )


@app.route("/film/<int:id>")
def film(id):
    """A film's own page: poster, your stars, watch date and full review."""
    movie = db.get_or_404(Movie, id)
    back = local_url(request.args.get("back"), "")
    return render_template("film.html", movie=movie, rank=rank_of(movie), back=back,
                           back_to_match=back.startswith("/match"))


@app.route("/undo", methods=["POST"])
def undo():
    last = Match.query.order_by(Match.id.desc()).first()
    if last is None:
        flash("Nothing to undo.", "error")
        return redirect(url_for("index"))
    if (last.winner.rating != last.winner_after or last.loser.rating != last.loser_after
            or last.winner.matches < 1 or last.loser.matches < 1):
        flash("Can't undo that match: one of the films was re-rated or swapped since.", "error")
        return redirect(request.referrer or url_for("index"))

    last.winner.rating = last.winner_before
    last.loser.rating = last.loser_before
    last.winner.matches -= 1
    last.loser.matches -= 1
    if last.draw:
        last.winner.draws -= 1
        last.loser.draws -= 1
        flash(f"Undid the draw between “{last.winner.title}” and “{last.loser.title}”.", "info")
    else:
        last.winner.wins -= 1
        last.loser.losses -= 1
        flash(f"Undid “{last.winner.title}” over “{last.loser.title}”.", "info")
    pair_ids = [last.winner_id, last.loser_id]
    db.session.delete(last)
    db.session.commit()

    if request.form.get("from_match"):
        # Back to the same two films so you can pick again. Placement steps back
        # a round (the undone match was the previous one); re-ranking carries on.
        carry = {}
        batch_id = request.form.get("batch", type=int)
        focus_id = request.form.get("focus", type=int)
        round_no = request.form.get("round", type=int)
        if batch_id:
            carry["batch"] = batch_id
        elif focus_id and round_no and round_no > 1 and focus_id in pair_ids:
            carry.update(focus=focus_id, round=round_no - 1)
            if request.form.get("was", type=int):
                carry["was"] = request.form.get("was", type=int)
            if local_url(request.form.get("back"), ""):
                carry["back"] = request.form.get("back")
        random.shuffle(pair_ids)  # don't always put the old winner on the left
        return redirect(url_for("match", pair=f"{pair_ids[0]},{pair_ids[1]}", **carry))
    return redirect(request.referrer or url_for("index"))


@app.route("/edit/<int:id>", methods=["GET", "POST"])
def edit(id):
    movie = db.get_or_404(Movie, id)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        if title and title != movie.title:
            clash = find_existing(title, movie.year)
            if clash and clash.id != movie.id:
                flash(f"“{clash.title}” is already in your list. Re-rate that one instead.", "error")
                return render_template("edit.html", movie=movie), 409
            movie.title = title
            if not movie.tmdb_id:
                movie.poster_checked = False  # try again under the new title
        if "watched_on" in request.form:
            movie.watched_on = parse_date(request.form.get("watched_on"))
        if "review" in request.form:
            set_review(movie, request.form.get("review"))
        if request.form.get("remove_poster"):
            movie.tmdb_id = movie.poster_path = None
            movie.poster_checked = True
        tmdb_ref = request.form.get("tmdb", "").strip()
        if tmdb_ref:
            tmdb_id = posters.parse_tmdb_ref(tmdb_ref)
            if tmdb_id is None:
                flash("Paste a TMDB movie link like themoviedb.org/movie/438631-dune.", "error")
                return render_template("edit.html", movie=movie), 400
            try:
                hit = posters.by_id(tmdb_id)
            except posters.LookupError_:
                flash("Couldn't reach TMDB. Try again in a moment.", "error")
                return render_template("edit.html", movie=movie), 502
            if not hit:
                flash("TMDB has no poster for that link.", "error")
                return render_template("edit.html", movie=movie), 400
            movie.tmdb_id, movie.poster_path = hit["tmdb_id"], hit["poster_path"]
            movie.poster_checked = True
        db.session.commit()
        fetch_posters([movie])
        if request.form.get("rerate"):
            stars = parse_stars(request.form.get("stars"))
            if stars is None:
                flash("Pick a star rating to re-rate.", "error")
                return render_template("edit.html", movie=movie, rank=rank_of(movie)), 400
            rerate(movie, stars)
            db.session.commit()
            return after_rerate(movie)
        db.session.commit()
        return redirect(url_for("index"))
    return render_template("edit.html", movie=movie, rank=rank_of(movie))


@app.route("/swap", methods=["POST"])
def swap():
    """Trade two films' scores (and so their places in the rankings).

    For when the matches got it wrong and you know which belongs higher.
    Each film keeps its own stars and match record; only the scores move.
    Swapping the same two films again puts them back.
    """
    a = db.session.get(Movie, request.form.get("a", type=int))
    b = db.session.get(Movie, request.form.get("b", type=int))
    if a is None or b is None or a.id == b.id:
        flash("Pick two different films to swap.", "error")
        return redirect(url_for("index"))
    rank_a, rank_b = rank_of(a), rank_of(b)
    a.rating, b.rating = b.rating, a.rating
    db.session.commit()
    total = Movie.query.count()
    flash(f"Swapped “{a.title}” ({rank_a} → {rank_b}/{total}) and “{b.title}” ({rank_b} → {rank_a}/{total}). "
          "Swap them again to undo.", "info")
    return redirect(url_for("index") + f"#movie-{a.id}")


@app.route("/delete/<int:id>", methods=["POST"])
def delete(id):
    movie = db.get_or_404(Movie, id)
    Match.query.filter(or_(Match.winner_id == id, Match.loser_id == id)).delete()
    PendingFilm.query.filter_by(movie_id=id).delete()
    db.session.delete(movie)
    db.session.commit()
    # From the match screen ("Don't remember it"): carry on ranking.
    next_url = local_url(request.form.get("next"), "")
    if next_url:
        flash(f"Deleted “{movie.title}”. To bring it back, log it again with a star rating. "
              "Here's another match.", "info")
        return redirect(next_url)
    flash(f"Deleted “{movie.title}”.", "info")
    return redirect(url_for("index"))


@app.route("/history")
def history():
    matches = Match.query.order_by(Match.id.desc()).limit(200).all()
    return render_template("history.html", matches=matches)


# ---------------------------------------------------------------- diary

def diary_level(count):
    """Shade for a day. Films are watched far less often than code is
    committed, so even one film is clearly lit (unlike GitHub's scale)."""
    return min(count, 4)


def longest_streak(days):
    best = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev and d - prev == timedelta(days=1) else 1
        best, prev = max(best, run), d
    return best


LIST_SORTS = {
    "watched": ("Date watched", lambda m: (m.watched_on, m.title.lower()), True),
    "rank": ("Your ranking", lambda m: m.rating, True),
    "stars": ("Star rating", lambda m: (shown_stars(m), m.rating), True),
    "title": ("Title", lambda m: m.title.lower(), False),
}


def clear_from_watchlist(movies):
    """Films you've now logged come off your watchlist. Returns their titles."""
    gone = []
    items = WatchlistFilm.query.all()
    for movie in movies:
        for item in items:
            same_tmdb = item.tmdb_id and movie.tmdb_id and item.tmdb_id == movie.tmdb_id
            same_film = (item.title.strip().lower() == movie.title.strip().lower()
                         and (item.year is None or movie.year is None or item.year == movie.year))
            if (same_tmdb or same_film) and item not in gone:
                gone.append(item)
    for item in gone:
        db.session.delete(item)
    if gone:
        db.session.commit()
    return [item.title for item in gone]


def list_cards():
    """Every list for the Lists page: (visible, hidden), each a list of dicts."""
    hidden = {h.key for h in HiddenList.query.all()}
    watch = WatchlistFilm.query.order_by(WatchlistFilm.added.desc()).all()
    cards = [{"key": "watchlist", "name": "Watchlist", "url": url_for("watchlist"),
              "count": len(watch), "covers": [w.poster_path for w in watch[:5]]}]
    by_year = {}
    for m in (Movie.query.filter(Movie.watched_on.isnot(None))
              .order_by(Movie.rating.desc()).all()):
        by_year.setdefault(m.watched_on.year, []).append(m)
    for year in sorted(by_year, reverse=True):
        films = by_year[year]
        cards.append({"key": str(year), "name": f"Films I watched in {year}",
                      "url": url_for("year_list", year=year), "count": len(films),
                      "covers": [m.poster_path for m in films[:5]]})
    return ([c for c in cards if c["key"] not in hidden],
            [c for c in cards if c["key"] in hidden])


@app.route("/lists")
def lists():
    """All your lists: the watchlist and one list per year you logged films."""
    if request.args.get("year", type=int):  # old link to a year list
        return redirect(url_for("year_list", year=request.args.get("year", type=int)))
    visible, hidden = list_cards()
    return render_template("lists.html", cards=visible, hidden=hidden,
                           show_hidden=bool(request.args.get("hidden")))


@app.route("/lists/<key>/delete", methods=["POST"])
def list_delete(key):
    """Delete (hide) a list. Never removes a film from your diary or rankings."""
    if key == "watchlist" or key.isdigit():
        if not db.session.get(HiddenList, key):
            db.session.add(HiddenList(key=key))
            db.session.commit()
        name = "Watchlist" if key == "watchlist" else f"Films I watched in {key}"
        flash(f"Deleted “{name}”. Your diary and rankings are unchanged; "
              "bring it back any time from Hidden lists.", "info")
    return redirect(url_for("lists"))


@app.route("/lists/<key>/restore", methods=["POST"])
def list_restore(key):
    hidden = db.session.get(HiddenList, key)
    if hidden:
        db.session.delete(hidden)
        db.session.commit()
    return redirect(url_for("lists"))


@app.route("/lists/<int:year>")
def year_list(year):
    """Every film you watched in a year, as a poster grid with its rank that year."""
    films = [m for m in Movie.query.filter(Movie.watched_on.isnot(None)).all()
             if m.watched_on.year == year]
    if not films:
        flash(f"You haven't logged any films watched in {year}.", "error")
        return redirect(url_for("lists"))
    sort = request.args.get("sort") if request.args.get("sort") in LIST_SORTS else "watched"
    in_year = {m.id: i for i, m in enumerate(sorted(films, key=lambda m: -m.rating), start=1)}
    _, key, reverse = LIST_SORTS[sort]
    films.sort(key=key, reverse=reverse)
    return render_template(
        "list_year.html", films=films, year=year, sort=sort, in_year=in_year,
        sorts={k: v[0] for k, v in LIST_SORTS.items()}, summary=star_summary(films),
    )


@app.route("/lists/watchlist")
def watchlist():
    items = WatchlistFilm.query.order_by(WatchlistFilm.added.desc()).all()
    ranked = {(m.title.strip().lower(), m.year) for m in Movie.query.all()}
    return render_template("watchlist.html", items=items,
                           hidden=bool(db.session.get(HiddenList, "watchlist")), ranked=ranked)


@app.route("/lists/watchlist/add", methods=["POST"])
def watchlist_add():
    tmdb_id = request.form.get("tmdb_id", type=int)
    title = request.form.get("title", "").strip()
    year = parse_year(request.form.get("year"))
    poster_path = None
    if tmdb_id and posters.enabled():
        try:
            hit = posters.by_id(tmdb_id)
        except posters.LookupError_:
            hit = None
        if hit:
            title = hit.get("title") or title
            year = hit.get("year") or year
            poster_path = hit["poster_path"]
    if not title:
        flash("Search for a film to add it to your watchlist.", "error")
        return redirect(url_for("watchlist"))
    dupe = next((w for w in WatchlistFilm.query.all()
                 if (tmdb_id and w.tmdb_id == tmdb_id)
                 or (w.title.lower() == title.lower() and (w.year == year or not year or not w.year))),
                None)
    if dupe:
        flash(f"“{title}” is already on your watchlist.", "info")
        return redirect(url_for("watchlist"))
    db.session.add(WatchlistFilm(title=title, year=year, tmdb_id=tmdb_id, poster_path=poster_path))
    db.session.commit()
    seen = find_existing(title, year)
    note = " You've already ranked it, so this is a rewatch." if seen else ""
    flash(f"Added “{title}” to your watchlist.{note}", "info")
    return redirect(url_for("watchlist"))


@app.route("/lists/watchlist/<int:id>/remove", methods=["POST"])
def watchlist_remove(id):
    item = db.get_or_404(WatchlistFilm, id)
    db.session.delete(item)
    db.session.commit()
    flash(f"Removed “{item.title}” from your watchlist.", "info")
    return redirect(url_for("watchlist"))


@app.route("/diary")
def diary():
    dated = Movie.query.filter(Movie.watched_on.isnot(None)).all()
    undated = Movie.query.filter(Movie.watched_on.is_(None)).count()
    years = sorted({m.watched_on.year for m in dated}, reverse=True)
    today = date.today()
    # Always one calendar year; with no year chosen, the newest year you watched in.
    year = request.args.get("year", type=int)
    if not year or not 1888 <= year <= today.year:
        year = years[0] if years else today.year
    start, year_end = date(year, 1, 1), date(year, 12, 31)
    end = min(year_end, today)
    label = str(year)

    by_day = {}
    for m in dated:
        if start <= m.watched_on <= end:
            by_day.setdefault(m.watched_on, []).append(m)

    # Weeks run Sunday to Saturday, like GitHub's graph. The whole year is drawn,
    # with the days still to come as empty outlines.
    first = start - timedelta(days=(start.weekday() + 1) % 7)
    last = year_end + timedelta(days=(5 - year_end.weekday()) % 7)
    weeks, months, day = [], [], first
    while day <= last:
        week = []
        for _ in range(7):
            films = sorted(by_day.get(day, []), key=lambda m: m.title)
            week.append({"date": day, "films": films, "in_range": start <= day <= end,
                         "future": end < day <= year_end,
                         "level": diary_level(len(films))})
            if day.day == 1 and start <= day <= year_end:
                months.append({"week": len(weeks), "name": day.strftime("%b")})
            day += timedelta(days=1)
        weeks.append(week)
    if not months or months[0]["week"] > 1:
        months.insert(0, {"week": 0, "name": start.strftime("%b")})

    in_range = [m for films in by_day.values() for m in films]
    busiest = max(by_day.items(), key=lambda kv: len(kv[1]), default=None)
    by_month = {}
    for m in sorted(in_range, key=lambda m: (m.watched_on, m.title), reverse=True):
        by_month.setdefault(m.watched_on.strftime("%B %Y"), []).append(m)

    # How many films got each star rating (½ to 5), for the ratings bar chart.
    summary = star_summary(in_range)

    return render_template(
        "diary.html", weeks=weeks, months=months, years=years, year=year, label=label,
        summary=summary,
        total=len(in_range), days=len(by_day), streak=longest_streak(by_day),
        busiest=busiest, by_month=by_month, undated=undated,
    )


@app.route("/posters/fetch", methods=["POST"])
def posters_fetch():
    if not posters.enabled():
        flash("Set TMDB_TOKEN to load posters (see the README).", "error")
        return redirect(url_for("index"))
    found = fetch_posters(Movie.query.filter_by(poster_checked=False).all())
    left = Movie.query.filter_by(poster_checked=False).count()
    msg = f"Found {found} poster{'s' if found != 1 else ''}."
    if left:
        msg += f" {left} couldn't be checked (TMDB unreachable), try again later."
    flash(msg, "info")
    return redirect(url_for("index"))


# ---------------------------------------------------------------- Letterboxd import

@app.route("/import", methods=["GET", "POST"])
def import_letterboxd():
    if request.method == "GET":
        unfinished = [info for info in map(import_progress,
                                           ImportBatch.query.order_by(ImportBatch.id.desc()))
                      if info["unfinished"]]
        return render_template("import.html", unfinished=unfinished)

    uploads = [(f.filename or "", f.read()) for f in request.files.getlist("export") if f.filename]
    if not uploads:
        flash("Choose your Letterboxd export file first.", "error")
        return render_template("import.html", unfinished=[]), 400
    try:
        rated, unrated = letterboxd.read_files(uploads)
    except letterboxd.ExportError as e:
        flash(str(e), "error")
        return render_template("import.html", unfinished=[]), 400

    # Look up what's already in your list once, instead of per film.
    by_title = {}
    for movie in Movie.query.all():
        by_title.setdefault(movie.title.strip().lower(), []).append(movie)

    def already_have(film):
        """The existing Movie for this film, or None. A missing year matches any year."""
        for movie in by_title.get(film["title"].lower(), []):
            if film["year"] is None or movie.year is None or movie.year == film["year"]:
                return movie
        return None

    batch = ImportBatch(skipped=0)
    db.session.add(batch)
    reviews_added = 0

    def fill_in(existing, film):
        """Fill a watch date or review the film is missing; never overwrite yours."""
        nonlocal reviews_added
        if not existing.watched_on and film.get("watched_on"):
            existing.watched_on = parse_date(film["watched_on"])
        if not existing.review and film.get("review"):
            existing.review = film["review"]
            existing.reviewed_on = parse_date(film.get("reviewed_on"))
            reviews_added += 1

    for film in rated:
        existing = already_have(film)
        if existing:
            fill_in(existing, film)
        if existing:
            if existing.stars != film["stars"]:
                # Letterboxd has a different, newer rating: ask before overwriting.
                db.session.add(PendingFilm(batch=batch, movie=existing, stars=film["stars"],
                                           title=existing.title, year=existing.year))
            else:
                batch.skipped += 1
            continue
        db.session.add(Movie(
            title=film["title"], year=film["year"], letterboxd_uri=film["uri"],
            stars=film["stars"], rating=elo.stars_to_elo(film["stars"]),
            import_batch=batch, watched_on=parse_date(film.get("watched_on")),
            review=film.get("review"), reviewed_on=parse_date(film.get("reviewed_on")),
        ))
        if film.get("review"):
            reviews_added += 1
    for film in unrated:
        existing = already_have(film)
        if existing:
            fill_in(existing, film)
            batch.skipped += 1
            continue
        db.session.add(PendingFilm(batch=batch, title=film["title"], year=film["year"],
                                   letterboxd_uri=film["uri"],
                                   watched_on=parse_date(film.get("watched_on")),
                                   review=film.get("review"),
                                   reviewed_on=parse_date(film.get("reviewed_on"))))
    db.session.commit()
    fetch_posters(batch.movies)
    clear_from_watchlist(batch.movies)

    plural = "" if reviews_added == 1 else "s"
    if not batch.movies and not batch.pending:
        note = f" Added {reviews_added} review{plural}." if reviews_added else ""
        flash(f"Nothing new to import: all {batch.skipped} films are already in your list.{note}", "info")
        return redirect(url_for("index"))
    if reviews_added:
        flash(f"Brought in {reviews_added} review{plural} from Letterboxd.", "info")
    return redirect(url_for("import_summary", id=batch.id))


@app.route("/import/<int:id>")
def import_summary(id):
    batch = db.get_or_404(ImportBatch, id)
    count = len(batch.movies)
    options = [
        {
            "per_film": k,
            "matches": estimate_matches(count, k),
            "seconds": estimate_matches(count, k) * SECONDS_PER_MATCH,
        }
        for k in RERANK_OPTIONS
    ]
    by_stars = {}
    for m in batch.movies:
        by_stars[m.stars] = by_stars.get(m.stars, 0) + 1
    return render_template(
        "import_summary.html",
        batch=batch, count=count, options=options, progress=import_progress(batch),
        unrated=[p for p in batch.pending if p.movie_id is None],
        changed=[p for p in batch.pending if p.movie_id is not None],
        seconds_per_match=SECONDS_PER_MATCH,
        biggest_tie=max(by_stars.values(), default=0),
        can_match=Movie.query.count() >= 2,
    )


@app.route("/import/<int:id>/rerank", methods=["POST"])
def import_rerank(id):
    batch = db.get_or_404(ImportBatch, id)
    per_film = request.form.get("per_film", type=int)
    if per_film not in RERANK_OPTIONS:
        flash("Pick how many matches per film.", "error")
        return redirect(url_for("import_summary", id=id))
    # Count from the films' current matches, so a second run adds more.
    batch.target = per_film + min((m.matches for m in batch.movies), default=0)
    db.session.commit()
    return redirect(url_for("match", batch=batch.id))


@app.route("/import/<int:id>/pause")
def import_pause(id):
    db.get_or_404(ImportBatch, id)
    flash("Progress saved. Pick up where you left off any time from + Log → Import.", "info")
    return redirect(url_for("index"))


@app.route("/import/<int:id>/dismiss", methods=["POST"])
def import_dismiss(id):
    """Stop showing an import as unfinished: no re-rank, drop open questions."""
    batch = db.get_or_404(ImportBatch, id)
    batch.target = 0  # 0 = re-ranking closed (None = never started)
    for p in list(batch.pending):
        if p.movie_id is not None:
            batch.skipped += 1  # same as "Keep mine"
        db.session.delete(p)
    db.session.commit()
    flash("Import marked as finished. Your rankings are unchanged.", "info")
    return redirect(url_for("import_letterboxd"))


@app.route("/import/<int:id>/changed", methods=["POST"])
def import_changed(id):
    """Overwrite (or keep) films whose Letterboxd rating differs from yours."""
    batch = db.get_or_404(ImportBatch, id)
    changed = [p for p in batch.pending if p.movie_id is not None]
    if request.form.get("action") == "overwrite":
        for p in changed:
            if p.movie:
                rerate(p.movie, p.stars)
                p.movie.import_batch = batch  # include it in the re-rank round
        flash(f"Overwrote {len(changed)} rating{'s' if len(changed) != 1 else ''} with your "
              "Letterboxd ones. Their old rankings are replaced.", "info")
    else:
        batch.skipped += len(changed)
        flash("Kept your current ratings.", "info")
    for p in changed:
        db.session.delete(p)
    db.session.commit()
    return redirect(url_for("import_summary", id=id))


@app.route("/import/<int:id>/unrated", methods=["GET", "POST"])
def import_unrated(id):
    batch = db.get_or_404(ImportBatch, id)

    if request.method == "POST":
        film = db.session.get(PendingFilm, request.form.get("film", type=int))
        if film is None or film.batch_id != batch.id:
            return redirect(url_for("import_unrated", id=id))
        if request.form.get("action") == "skip_all":
            for p in [p for p in batch.pending if p.movie_id is None]:
                db.session.delete(p)
            db.session.commit()
            return redirect(url_for("import_summary", id=id))
        if request.form.get("action") != "skip":
            stars = parse_stars(request.form.get("stars"))
            if stars is None:
                flash("Pick a star rating, or skip this one.", "error")
                return redirect(url_for("import_unrated", id=id))
            rated = find_existing(film.title, film.year)
            if rated:  # added by hand since the import: overwrite, never duplicate
                rerate(rated, stars)
                rated.import_batch = batch
                if not rated.review and film.review:
                    rated.review, rated.reviewed_on = film.review, film.reviewed_on
            else:
                rated = Movie(
                    title=film.title, year=film.year, letterboxd_uri=film.letterboxd_uri,
                    stars=stars, rating=elo.stars_to_elo(stars), import_batch=batch,
                    watched_on=film.watched_on, review=film.review,
                    reviewed_on=film.reviewed_on,
                )
                db.session.add(rated)
        db.session.delete(film)
        db.session.commit()
        if request.form.get("action") not in ("skip", "skip_all"):
            fetch_posters([rated])
            clear_from_watchlist([rated])
        return redirect(url_for("import_unrated", id=id))

    unrated = PendingFilm.query.filter_by(batch_id=batch.id, movie_id=None).order_by(PendingFilm.id)
    film = unrated.first()
    if film is None:
        return redirect(url_for("import_summary", id=id))
    return render_template("import_unrated.html", batch=batch, film=film, left=unrated.count())


if __name__ == "__main__":
    import sys
    # macOS uses port 5000 for AirPlay Receiver, so default to 5001 there.
    default_port = 5001 if sys.platform == "darwin" else 5000
    # Debug mode lets a browser run code on this computer, which would bypass the
    # login, so it's only on when you ask for it: FLASK_DEBUG=1.
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=int(os.environ.get("PORT", default_port)))
