# TicketFlow update: real movies from TMDB

## Steps (Windows)
1. **Get a free TMDB key.** Make an account at https://www.themoviedb.org, open Settings -> API, request a key
   (choose personal/developer use, fill the short form). Copy the "API Key" (32 characters) or the long "API Read Access Token".
2. **Copy the files.** Extract this zip INTO your TicketFlow folder and choose "Replace" for files that already exist.
   (Your `.env` is not in this zip, so your settings are untouched.)
3. **Edit `.env`** and add one line:
       TMDB_API_KEY=paste_your_key_here
4. **Rebuild the demo data** (the movies table gains two columns, so the old demo data must be recreated):
       .\.venv\Scripts\python.exe -m backend.manage seed --reset
   You should see: `Loaded N real movies from TMDB.` (N is usually 10 to 16). This erases demo bookings/users and recreates the demo accounts.)
5. **Start and refresh:**  `.\run.bat`, open http://localhost:8000 and press Ctrl+F5.

If you see `WARNING: ... Falling back to the built-in demo movies`, read the line above it: it says whether the key was
rejected (check step 3 for stray spaces/quotes) or TMDB could not be reached (check your internet / firewall).

## Files in this update
NEW      backend/tmdb.py              fetches movies from TMDB
CHANGED  backend/config.py            TMDB settings
CHANGED  backend/models.py            movies.poster_url, movies.tmdb_id
CHANGED  backend/seed.py              uses TMDB movies (falls back to demo movies)
CHANGED  backend/services/catalog.py  API returns poster_url
CHANGED  backend/main.py              security policy allows images from image.tmdb.org
CHANGED  frontend/js/views/movies.js  shows real posters
CHANGED  frontend/index.html          TMDB attribution (required by TMDB's terms)
CHANGED  .env.example, README.md, tests/conftest.py (more robust test cleanup)
