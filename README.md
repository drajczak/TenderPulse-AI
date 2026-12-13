<p align="left">
  <img src="assets/nordic-heavy-logo.jpg" alt="Nordic Heavy Equipment (synthetic demo logo)" width="140" />
</p>

[![CI](https://github.com/drajczak/TenderPulse-AI/actions/workflows/ci.yml/badge.svg)](https://github.com/drajczak/TenderPulse-AI/actions/workflows/ci.yml)

# TenderPulse AI — Event-Driven Tender & RFP Intelligence

> **Anonymized public portfolio demo** modeled on a production heavy-machinery tender automation system (using synthetic company data for *Nordic Heavy Equipment Sp. z o.o.*).

**TenderPulse AI** turns incoming tender digests (`.xlsx`) and unstructured **direct RFP / invitation-to-tender emails** into deduplicated, scored, and regionally routed sales opportunities.

---

## Architecture: Event-Driven n8n + FastAPI + AI Triage

```
  Gmail Trigger (n8n, 1-min polling)
          │
          ▼
  POST /webhook/process-email  (FastAPI, X-TenderPulse-Secret)
          │
          ├──► DIRECT_RFP_INVITATION (accepted: true)
          │       • Gemini API (header auth + XML isolation + Pydantic validation)
          │         or deterministic heuristic / heuristic-fallback
          │       • Extracts buyer, category, 16-voivodeship region, deadline, PLN/EUR budget
          │       • Territorial & MINING_SPEC routing -> Extract Sheet Row -> Google Sheets + Gmail Draft
          │
          └──► TENDER_DIGEST_XLS (accepted: false, next_step -> /webhook/process-digest)
                  • Separate n8n branch uploads .xlsx attachment via multipart/form-data
                  • CPV & regex exclusion filter (row-9 headers, warranty-safe, LEASING flag)
                  • Extract Digest Rows -> Google Sheets (same flat sheet_row schema)
```

---

## Quickstart (Zero-Credential Demo Mode)

Run the full pipeline locally in 10 seconds with synthetic Excel digests and mock RFP emails:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python main.py --mock
```

Run tests, linter, and type-checker:

```bash
pip install -r requirements-dev.txt
ruff check .
mypy src
pytest -v
```

---

## Event-Driven Webhook, Security & n8n Integration

1. Start the FastAPI webhook server locally:
   ```bash
   uvicorn src.webhook_server:app --host 127.0.0.1 --port 8088
   ```
2. **Authentication:** Both `POST /webhook/process-email` and `POST /webhook/process-digest` require the `X-TenderPulse-Secret` header matching `TENDERPULSE_WEBHOOK_SECRET`. If unset or left at the placeholder `change-me-in-production`, endpoints fail closed with HTTP `503` unless `TENDERPULSE_ALLOW_INSECURE=1` is explicitly set for local development. `/health` remains unauthenticated.
3. **Mock / Gemini Mode:** Set `GEMINI_API_KEY` in `.env` for live Gemini triage, or leave it empty / set `TENDERPULSE_FORCE_MOCK=1` for deterministic offline analysis.
4. Import [`n8n/tenderpulse_workflow.json`](n8n/tenderpulse_workflow.json) into n8n and set `TENDERPULSE_WEBHOOK_SECRET`, `TENDERPULSE_API_URL`, and `GOOGLE_SHEETS_ID` in n8n environment variables.

---

## Risk Flags & AI Modes

| Flag / Mode | Meaning |
|---|---|
| `SHORT_DEADLINE` | Submission deadline is ≤ 5 days from `received_at` or marked urgent. |
| `DEADLINE_UNKNOWN` | No submission date could be extracted from the email. |
| `REGION_UNKNOWN` | No Polish voivodeship/city matched in the email. |
| `ROUTING_FALLBACK` | Region not found in `mock_regions.json`; assigned to `UNASSIGNED` instead of guessing a rep. |
| `LEASING` | Tender involves leasing financing (accepted, flagged for sales review). |
| `EXCLUDED_TYPE` | Matches an exclusion pattern (rental, used equipment, spare parts, standalone service). |
| `OUT_OF_SCOPE` | Email classified as irrelevant (newsletters, unrelated topics). |
| `ai_mode="heuristic-fallback"` | Gemini API call or Pydantic validation failed; safely fell back to deterministic rules. |

---

## Known Limitations / Differences from Production

- **Offline heuristic:** The deterministic analyzer is a simplified rule-based fallback, not a replacement for an LLM on complex multi-page RFPs.
- **Approximate deduplication:** Cross-source `tender_fingerprint` strips common Polish noise words and requires a non-empty deadline; records without a deadline only deduplicate by exact `tender_id`.
- **Synthetic region map:** `data/mock_regions.json` covers a curated subset of Polish voivodeships/counties; unmapped regions route to `UNASSIGNED` with `ROUTING_FALLBACK`.
- **Polling vs. Push:** The n8n workflow polls Gmail every minute rather than using Gmail Pub/Sub push notifications.
- **No persistent idempotency store:** Beyond Google Sheets `appendOrUpdate` on `ID`, the FastAPI service is stateless and does not persist processed `message_id`s in a database.

---

## Repository Structure

- `main.py` — CLI entrypoint (`--mock` for instant offline demo).
- `src/ai_triage.py` — Hardened Gemini API + offline fallback classifier/extractor.
- `src/cpv_filter.py` — CPV prefix matching & regex exclusion engine with warranty exceptions.
- `src/territorial_mapper.py` — Region-to-rep mapper with `MINING_SPEC` & `UNASSIGNED` fallback.
- `src/pipeline.py` — Orchestrator, cross-source deduplicator, `to_sheet_row`, and CSV/JSON/draft exporter.
- `src/webhook_server.py` — FastAPI endpoints (`/health`, `/webhook/process-email`, `/webhook/process-digest`).
- `n8n/tenderpulse_workflow.json` — Ready-to-import n8n workflow with v2 IF nodes and digest branch.
- `tests/` — Modular `pytest` suite (`conftest.py`, `test_ai_triage.py`, `test_cpv_filter.py`, `test_territorial_mapper.py`, `test_webhook.py`, `test_pipeline.py`).
