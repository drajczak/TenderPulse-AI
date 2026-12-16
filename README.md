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
  POST /webhook/process-email  (FastAPI, optional X-Webhook-Secret)
          │
          ├──► DIRECT_RFP_INVITATION (accepted: true)
          │       • Gemini API (header auth + XML isolation + Pydantic validation)
          │         or deterministic heuristic / heuristic-fallback
          │       • Extracts buyer, category, 16-voivodeship region, deadline, PLN/EUR budget
          │       • Territorial & MINING_SPEC routing -> Extract Sheet Row -> Google Sheets + Gmail Draft
          │
          └──► TENDER_DIGEST_XLS (accepted: false, note -> batch / process-digest)
                  • Batch demo (`python main.py --mock`) or separate n8n `/webhook/process-digest` branch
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
2. **Authentication:** If `TENDERPULSE_WEBHOOK_SECRET` is set, non-empty, and not `"change-me-in-production"`, both `POST /webhook/process-email` and `POST /webhook/process-digest` require a matching `X-Webhook-Secret` header (validated with `hmac.compare_digest`, returning HTTP `401` on mismatch or missing header). When unset or left at the placeholder, endpoints remain open so local demos and tests run without configuration. `/health` is always public.
3. **Mock / Gemini Mode:** Set `GEMINI_API_KEY` in `.env` for live Gemini triage, or leave it empty / set `TENDERPULSE_FORCE_MOCK=1` for deterministic offline analysis.
4. Import [`n8n/tenderpulse_workflow.json`](n8n/tenderpulse_workflow.json) into n8n, set `TENDERPULSE_WEBHOOK_SECRET`, `TENDERPULSE_API_URL`, and `GOOGLE_SHEETS_ID` in n8n environment variables, and test the workflow on one real email after connecting your Gmail and Google Sheets credentials.

![n8n workflow](assets/n8n-workflow.png)
<!-- TODO: export screenshot from n8n canvas -->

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

## Demo vs Production

- **Synthetic data:** Uses anonymized company records (*Nordic Heavy Equipment Sp. z o.o.*), mock emails, and generated Excel digests.
- **Heuristic fallback instead of LLM:** When `GEMINI_API_KEY` is absent or API validation fails, deterministic keyword/regex rules handle triage instead of an LLM.
- **Limited region map:** `data/mock_regions.json` covers a curated subset of Polish voivodeships/counties; unmapped regions route to `UNASSIGNED` with `ROUTING_FALLBACK`.
- **Deduplication by ID / fingerprint:** Cross-source `tender_fingerprint` requires a non-empty deadline; records without a deadline deduplicate by exact `tender_id` only, with no persistent idempotency database beyond Google Sheets `appendOrUpdate`.
- **Optional webhook secret:** `X-Webhook-Secret` enforcement is optional when `TENDERPULSE_WEBHOOK_SECRET` is unset so the demo works out of the box.
- **Excel digests in batch mode:** `main.py --mock` runs the full Excel CPV pipeline offline, while `/webhook/process-email` returns `accepted: false` with a `note` for `TENDER_DIGEST_XLS` (separate `/webhook/process-digest` handles uploads).
- **Production system:** In the production heavy-machinery tender automation system this demo is modeled on, live Gmail/n8n triggers feed authenticated webhooks, Gemini LLM triage runs on full tender documents, and complete regional/team rosters are synced to Google Sheets and Gmail drafts automatically.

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
