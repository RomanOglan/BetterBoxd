import random
from datetime import datetime, timezone

from flask import Flask, flash, redirect, render_template, request, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, or_

import elo

db = SQLAlchemy()
app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///Movie.db"
app.config["SECRET_KEY"] = "dev-movie-ranker"  # only used for flash messages
db.init_app(app)

# How many matches a freshly added movie plays to find its spot.
CALIBRATION_MATCHES = 5


def utcnow():
    return datetime.now(timezone.utc)


class Movie(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    stars = db.Column(db.Float, nullable=False)  # the star rating you entered
    rating = db.Column(db.Float, nullable=False)  # current Elo, 100-3000
    matches = db.Column(db.Integer, nullable=False, default=0)
    wins = db.Column(db.Integer, nullable=False, default=0)
    losses = db.Column(db.Integer, nullable=False, default=0)
    created = db.Column(db.DateTime, default=utcnow)

    @property
    def starting_rating(self):
        return elo.stars_to_elo(self.stars)

    @property
    def current_stars(self):
        return elo.elo_to_stars(self.rating)

    @property
    def provisional(self):
        return self.matches < CALIBRATION_MATCHES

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

    winner = db.relationship("Movie", foreign_keys=[winner_id])
    loser = db.relationship("Movie", foreign_keys=[loser_id])


with app.app_context():
    db.create_all()


@app.template_filter("starstr")
def starstr(stars):
    """3.5 -> '★★★½'"""
    full = int(stars)
    return "★" * full + ("½" if stars - full >= 0.5 else "")


@app.template_filter("hue")
def hue(title):
    """Stable colour per title for the generated poster tiles."""
    return sum(ord(ch) * (i + 1) for i, ch in enumerate(title.lower())) % 360


@app.template_filter("barpct")
def barpct(rating):
    return round((rating - elo.MIN_RATING) / (elo.MAX_RATING - elo.MIN_RATING) * 100, 1)


# ---------------------------------------------------------------- matchmaking

def calibration_rounds():
    """Placement matches for a new movie: 5, or fewer if you have few movies."""
    return max(1, min(CALIBRATION_MATCHES, Movie.query.count() - 1))


def times_played(a_id, b_id):
    return Match.query.filter(
        or_(
            (Match.winner_id == a_id) & (Match.loser_id == b_id),
            (Match.winner_id == b_id) & (Match.loser_id == a_id),
        )
    ).count()


def pick_opponent(movie, others):
    """Pick a close-in-rating opponent, preferring ones not faced yet."""
    if not others:
        return None
    least_played = min(times_played(movie.id, o.id) for o in others)
    fresh = [o for o in others if times_played(movie.id, o.id) == least_played]
    fresh.sort(key=lambda o: abs(o.rating - movie.rating))
    # A little randomness among the closest few keeps matchups varied.
    return random.choice(fresh[:3])


def pick_pair(focus=None):
    """Return (movie_a, movie_b) for the next match, or None."""
    movies = Movie.query.all()
    if len(movies) < 2:
        return None

    if focus is None:
        # Favour movies with the fewest matches so everything gets ranked.
        fewest = min(m.matches for m in movies)
        pool = [m for m in movies if m.matches <= fewest + 2]
        focus = random.choice(pool)

    others = [m for m in movies if m.id != focus.id]
    opponent = pick_opponent(focus, others)
    pair = [focus, opponent]
    random.shuffle(pair)  # don't always put the new movie on the left
    return tuple(pair)


# ---------------------------------------------------------------- routes

@app.route("/")
def index():
    movies = Movie.query.order_by(Movie.rating.desc(), Movie.title).all()
    total_matches = Match.query.count()
    last_match = Match.query.order_by(Match.id.desc()).first()
    return render_template(
        "index.html",
        movies=movies,
        total_matches=total_matches,
        last_match=last_match,
    )


def parse_stars(raw):
    try:
        stars = float(raw)
    except (TypeError, ValueError):
        return None
    return stars if elo.valid_stars(stars) else None


@app.route("/add", methods=["GET", "POST"])
def add():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        stars = parse_stars(request.form.get("stars"))

        if not title:
            flash("Give the movie a title.", "error")
            return render_template("add.html", title=title), 400
        if stars is None:
            flash("Pick a star rating (half stars are fine).", "error")
            return render_template("add.html", title=title), 400
        exists = Movie.query.filter(func.lower(Movie.title) == title.lower()).first()
        if exists:
            flash(f"“{exists.title}” is already in your list.", "error")
            return render_template("add.html", title=title), 400

        movie = Movie(title=title, stars=stars, rating=elo.stars_to_elo(stars))
        db.session.add(movie)
        db.session.commit()

        if Movie.query.count() < 2:
            flash(f"Added “{title}” at {movie.rating:.0f}. Add another movie to start matches.", "info")
            return redirect(url_for("index"))

        flash(f"Added “{title}” at {movie.rating:.0f}. Now a few matches to place it.", "info")
        return redirect(url_for("match", focus=movie.id, round=1))

    return render_template("add.html", title="")


@app.route("/match", methods=["GET", "POST"])
def match():
    focus_id = request.values.get("focus", type=int)
    round_no = request.values.get("round", type=int)
    focus = db.session.get(Movie, focus_id) if focus_id else None

    if request.method == "POST":
        winner = db.session.get(Movie, request.form.get("winner", type=int))
        loser = db.session.get(Movie, request.form.get("loser", type=int))
        if winner is None or loser is None or winner.id == loser.id:
            flash("That match didn't make sense, here's a new one.", "error")
            return redirect(url_for("match"))

        new_w, new_l = elo.play_match(winner.rating, loser.rating, winner.matches, loser.matches)
        db.session.add(Match(
            winner_id=winner.id, loser_id=loser.id,
            winner_before=winner.rating, loser_before=loser.rating,
            winner_after=new_w, loser_after=new_l,
        ))
        winner.rating, loser.rating = new_w, new_l
        winner.matches += 1
        loser.matches += 1
        winner.wins += 1
        loser.losses += 1
        db.session.commit()

        if focus and round_no:
            if round_no >= calibration_rounds():
                place = Movie.query.filter(Movie.rating > focus.rating).count() + 1
                flash(f"“{focus.title}” placed at #{place} ({focus.rating:.0f}).", "info")
                return redirect(url_for("index"))
            return redirect(url_for("match", focus=focus.id, round=round_no + 1))
        return redirect(url_for("match"))

    pair = pick_pair(focus)
    if pair is None:
        flash("You need at least two movies to play a match.", "error")
        return redirect(url_for("add"))

    return render_template(
        "match.html",
        a=pair[0], b=pair[1],
        focus=focus, round_no=round_no,
        calibration=calibration_rounds(),
        expected_a=elo.expected_score(pair[0].rating, pair[1].rating),
    )


@app.route("/undo", methods=["POST"])
def undo():
    last = Match.query.order_by(Match.id.desc()).first()
    if last is None:
        flash("Nothing to undo.", "error")
        return redirect(url_for("index"))

    last.winner.rating = last.winner_before
    last.loser.rating = last.loser_before
    last.winner.matches -= 1
    last.loser.matches -= 1
    last.winner.wins -= 1
    last.loser.losses -= 1
    flash(f"Undid “{last.winner.title}” over “{last.loser.title}”.", "info")
    db.session.delete(last)
    db.session.commit()
    return redirect(request.referrer or url_for("index"))


@app.route("/edit/<int:id>", methods=["GET", "POST"])
def edit(id):
    movie = db.get_or_404(Movie, id)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        if title:
            movie.title = title
        if request.form.get("rerate"):
            stars = parse_stars(request.form.get("stars"))
            if stars is None:
                flash("Pick a star rating to re-rate.", "error")
                return render_template("edit.html", movie=movie), 400
            movie.stars = stars
            movie.rating = elo.stars_to_elo(stars)
            db.session.commit()
            flash(f"Reset “{movie.title}” to {movie.rating:.0f}. Re-placing it now.", "info")
            return redirect(url_for("match", focus=movie.id, round=1))
        db.session.commit()
        return redirect(url_for("index"))
    return render_template("edit.html", movie=movie)


@app.route("/delete/<int:id>", methods=["POST"])
def delete(id):
    movie = db.get_or_404(Movie, id)
    Match.query.filter(or_(Match.winner_id == id, Match.loser_id == id)).delete()
    db.session.delete(movie)
    db.session.commit()
    flash(f"Deleted “{movie.title}”.", "info")
    return redirect(url_for("index"))


@app.route("/history")
def history():
    matches = Match.query.order_by(Match.id.desc()).limit(200).all()
    return render_template("history.html", matches=matches)


if __name__ == "__main__":
    app.run(debug=True)
