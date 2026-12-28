"""Elo math for ranking movies, chess-style.

Scale: every movie lives between MIN_RATING (100) and MAX_RATING (3000).
A star rating (0.5 - 5.0, half stars allowed) is mapped linearly onto
100 - 2750 to give a new movie its starting rating; head-to-head "matches"
then refine it. 5 stars starts below the 3000 cap, so a 5-star film that
beats another 5-star film still gains points.
"""
import math

MIN_RATING = 100
MAX_RATING = 3000
# Where a 5-star film starts: 250 points of headroom below MAX_RATING.
TOP_START = 2750
MIN_STARS = 0.5
MAX_STARS = 5.0

# Standard Elo divisor: a 400 point gap means the higher movie is expected
# to win ~91% of the time.
ELO_DIVISOR = 400


def valid_stars(stars):
    """True if stars is 0.5 - 5.0 in half-star steps."""
    return MIN_STARS <= stars <= MAX_STARS and (stars * 2) == int(stars * 2)


def stars_to_elo(stars):
    """Convert 0.5-5 stars to a starting rating (0.5 -> 100, 5 -> 2750).

    Each half star is worth ~294 points.
    """
    if not valid_stars(stars):
        raise ValueError("Stars must be between 0.5 and 5 in half-star steps")
    fraction = (stars - MIN_STARS) / (MAX_STARS - MIN_STARS)
    return round(MIN_RATING + fraction * (TOP_START - MIN_RATING))


def elo_to_stars(rating):
    """Inverse of stars_to_elo, rounded to the nearest half star."""
    fraction = (rating - MIN_RATING) / (TOP_START - MIN_RATING)
    stars = MIN_STARS + fraction * (MAX_STARS - MIN_STARS)
    stars = round(stars * 2) / 2
    return min(MAX_STARS, max(MIN_STARS, stars))


def expected_score(rating_a, rating_b):
    """Probability that A beats B."""
    return 1 / (1 + math.pow(10, (rating_b - rating_a) / ELO_DIVISOR))


def k_factor(matches_played):
    """How much a single match can move a movie's rating.

    Like chess, new ("provisional") movies move a lot so they find their
    spot quickly; established movies settle down.
    """
    if matches_played < 5:
        return 96
    if matches_played < 15:
        return 48
    return 32


def clamp(rating):
    return max(MIN_RATING, min(MAX_RATING, rating))


def play_match(winner_rating, loser_rating, winner_matches, loser_matches):
    """Return (new_winner_rating, new_loser_rating) after winner beats loser."""
    expected_win = expected_score(winner_rating, loser_rating)
    expected_loss = 1 - expected_win  # loser's expected score

    new_winner = winner_rating + k_factor(winner_matches) * (1 - expected_win)
    new_loser = loser_rating + k_factor(loser_matches) * (0 - expected_loss)
    return clamp(new_winner), clamp(new_loser)


def play_draw(rating_a, rating_b, matches_a, matches_b):
    """Return (new_a, new_b) after a draw.

    Same as chess: a draw scores 0.5 for each side. The higher-rated movie
    was expected to score more than 0.5, so it loses a little and the
    lower-rated one gains; two equally rated movies don't move.
    """
    expected_a = expected_score(rating_a, rating_b)
    new_a = rating_a + k_factor(matches_a) * (0.5 - expected_a)
    new_b = rating_b + k_factor(matches_b) * (0.5 - (1 - expected_a))
    return clamp(new_a), clamp(new_b)


OLD_TOP_START = 3000  # 5 stars used to start at the cap


def rescale_from_old(rating):
    """Map a rating from the old scale (5 stars = 3000) onto the new one
    (5 stars = 2750), keeping every film's order and relative gaps."""
    return MIN_RATING + (rating - MIN_RATING) * (TOP_START - MIN_RATING) / (OLD_TOP_START - MIN_RATING)
