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
