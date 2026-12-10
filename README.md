# ReliefSwarm

**A team of AI agents that coordinates disaster relief across Bengaluru in real time.**

During a flood, relief teams are flooded too: SOS calls arrive in many languages, roads close
without warning, and someone has to decide which camp gets which truck first. ReliefSwarm turns
that into a live map where six cooperating agents read SOS messages, rank needs, reserve stock,
assign trucks, plan safe routes, and reroute around new hazards within seconds, explaining
every decision as they go.

**Live demo:** https://reliefswarm-s63g.onrender.com
(The free Render server sleeps when idle, so the first load can take up to a minute.)

---

## What it does

- **Understands SOS messages in any language.** Paste a message in Kannada, Hindi, Tamil, English,
  or a mix ("Bellandur 80 people trapped, urgent insulin & water"). The Intake Agent extracts
  the location, number of people, medical urgency, and exactly which supplies are needed.
- **Prioritises fairly and transparently.** Orders are ranked by **medical urgency → people
  affected → waiting time**. If no truck is free for a CRITICAL order, the nearest truck still
  heading to a warehouse for a MEDIUM or LOW order is reassigned to it.
- **Dispatches end to end.** It picks a warehouse with enough unreserved stock, assigns a truck
  with enough capacity, and plans the shortest *safe* road route (truck → warehouse → camp).
- **Reacts to hazards live.** When a flood zone or a collapsed bridge blocks a road, every
  affected truck is rerouted from where it is *right now*, in under 5 seconds.
- **Uses real weather.** Live Bengaluru weather from Open-Meteo is checked regularly.
  Heavy rain (≥ 5 mm), strong wind (≥ 35 km/h) or storm codes automatically create a flood zone.
- **Explains itself.** Every order has a **Why?** button showing the reasoning, the numbers
  behind it, and the trace of agent steps. Gemini's explanations are checked so that every
  number in them matches the real data; if not, a rule-based explanation is used instead.
- **Keeps a human in the loop.** Switch from **Auto dispatch** to **Approve** mode to review each
  proposed plan (truck, warehouse, distance) and accept or reject it. Rejecting proposes the
  next-best plan.
- **Never stops working.** If Gemini is unavailable or rate-limited, every agent falls back to
  deterministic rules, and the header shows **Fallback** instead of **Gemini**.

## The agents

| Agent | Job | How |
| --- | --- | --- |
| **Intake** | Turns free-text SOS (any language) into a structured relief order | 1 Gemini JSON call, with rule-based parsing as fallback |
| **Coordinator** | Ranks all waiting orders, runs the dispatch cycle, handles CRITICAL preemption, writes the "why" | 1 Gemini call per cycle, numbers verified against the world state |
| **Inventory** | Chooses a warehouse with enough unreserved water / food / medicine / blankets and reserves it | Gemini function calling over deterministic tools |
| **Fleet** | Assigns an idle truck with enough capacity | Gemini function calling over deterministic tools |
| **Route** | Plans the shortest safe path and reroutes around blocked roads | Dijkstra (deterministic, sub-millisecond) |
| **Hazard** | Creates flood / bridge-collapse / weather hazard zones and blocks affected roads | Gemini function calling plus live Open-Meteo weather |

Gemini makes the judgement calls (understanding messages, ranking, explaining). All the hard
facts (stock levels, capacities, distances, routes) come from deterministic Python code, so
the agents can't invent numbers.

## The simulated city

`data/bengaluru_world.json` models Bengaluru with:

- **32 road junctions** and **59 road segments**
- **3 warehouses**: Peenya Logistics Hub, Whitefield Relief Depot, Electronic City Supply Base
- **8 relief camps**: Yelahanka, Hebbal, Indiranagar, Jayanagar, Marathahalli, Koramangala,
  Bellandur Lake and HSR Sector 2
- **6 trucks** with different capacities

Trucks drive at a simulated 42 km/h, sped up 18× so that deliveries finish in seconds.

## The interface

A frosted-glass dashboard with **light and dark themes** and a **frost slider** that controls
the glass blur. Both settings are remembered in your browser.

- **Live Map** (Leaflet + Esri Light/Dark Gray tiles): warehouses, camps, trucks, hazard
  zones, blocked roads, and gradient safe routes. CRITICAL camps glow, and faint radar rings
  sit behind the markers.
- **People Served** ring: people reached out of everyone in need, plus Delivered / In transit /
  Rerouted counters.
- **SOS Intake** box with one-click sample messages (Kannada, Hindi, mixed English).
- **Active Orders**: urgency and status for each order, with Accept / Reject in Approve mode.
- **Agent Feed**: a live log of what each agent decided and why.
- **Supplies & Fleet**: unreserved stock per warehouse as bar charts, and the live status of
  every truck.

The page updates live through Server-Sent Events, and it works on phones as well as desktops.

## Try it (2-minute demo)

1. Open the site and click **Dispatch Relief**. Trucks leave the warehouses and the routes
   appear on the map.
2. Click **Flood**. Roads inside the flood zone turn red and trucks reroute around it at once.
   Watch the **Rerouted** counter.
3. Click **Collapse bridge** to break a road a truck is using right now.
4. Click a sample SOS (for example **Kannada**) and press **Send SOS**. A new order appears with
   the people and items extracted from the message.
5. Click **Why?** on any order to see the reasoning and the agent trace.
6. Switch to **Approve** mode, click **Queue Camps**, and accept or reject the proposed plans.
7. Click the **reset** button (↻) to start over.

## Quality

### Testing

46 automated tests (`tests/`) cover routing (Dijkstra, blocked roads, unreachable camps), inventory
reservation, multilingual SOS parsing (English, Kannada, Hindi), priority ranking, full dispatch and
delivery cycles, flood / bridge / weather hazards, number-checking of AI explanations, every API
endpoint, input validation, CORS, security headers, gzip, and static accessibility checks on the HTML.
Tests run without a Gemini key or network, using the rule-based agents.

