# Dynamic Movie Ranker

Rank every movie you've seen with a chess-style Elo system.

1. **Add a movie** and give it a star rating (0.5–5, half stars allowed).
   That sets its starting score (0.5★ = 100, 5★ = 2750, each half star ≈ 294
   points). Scores can climb to 3000, so a 5★ film that beats another 5★ still gains.
2. **Placement matches**: the new movie plays up to 5 head-to-heads against
   movies with similar scores. You pick the better one; the winner gains points
   and the loser drops, by how surprising the result was.
3. **Play matches** any time to keep sharpening the list. New movies move a lot
   (K = 96 for their first 5 matches, 48 up to 15, then 32), so they settle fast.

## Import from Letterboxd

Already rate films on Letterboxd? Bring them all in at once:

1. On letterboxd.com go to **Settings → Data → Export your data** and download the `.zip`.
2. In the app open **Import** and upload the `.zip` (or `ratings.csv`, plus
   `watched.csv` to include films you logged without rating).
3. Every rated film is added at the score its stars give it. Films already in your
   list are skipped, so importing again later is safe.
4. Rate or skip any films you logged without stars.
5. Optionally re-rank with 1 or 2 matches per film to break ties between films on the
   same star rating. The app shows how many matches that takes (about half as many
   matches as films per round, since each match counts for both) and a time estimate
   at ~5 seconds a pick. You can stop part-way.

## Posters (optional)

Posters come from [TMDB](https://www.themoviedb.org/). Without a token the app
shows generated poster tiles instead.

1. Create a free account at themoviedb.org, then go to **Settings → API** and request
   a key (type: Personal).
2. Copy the **API Read Access Token** (the long one) and save it once, from any
   PowerShell window:

   ```powershell
   setx TMDB_TOKEN "your-read-access-token"
   ```

3. Open a new terminal and start the app. Posters are looked up when you add or
   import films; use **Fetch posters** on the rankings page for older films.
   Wrong poster? Paste the film's themoviedb.org link on its Edit page.

The token is read from the environment and never stored in the code or database.

## One ranking per film

Every film appears once. If Letterboxd has a film more than once (for example a
rewatch in `diary.csv` with a different rating), only the most recent rating is used.
Re-rating a film you already have, by adding it again, from its Edit page, or
through a re-import with a changed rating, **overwrites** its ranking after a
warning: it restarts from the new stars and plays placement matches again.

Keyboard on the match screen: `←` / `→` pick a side, `↓` skips.
You can undo the last match, re-rate a movie from scratch, or view the full match history.

## Run it

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py
```

Then open http://localhost:5000. Data is stored in `instance/Movie.db` (SQLite).

## Files

- `elo.py`: star → score conversion, expected score, K-factor, rating updates
- `app.py`: Flask app, models (`Movie`, `Match`), matchmaking and routes
- `templates/`, `static/`: pages, styles, star picker and keyboard shortcuts
