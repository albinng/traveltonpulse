# TraveltonPulse

Crowd-aware travel decision intelligence for Tokyo. Know when to go, where to go instead, and help destinations thrive.

## Architecture

- **`/`** — marketing landing page + waitlist signup
- **`/app`** — the product: crowd dashboard, hourly forecasts, and Pulse (the AI advisor)
- **Gemini 2.5 Flash via Vertex AI** — signed-in users get live, tool-calling AI responses; guests get a deterministic mock reply
- **BigQuery** — crowd forecast data is seeded (via a synthetic model) and served from a BigQuery dataset, with a local fallback if BigQuery is unreachable
- **SQLite** — auth (users/sessions) and waitlist leads

## Running locally

```bash
pip install -r requirements.txt
export GOOGLE_CLOUD_PROJECT=<your-gcp-project>   # enables live Gemini via Vertex AI; omit to run mock-only
uvicorn app.main:app --reload
```

Requires `gcloud auth application-default login` (or a service account) with the Vertex AI and BigQuery APIs enabled on the target project.