```bash
pip install -r requirements-dev.txt
pytest --cov=backend      # tests + coverage
ruff check backend tests  # lint
```

GitHub Actions runs lint and tests on every push (`.github/workflows/tests.yml`).

### Accessibility

- Skip link, landmarks (`header`, `main`, labelled regions) and a logical heading order
- Every button, input and map marker has an accessible name; toggles expose `aria-pressed`
- Screen-reader announcements for dispatch, SOS, hazards and mode changes (`role="status"`)
- Text alternatives for the People Served ring and the stock chart
- The Why? dialog moves focus in, traps Tab, closes on Escape and restores focus
- Visible `:focus-visible` outlines, WCAG AA text contrast in both themes, reduced-motion support

### Performance

- World snapshots are built and JSON-encoded once per state change and shared by all clients
- JSON responses are gzip-compressed (about 85% smaller)
- The map redraws roads, junctions, hazards, warehouses and camps only when they change;
  only trucks and routes update on every tick
- Routing uses a heap-based Dijkstra (sub-millisecond on the city graph)

### Security

- Strict Content Security Policy, `X-Frame-Options: DENY`, `nosniff`, Referrer and Permissions policies
- Subresource Integrity hashes on the Leaflet CDN files
- Input limits on every request (SOS length, coordinates, weather ranges, order ID format)
- No secrets in the repo: the Gemini key comes from the environment only;
  AI output is never trusted for numbers (they are verified against real data)

## Tech stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic
- **AI:** Google Gemini via `google-genai` (default model `gemini-3.5-flash-lite`)
- **Frontend:** plain HTML, CSS and JavaScript, Leaflet 1.9, no build step
- **Data:** Open-Meteo live weather (no API key) and Esri basemap tiles (no API key)
- **Hosting:** Render (backend + site) and Vercel (static frontend)

## Project structure

```
backend/
  main.py              FastAPI app, API routes, SSE stream, simulation + auto-dispatch loops
  config.py            Environment settings (Gemini key/model, CORS, simulation speed)
  models.py            Pydantic models: orders, vehicles, warehouses, camps, hazards
  agents/              The six agents + shared Gemini helpers (base.py)
  services/            Deterministic routing (Dijkstra), inventory and weather services
  world/state.py       Thread-safe in-memory world state and truck movement
data/
  bengaluru_world.json Road network, warehouses, camps and trucks
frontend/
  index.html           Dashboard layout
  styles.css           Frosted-glass design, light and dark themes
  app.js               Map, live updates and UI logic
  config.js            Which backend URL the page talks to
  theme-init.js        Applies the saved theme before first paint
tests/                 pytest suite (API, agents, routing, inventory, accessibility)
render.yaml            Render deployment config
vercel.json            Vercel deployment config
```

## API

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/api/health` | Status and current Gemini / Fallback mode |
| GET | `/api/world` | Full world snapshot (map, orders, trucks, stock, feed) |
| GET | `/api/stream` | Live world updates (Server-Sent Events) |
| POST | `/api/coordinator/run` | Run a Coordinator dispatch cycle |
| POST | `/api/orders/seed` | Queue relief orders from all 8 camps |
| POST | `/api/sos` | Submit a free-text SOS message (`{"message": "..."}`) |
| POST | `/api/orders/{id}/accept` | Approve a proposed plan (Approve mode) |
| POST | `/api/orders/{id}/reject` | Reject it and get the next-best plan |
| POST | `/api/settings/mode` | Switch between Auto dispatch and Approve (`{"auto_mode": true}`) |
| GET/POST | `/api/weather/check` | Refresh live weather (the browser can also send its own reading) |
| POST | `/api/triggers/flood` | Create a flood zone on an active route |
| POST | `/api/triggers/collapse-bridge` | Collapse a road a truck is using |
| POST | `/api/reset` | Reset the world to its starting state |

## Run it locally

1. Copy `.env.example` to `.env` and set your `GEMINI_API_KEY`
   (optional: without it, the app runs in Fallback mode):
   ```bash
   cp .env.example .env
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Start the server:
   ```bash
   uvicorn backend.main:app --host 127.0.0.1 --port 8080
   ```
4. Open http://127.0.0.1:8080.

### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `GEMINI_API_KEY` | *(none)* | Gemini API key. Never commit it to git. |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini model to use |
| `PORT` | `8080` | Server port (Render sets this automatically) |
| `CORS_ALLOW_ORIGINS` | `*` | Comma-separated origins allowed to call the API |

## Deployment

### Backend and site on Render (free tier)

- **Build command:** `pip install -r requirements.txt`
- **Start command:** `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
- **Health check path:** `/api/health`
- **Environment:** set `GEMINI_API_KEY` (and optionally `GEMINI_MODEL`, `CORS_ALLOW_ORIGINS`)
  in the Render dashboard under *Environment*.

Every push to `main` redeploys automatically.

### Frontend on Vercel

The static frontend (`frontend/`) is hosted on Vercel, and the API stays on Render.

1. Import the GitHub repo in Vercel. `vercel.json` already sets the output directory to `frontend`
   with no build step, so the defaults work.
2. Deploy. On `*.vercel.app` the page calls the Render backend directly
   (`frontend/config.js` → `https://reliefswarm-s63g.onrender.com`).
   On a custom domain, `/api/*` is forwarded to Render by the rewrite in `vercel.json`.
3. If your Render URL changes, update it in both `frontend/config.js` and `vercel.json`.

Tip: add `?api=http://127.0.0.1:8080` to any frontend URL to point it at a different backend.
