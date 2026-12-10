# ReliefSwarm

Multi-agent Bengaluru disaster relief coordination web app built with **FastAPI**, **Gemini API** (`google-genai`), and **Leaflet + OpenStreetMap**.

## Local Development

1. Copy `.env.example` to `.env` and set your `GEMINI_API_KEY`:
   ```bash
   cp .env.example .env
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the server:
   ```bash
   uvicorn backend.main:app --host 127.0.0.1 --port 8080
   ```
4. Open `http://127.0.0.1:8080`.

## Deploying to Render (Free Tier)

- **Build Command**: `pip install -r requirements.txt`
- **Start Command**: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path**: `/api/health`
- **Environment Variables** (set in Render Dashboard -> *Environment*):
  - `GEMINI_API_KEY`: *(your Gemini API key — never commit to git)*
  - `GEMINI_MODEL`: `gemini-3.5-flash-lite`
  - `CORS_ALLOW_ORIGINS` *(optional)*: comma-separated origins allowed to call the API (default `*`)

## Deploying the Frontend to Vercel

The static frontend (`frontend/`) can be hosted on Vercel while the API stays on Render.

1. Import the GitHub repo in Vercel. `vercel.json` already sets the output directory to `frontend`
   with no build step, so you can keep the defaults.
2. Deploy. On `*.vercel.app` the page calls the Render backend directly
   (`frontend/config.js` → `https://reliefswarm-s63g.onrender.com`).
   On a custom domain, `/api/*` is proxied to Render via the rewrite in `vercel.json`.
3. If your Render URL changes, update it in both `frontend/config.js` and `vercel.json`.

Tip: append `?api=http://127.0.0.1:8080` to any frontend URL to point it at a different backend.
