# TikTok feed deployment fix

This replacement bundle is reconstructed from the supplied code and logs, not a checkout of the latest GitHub branch. Review `git diff` before committing, especially if you have uncommitted changes. It keeps the existing data tables, GET /feed and POST /feed/merge endpoints; GET / now serves a browser video feed. GET /health reports the database backend. Existing UI files are not deleted; the new entrypoint serves feed_ui.py instead.

## Local
Use Python 3.12. In the repository root:

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    python -m pip install httpx
    python smoke_test.py
    python api.py

Open http://127.0.0.1:8000. With no database environment variable, SQLite is used locally. Do not commit any database or secrets.

## Vercel
For durable data, set DATABASE_URL to the actual direct PostgreSQL wire-protocol URL (postgresql:// or postgres://, with SSL settings as provided by the database). A prisma+postgres:// URL is not a libpq connection string. Existing supported alternate variables are tried if valid. If no database URL is configured, Vercel serves the seeded demo from SQLite under /tmp; that database is temporary and merge writes may disappear after a cold start. Never put your credentials in GitHub. Redeploy after setting environment variables.

The feed seeds 50 short clips from Google-hosted sample videos. Each entry plays a 5–10 second time segment; the source files are sample footage, not original creator uploads. The browser feed uses full-screen vertical scroll snapping and loads more clips as you swipe. Test GET /, GET /health, GET /feed, and a demo merge on the deployed service.

## Limits
Browser playback, the local smoke test, live PostgreSQL, Vercel build and remote deployment have not been verified for this update. Source MP4 durations are demo metadata; playback is limited to 5–10 second media fragments. Merge is sequential playback, not a rendered output file. Real ABR requires separate encoded renditions and an HLS/DASH manifest. Pagination is deterministic for an unchanged ranked pool, not snapshot-consistent under concurrent changes. This is a demo without authentication; add authorization, rate limiting, and production migrations before public write access. Database schema initialization and idempotent seeding occur lazily once per process.
