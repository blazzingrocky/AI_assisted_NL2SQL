# Setup and Run

## Prerequisites

1. Python 3.13+
2. uv installed and available in PATH
3. Docker Desktop (or Docker Engine with Compose)
4. A valid GROQ API key

## Setup

1. Clone and enter the repository.

```powershell
git clone https://github.com/Bikram-ghuku/dbms_hell_yeah
cd hell_yeah
```

2. Install dependencies.

```powershell
uv sync
```

3. Configure environment variables.

```powershell
Copy-Item .env.example .env
```

Set at least this value in `.env`:

```env
GROQ_API_KEY=your_groq_api_key_here
```

4. Start PostgreSQL and Redis.

```powershell
docker compose up -d
```

## Run

### Streamlit frontend

```powershell
uv run streamlit run streamlit_app.py
```

### CLI pipeline

```powershell
uv run python -m pipeline_2.main --query "Show students placed at Google in Bangalore" --dialect postgres
```

### Stop services

```powershell
docker compose down -v
```
