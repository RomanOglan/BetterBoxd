# BetterBoxd

Rank every movie you've seen with a chess-style Elo system.

1. **Add a movie** and give it a star rating (0.5–5, half stars allowed). With a TMDB
   token (see Posters) the title box searches as you type, like Letterboxd; pick a film
   to fill in its title, year and poster.
   That sets its starting score (0.5★ = 100, 5★ = 2750, each half star ≈ 294
   points). Scores can climb to 3000, so a 5★ film that beats another 5★ still gains.
2. **Placement matches**: the new movie plays up to 7 head-to-heads (fewer if your list
   is small), always against a different film. It starts next to its starting score; if it
   keeps winning (or losing) it jumps further each time, and once it has both a win and a
   loss it's boxed in and each match halves the range, like guessing a number with
   higher/lower answers. At the end its score is placed between the best film it beat and
   the worst film that beat it. Re-rating a film places it the same way.
3. **Play matches** any time to keep sharpening the list. New movies move a lot
   (K = 96 for their first 5 matches, 48 up to 15, then 32), so they settle fast.

## Import from Letterboxd

Already rate films on Letterboxd? Bring them all in at once:

1. On letterboxd.com go to **Settings → Data → Export your data** and download the `.zip`.
2. In the app click **+ Log**, then **Import**, and upload the `.zip` (or `ratings.csv`, plus
   `watched.csv` to include films you logged without rating).
3. Every rated film is added at the score its stars give it. Films already in your
   list are skipped, so importing again later is safe.
4. Rate or skip any films you logged without stars.
5. Optionally re-rank with 1 or 2 matches per film to break ties between films on the
   same star rating. The app shows how many matches that takes (about half as many
   matches as films per round, since each match counts for both) and a time estimate
   at ~5 seconds a pick. You can stop part-way.

## Accounts

Every page needs a login. Each account has its own rankings, diary, lists and imports.

- **First start:** if there are already films in `Movie.db`, the app asks you to set a
  password for the account that owns them (named `Roman`; set `OWNER_NAME` to change it).
  Do this right after updating, since whoever opens the page first sets that password.
- **Other people** can create their own account from the login page. Set `SIGNUPS=off`
  to stop that.
- **Forgot a password?** On the server, run this (it also logs the account out everywhere):

  ```
  flask --app app reset-password Roman
  ```

  Run it from the app's folder with the virtual environment's `flask`, and with the same
  `MOVIE_RANKER_DB` as the app if you set one.

Passwords are stored hashed. Over plain `http://` they still cross your network
unencrypted, so use HTTPS (for example a reverse proxy) if you don't trust the network,
and always if you open the app to the internet.

## Posters (optional)

Posters come from [TMDB](https://www.themoviedb.org/). Without a token the app
shows generated poster tiles instead.

1. Create a free account at themoviedb.org, then go to **Settings → API** and request
   a key (type: Personal).
2. Copy the **API Read Access Token** (the long one) and save it once.

   Windows (PowerShell):

   ```powershell
   setx TMDB_TOKEN "your-read-access-token"
   ```

   macOS (Terminal):

   ```bash
   echo 'export TMDB_TOKEN="your-read-access-token"' >> ~/.zshrc
   ```

3. Open a new terminal and start the app. Posters are looked up when you add or
   import films; use **Fetch posters** on the rankings page for older films.
   Wrong poster? Paste the film's themoviedb.org link on its Edit page.

The token is read from the environment and never stored in the code or database.

## Reviews

Write a review when you log a film (optional), or add and edit one on its Edit page.
Importing from Letterboxd brings in your written reviews from `reviews.csv` (the most
recent one if you reviewed a film more than once). Re-importing fills in reviews for
films that don't have one yet and never overwrites one you wrote in the app.
Reviews show under each film on the rankings page. Click a poster on the match screen to
open the film's page (stars, watch date, full review and when you wrote it), then go back
to the same match.

## Lists

**Lists** shows your Watchlist plus a "Films I watched in YYYY" list for every year you
logged a film, as a poster grid with each film's rank that year. Add films you want to see
to the Watchlist with search; logging one takes it off. Deleting a list only hides it (bring
it back from Hidden lists) and never removes a film from your diary or rankings.

## One ranking per film

Every film appears once. If Letterboxd has a film more than once (for example a
rewatch in `diary.csv` with a different rating), only the most recent rating is used.
Re-rating a film you already have, by adding it again, from its Edit page, or
through a re-import with a changed rating, **overwrites** its ranking after a
warning: it restarts from the new stars and plays placement matches again.

Keyboard on the match screen: `←` / `→` pick a side, `↑` draws, `↓` skips. Under the
buttons you can see how each result (either win, or a draw) would change both scores.
You can undo the last match, re-rate a movie from scratch, or view the full match history.

## Run it

Needs Python 3.9 or newer.

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py
```

Then open http://localhost:5000.

macOS (Terminal):

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Then open http://localhost:5001. macOS uses port 5000 for AirPlay Receiver, so the
app picks 5001 there. Set `PORT` to choose another port on either system.

Data is stored in `instance/` (SQLite): `accounts.db` has the logins, `Movie.db` the first
account's films, and each `library-….db` another account's. It isn't in git, so to keep
everything on another computer, stop the app and copy the whole folder there.

For development, set `FLASK_DEBUG=1` to get auto-reload and the error debugger. Never do
that on a server: the debugger can run code, which bypasses the login.

## Files

- `elo.py`: star → score conversion, expected score, K-factor, rating updates
- `app.py`: Flask app, accounts, models (`Movie`, `Match`), matchmaking and routes
- `templates/`, `static/`: pages, styles, star picker and keyboard shortcuts
