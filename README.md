# 🏎️ F1 Analytics Dashboard

[![CI](https://github.com/AndrewHampton-dev/f1-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/AndrewHampton-dev/f1-dashboard/actions/workflows/ci.yml)

An interactive Formula 1 statistics dashboard built with Python, PostgreSQL, FastAPI, and Streamlit. It loads race data from the FastF1 library into a relational database and serves it through a FastAPI backend to a multi-page Streamlit frontend.

Built as a personal portfolio project to demonstrate end-to-end data engineering and analytics skills: data ingestion, relational modelling, tested query layers, CI, and dashboard design.

**🚀 [Live demo](https://formula1-stats-dashboard.streamlit.app/)** — hosted on free tiers (Streamlit Community Cloud, Render, Neon), so the first visit after a some time have passed, can take up to a minute while the API wakes up.

**(https://f1-dashboard-h1fl.onrender.com/docs)** The FastAPI Swagger page. So, one can click through the API without reading code.
## ✨ Features

- **Home** — championship standings (drivers & constructors), leader gaps, races remaining
- **Driver Head-to-Head** — compare two teammates in a season: points, wins, poles, DNFs, average qualifying, grid and finish positions
- **Driver History** — three tabs: *Individual Season*, *Overall* (career totals), and *Individual Tracks* (a per-circuit breakdown with every visit listed)
- **Lap Analysis** — lap-time and sector comparison by race and driver
- **Season Comparison** — one driver's seasons side by side, with the change between them
- **Tire & Pit Strategy** — tyre strategy, tyre life and pit stop duration for a race

[![Home page](docs/images/home.png)](https://YOUR-STREAMLIT-URL)
![Head-to-head](docs/images/strategy.png)


## 🛠️ Tech Stack

| Layer | Technology |
| --- | --- |
| Data source | FastF1 (Python F1 timing/telemetry library) |
| Database | PostgreSQL, SQLAlchemy 2.x ORM, Alembic migrations |
| Backend | FastAPI (REST API over the query layer) |
| Frontend | Streamlit (multi-page app) |
| Testing | pytest against a real PostgreSQL test database |
| Packaging | Docker, Docker Compose |
| CI | GitHub Actions |
| Hosting | Neon (PostgreSQL), Render (API), Streamlit Community Cloud (dashboard) |
## 🏗️ Architecture

```mermaid
flowchart LR
    F["FastF1<br/>(timing data)"] --> I["Ingest scripts<br/>load_schedule · ingest_race"]
    I --> D[("PostgreSQL<br/>dim_drivers · dim_Constructor · dim_races<br/>fact_session_result · fact_lap_summary")]
    D --> Q["Query layer<br/>repositories · head_to_head · driver_history<br/>track_history · lap_analysis · tire_strategy"]
    Q --> A["FastAPI<br/>backend/main.py"]
    A --> S["Streamlit pages<br/>frontend/"]
```

- **Ingestion** fetches a session once and stores it in a star-style schema, so dashboard reads are fast and never hit the upstream API. Both scripts are safe to re-run: rows are updated in place.
- **Query modules** are the only code that touches the database from the API. Each one is covered by pytest against a real test database.
- **Streamlit pages** call the FastAPI layer over HTTP and never touch the database directly.

## 📁 Project Structure

```
.
├── backend/                  # FastAPI application and everything behind it
│   ├── main.py               # API routes
│   ├── database.py           # Engine, session factory, Base
│   ├── models.py             # SQLAlchemy models (dim/fact tables)
│   ├── schemas.py            # Pydantic response models (lap_, tire_, track_schemas.py hold the rest)
│   ├── repositories.py       # Standings queries
│   ├── services.py           # Combines queries into the Home page response
│   ├── head_to_head.py       # Shared stat definitions + head-to-head queries
│   ├── driver_history.py     # Season and career queries
│   ├── track_history.py      # Per-circuit queries
│   ├── lap_analysis.py       # Laps, quick laps, sectors
│   ├── tire_strategy.py      # Stints, tyre life, pit stops
│   ├── load_schedule.py      # Load a season's calendar
│   ├── ingest_race.py        # Load one race weekend
│   └── backfill_*.py         # One-off column backfills for rounds loaded earlier
├── frontend/                 # Streamlit app
│   ├── Home.py
│   └── pages/                # Driver_H2H, Driver_History, Lap_Analysis, ...
├── alembic/                  # Database migrations
├── tests/                    # pytest suite
├── .github/workflows/ci.yml  # GitHub Actions
├── Dockerfile
├── docker-compose.yml
├── requirements.txt          # Runtime dependencies
├── requirements-dev.txt      # + pytest and httpx
└── .env                      # DATABASE_URL, TEST_DATABASE_URL (never committed)
```

## 🚀 Getting Started

### Option A: Docker (everything in one command)

You need Docker Desktop. From the project folder:

```PowerShell
docker compose up --build
```

- Dashboard: http://localhost:8501
- API docs: http://localhost:8000/docs
- Postgres: `127.0.0.1:5433` (user and database `f1`, password `f1_dev_password`; change them in `.env`, see `.env.example`)

The database starts empty. Load data into it with the `ingest` service:

```PowerShell
docker compose run --rm ingest backend.Load_Schedule 2026
docker compose run --rm ingest backend.ingest_race 2026 1
```

Or copy a database you already have. `pg_restore` cannot read a dump made by a newer `pg_dump` than the container's Postgres (18), so check `pg_dump --version` first.

```PowerShell
pg_dump -Fc -f f1.dump "postgresql://USER:PASSWORD@localhost:5432/DBNAME"
docker compose cp f1.dump db:/tmp/f1.dump
docker compose exec db pg_restore -U f1 -d f1 --clean --if-exists --no-owner /tmp/f1.dump
```

Data lives in a Docker volume and survives `docker compose down`. `docker compose down -v` deletes it.

### Option B: Run it locally

You need Python 3.10 or newer and a PostgreSQL server.

```PowerShell
# 1. Clone and set up the environment
git clone https://github.com/AndrewHampton-dev/f1-dashboard.git
cd f1-dashboard
python -m venv .venv; .venv\Scripts\activate
pip install -r requirements-dev.txt

# 2. Create two empty databases (one for the app, one for the tests), then create a .env file:
#      DATABASE_URL=postgresql+psycopg2://user:pass@localhost:5432/f1_db
#      TEST_DATABASE_URL=postgresql+psycopg2://user:pass@localhost:5432/f1_test

# 3. Create the schema from the migrations that are already in the repo
alembic upgrade head

# 4. Load data (adjust the season, and the round range, as needed)
python -m backend.Load_Schedule 2026
1..23 | ForEach-Object { python -m backend.ingest_race 2026 $_ }

# 5. Run the API (docs at http://localhost:8000/docs)
uvicorn backend.main:app --reload

# 6. Run the dashboard (second terminal)
streamlit run frontend/Home.py
```

Run the commands from the project root, and set the round range to the rounds that have been run so far.

**If an ingest stops with `FastF1 gave no driver id for ...`:** FastF1 sometimes leaves a driver's id empty. The ingest then looks the driver up by their 3-letter code, and refuses to create one it cannot identify, because a driver stored without a real id would later become a duplicate. On a database that has never seen that driver, load an earlier season first so the driver already exists, or restore a dump as in Option A.

## 🧪 Testing

```PowerShell
pytest
```

The tests run against the real PostgreSQL database in `TEST_DATABASE_URL`, each test wrapped in a transaction that is rolled back. The database must exist and be empty: the suite creates its tables and drops them at the end, and it refuses to start unless the URL contains `test`, so it can never run against your real data.

What the 200+ tests cover:

- **Query layers** — standings, head-to-head, career, per-circuit, lap, sector and tyre queries, checked against small fixtures whose expected numbers were worked out by hand
- **API** — every route, through FastAPI's test client, including the not-found paths
- **Ingestion** — parsing of FastF1 data (missing driver ids, classification codes, tyre and pit columns)
- **Migrations** — there is exactly one Alembic head, and an empty database built from the migration files matches the models

### Continuous integration

Every push to `main` and every pull request runs two jobs:

1. **Tests** — the full suite on Python 3.10 and 3.12 against a PostgreSQL 18 service container
2. **Docker** — builds the image, starts the whole Compose stack, checks that the API and dashboard answer, then loads every Streamlit page inside the running container to catch pages that crash on start

## 📐 Design Notes

- **One definition of every stat.** Head-to-head, career and per-circuit pages all build their numbers from the same SQL expressions in `head_to_head.py`, so a stat can't mean different things on different pages. A *DNF* is a race where the driver was not classified and did start; *not classified* (finished too few laps) is not a DNF; drivers who did not start are left out of average grid and finish.
- **Circuit names are normalised.** FastF1 spells some circuits differently from season to season (for example *Monte Carlo* and *Monaco*). `track_history.py` folds known spellings together with an explicit alias map instead of guessing from the Grand Prix name, since a Grand Prix can move to a different circuit.
- **Tests that can fail.** The expected values in the fixtures are calculated by hand, and several tests were checked by deliberately breaking the code under test to confirm they fail.

## 📊 Data

All race data comes from [FastF1](https://github.com/theOehrly/Fast-F1), an unofficial third-party library. This project is not affiliated with or endorsed by Formula 1. F1, Formula 1 and related marks are trademarks of their respective owners.

## 🔭 Roadmap

- [x] Multi-page dashboard with standings, H2H, and lap analysis
- [x] Database-backed query layer with pytest coverage
- [x] Streamlit pages read from the FastAPI layer instead of calling FastF1 directly
- [x] Per-circuit driver history
- [x] CI (GitHub Actions) and Docker Compose
- [x] Deploy (PostgreSQL + API + dashboard)
- [ ] Tire degradation / undercut-overcut strategy analysis writeup

## 📜 License

MIT (see LICENSE)
