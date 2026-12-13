<p align="left">
  <img src="assets/nordic-heavy-logo.jpg" alt="Nordic Heavy Equipment" width="140" />
</p>

# TenderPulse AI — Event-Driven Tender & RFP Intelligence

> **Anonymized public portfolio demo** modeled on a production heavy-machinery tender automation system (using synthetic company data for *Nordic Heavy Equipment Sp. z o.o.*).

**TenderPulse AI** turns incoming tender digests (`.xlsx`) and unstructured **direct RFP / invitation-to-tender emails** into deduplicated, scored, and regionally routed sales opportunities.

---

## Architecture: From Manual Batch to Event-Driven AI

```
  Gmail / IMAP Hook (n8n)
          │
          ▼
  POST /webhook/process-email  (FastAPI)
          │
          ├──► 1. AI Triage & Extraction (Gemini API / Offline Heuristic Fallback)
          │       • Classifies: DIRECT_RFP_INVITATION | TENDER_DIGEST_XLS | IRRELEVANT
          │       • Extracts: buyer, category, region, deadline, budget, CPV guess
          │       • Scores: win_probability_score (0–100) + risk flags (e.g. SHORT_DEADLINE)
          │
          ├──► 2. CPV & Exclusion Filter (for Excel digests, header at row 9)
          │       • Keeps excavators, loaders, crushers, screeners, dumpers
          │       • Rejects rentals, used machinery, spare parts, and maintenance
          │
          ├──► 3. Territorial & Specialist Router
          │       • Maps (voivodeship, county, category) -> Sales Rep (PH) & Service Advisor (WS)
          │       • Specialist override: crushing/screening routes to MINING_SPEC + regional CC
          │
          └──► 4. Deduplicated Outputs
                  • Google Sheets upsert (via n8n) + Sales Rep Gmail draft
                  • Local demo exports: output/tenders_sheet_export.json, CSV & email drafts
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

Run the test suite:

```bash
pytest -v
```

---

## Event-Driven Webhook & n8n Integration

1. Start the FastAPI webhook server:
   ```bash
   uvicorn src.webhook_server:app --host 127.0.0.1 --port 8088
   ```
   All webhook endpoints require the `X-TenderPulse-Secret` header matching `TENDERPULSE_WEBHOOK_SECRET` (returns `503` if unset/placeholder unless `TENDERPULSE_ALLOW_INSECURE=1`).
2. Import [`n8n/tenderpulse_workflow.json`](n8n/tenderpulse_workflow.json) into your n8n instance.
3. Configure `GEMINI_API_KEY` in `.env` (optional — without it, the engine uses a deterministic offline heuristic analyzer so demos and CI always succeed).

---

## Repository Structure

- `main.py` — CLI entrypoint (`--mock` for instant offline demo).
- `src/ai_triage.py` — Gemini API + offline fallback classifier/extractor for unstructured RFP emails.
- `src/cpv_filter.py` — CPV prefix matching & exclusion keyword engine.
- `src/territorial_mapper.py` — Region-to-rep mapper with mining specialist routing.
- `src/pipeline.py` — End-to-end orchestrator, deduplicator, and CSV/JSON/draft exporter.
- `src/webhook_server.py` — FastAPI endpoint for n8n email hooks.
- `n8n/tenderpulse_workflow.json` — Ready-to-import n8n workflow (Gmail Trigger → AI Triage → Google Sheets → Gmail Draft).
- `data/` & `examples/` — 100% synthetic team roster, region map, and sample RFP emails.
- `tests/test_pipeline.py` — Unit & webhook integration tests.
