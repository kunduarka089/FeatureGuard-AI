# FeatureGuard AI

AI-assisted feature regression detection and approval-based recovery using xAI (Grok) and Flagsmith.

## Current MVP

- Flask dashboard with event collection and feature-performance summaries.
- Grok investigation using aggregated event metrics, checkout versions, release identifiers and error codes.
- Server-side Flagsmith Management API integration; management credentials never reach browser JavaScript.
- Version-aware checkout regression monitor. It compares v2.0 against the recorded v1.0 baseline and raises an alert when the active v2.0 failure rate crosses the configured threshold.
- Human approval is required before restoring v1.0 through the Flagsmith feature selector.
- The approved Flagsmith update is verified by the server-side client and recorded in the event audit trail.
- Automated backend tests cover anomaly detection, version comparison, rollback approval and recovery.

## Demo architecture

The `new_checkout` Flagsmith boolean feature state selects between two checkout implementations already present in the demo app:

- Flag OFF → checkout v1.0 (known-good path).
- Flag ON → checkout v2.0 (intentionally faulty demo path).

This is a feature-configuration rollback, not a source-code rollback. Flagsmith changes the selected version; it does not revert arbitrary application code.

## Required environment variables

Set these in your hosting provider's secret environment settings. Never commit real values.

| Variable | Purpose |
|---|---|
| `XAI_API_KEY` | xAI API key for Grok |
| `XAI_BASE_URL` | `https://api.x.ai/v1` |
| `XAI_MODEL` | `grok-3-mini` (or another model enabled for your key) |
| `FLAGSMITH_API_TOKEN` | Secret Flagsmith Organisation Management API token |
| `FLAGSMITH_ENVIRONMENT_KEY` | Development environment key used by the server |
| `FLAGSMITH_API_URL` | `https://api.flagsmith.com` |
| `ROLLBACK_ALLOWED_FLAGS` | Defaults to `new_checkout`; comma-separated allowlist |
| `ANOMALY_MIN_EVENTS` | Minimum events before evaluating a version (default 3) |
| `ANOMALY_FAILURE_RATE` | Failure-rate alert threshold (default 0.5) |

The Flagsmith Management API token and environment key stay server-side.

## Run locally

1. Install Python 3.10 or newer.
2. Create and activate a virtual environment, then install dependencies:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env` and fill in the values.
4. Start the app with `python app.py`.
5. Open `http://localhost:5000`.

On Windows, activate the environment with `.venv\\Scripts\\activate`.

## Hackathon demo flow

1. Open the dashboard and check the active checkout flag.
2. If v2.0 is already active, use **Prepare rollback to v1.0**, review it and approve it. This ensures a clean baseline.
3. Open **Checkout release controls** and record 10 attempts. With v1.0 active, the demo baseline should be healthy.
4. Select **Deploy checkout v2.0**. This publishes the enabled state through Flagsmith.
5. Record 10 attempts again. The v2.0 demo dataset deliberately contains a 60% failure rate and a validation error code; all generated events are marked as simulated.
6. The monitor compares v2.0 with v1.0 and raises a regression alert.
7. Select **Run AI investigation** to have Grok review the evidence and limitations.
8. Select **Prepare rollback to v1.0**, review the proposed action and explicitly approve it.
9. Open the storefront and retry checkout. It refreshes the Flagsmith selector on each attempt, so it follows the approved rollback without requiring a page reload.
10. Record another 10 attempts to verify the v1.0 recovery metrics.

The generated 10-event traffic batches are labelled simulated. The monitor treats correlation as an investigative signal, not proof that a release caused a problem. No rollback happens automatically.

## API

- `GET /api/health`
- `POST /api/events`, `GET /api/events`, `GET /api/summary`
- `GET /api/monitor/anomalies`
- `POST /api/ai/analyse`
- `GET /api/flagsmith/flags`
- `POST /api/demo/deploy-v2`
- `POST /api/demo/generate-traffic`
- `POST /api/rollback/request`
- `POST /api/rollback/approve`

## Tests

Run `pytest -q`.

## Important MVP limitations

- The monitor uses a configurable failure-rate threshold, not statistical anomaly detection. It is not a continuous background worker; the dashboard polls it while open.
- Demo traffic is deterministic and simulated. The storefront checkout failure is also intentionally injected for demonstration.
- Only `new_checkout` is allowlisted by default.
- Approval tokens are one-time, expire after five minutes and are held in memory; restarting the service invalidates pending approvals.
- The demo controls and event APIs are not protected by user authentication. Add authentication, authorization, CSRF protection and rate limiting before using this with real users or production systems.
- SQLite fallback storage is local to the host. Use the configured PostgreSQL database for persistent hosted data.
