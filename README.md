# FeatureGuard AI

Feature-flag performance monitoring and AI-assisted protection, powered by Flagsmith and xAI.

## Dashboard layout

The dashboard focuses on three selected flags:

1. **Checkout** — Flagsmith flag `new_checkout`; OFF selects the known-good checkout v1.0, ON selects v2.0.
2. **AI recommendations** — demo feature with a clearly labelled, intentionally poor synthetic dataset.
3. **Product filters** — demo feature with no events yet, so its performance card stays empty until events arrive.

Other Flagsmith flags in the project are left untouched and are not displayed in this three-feature dashboard.

## Main capabilities

- Top-level event count, flag count, success rate and failures.
- Feature controls with ON/OFF switches backed by Flagsmith.
- Separate FeatureMind performance cards with success trend charts, event counts, failures, average values and error-code summaries.
- A live monitor that checks feature success rates while the service is awake.
- **Manual mode:** AI investigates a feature regression and shows its report, graph and Approve/Reject actions. No change is made without approval.
- **Automatic mode:** AI investigates alerts and disables a feature when it crosses the automatic-disable benchmark.
- AI assistant with concise responses, individual anomaly charts and an all-feature overview when **Analyse all features** is clicked.

## Monitoring benchmarks

Defaults (configurable through Render environment variables):

| Setting | Default | Meaning |
|---|---:|---|
| `ANOMALY_MIN_EVENTS` | 5 | Minimum event sample before a feature is assessed |
| `ANOMALY_FAILURE_RATE` | 0.35 | Show an alert when failures reach 35% |
| `AUTO_DISABLE_FAILURE_RATE` | 0.60 | In Automatic mode, switch a feature OFF at 60% failures |

The dashboard polls every 10 seconds. A server-side background check also runs every 15 seconds while the web process is awake. Free hosting can sleep when idle, so this is not a guaranteed always-on production monitor.

## AI and safety

- Grok receives only collected feature metrics, sample counts and error signals.
- The AI is instructed to be concise and not to claim correlation proves causation.
- Automatic mode is opt-in; the dashboard starts in Manual mode.
- Only `new_checkout`, `ai_recommendations` and `product_filters` are allowlisted for control actions by default.
- Manual approvals are one-time and expire after five minutes.
- Feature toggles and approvals update Flagsmith server-side; management credentials are never sent to browser JavaScript.
- The demo sample dataset is labelled synthetic. It is not real customer telemetry.

## Environment variables

| Variable | Purpose |
|---|---|
| `XAI_API_KEY` | xAI API key |
| `XAI_BASE_URL` | Defaults to `https://api.x.ai/v1` |
| `XAI_MODEL` | Defaults to `grok-3-mini` |
| `FLAGSMITH_API_TOKEN` | Secret Flagsmith Management API token |
| `FLAGSMITH_ENVIRONMENT_KEY` | Flagsmith environment key |
| `FLAGSMITH_API_URL` | Defaults to `https://api.flagsmith.com` |
| `ROLLBACK_ALLOWED_FLAGS` | Defaults to the three dashboard flags |
| `ANOMALY_MIN_EVENTS` | Defaults to `5` |
| `ANOMALY_FAILURE_RATE` | Defaults to `0.35` |
| `AUTO_DISABLE_FAILURE_RATE` | Defaults to `0.60` |

Keep all secrets in Render's private environment settings. Do not commit them.

## Local development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python app.py
```

Open `http://localhost:5000`. Run tests with `pytest -q`.

## Important limitations before real production use

- Render free services may sleep while idle; the background monitor cannot run while the service is stopped.
- The monitor uses configurable sample-count and failure-rate thresholds, not advanced statistical anomaly detection.
- The seeded AI recommendations dataset is synthetic and intentionally poor to make the demo monitor visible.
- Feature flags do not roll back arbitrary application source code. The checkout selector chooses between two implementations already in the demo application.
- The MVP does not yet include user authentication, role-based permissions, CSRF protection or rate limiting. Do not expose the control dashboard to untrusted users or use it for production feature management until these are added.
- Background monitor state and pending approval tokens are in memory and reset when the service restarts.
