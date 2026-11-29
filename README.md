# FeatureGuard AI

A feature-flag performance monitor and AI-assisted recovery demo, using Flagsmith and xAI.

## Demo experience

### Customer storefront
- The checkout flag starts **OFF**, selecting the working v1.0 checkout.
- Add products to the bag and choose **Continue to checkout**.
- The site opens an order-confirmation page. Confirming shows a congratulations popup, records one successful checkout, clears the bag and returns to the storefront.
- Turning the checkout flag **ON** selects v2.0, which deliberately fails validation. Each actual click on Continue to checkout records exactly one failed attempt and shows an error popup.
- No background task, page refresh, dashboard refresh or generated traffic creates checkout failures.

### Dashboard
- Feature switches and FeatureMind performance are combined into one card per flag.
- Checkout has 9 compact baseline events (88.9% success).
- AI recommendations has 21 reproducible events (76.2% success). The flag is OFF, but its historical performance remains visible.
- Product filters remains empty.
- The dashboard contains 30 demo events total. The monitor evaluates the currently active checkout version, so v1 events cannot hide failures from v2.
- Manual mode presents an AI report and approval/rejection actions. After at least 5 samples, the monitor reports sharp performance drops. Automatic mode switches a feature OFF only when its success rate falls below 50%.
- AI chat is concise and includes graphical analysis; Analyse all features generates a three-feature overview.

## Persistent demo history

The 30 seed events are inserted exactly once using a unique database seed key and a transaction. The one-time migration removes the previous oversized demo batches and prior storefront test attempts, while leaving unrelated event records intact. Reopening the dashboard or redeploying the application does not create another copy. New real storefront interactions are appended to the same event table.

**Use PostgreSQL for persistent hosting.** Set `DATABASE_URL` on Render to the internal connection URL for the Render Postgres instance. If it is missing, the app falls back to local SQLite, which is not durable across Render redeploys. The current free Render Postgres instance is scheduled to expire on **28 December 2026**; back it up or move it to a durable plan before then.

## Monitoring thresholds

| Setting | Default | Behaviour |
|---|---:|---|
| `ANOMALY_MIN_EVENTS` | 5 | Minimum active-version samples before evaluation (never below 5) |
| `ANOMALY_FAILURE_RATE` | 35% | Trigger an AI investigation |
| `AUTO_DISABLE_SUCCESS_RATE` | 50% | Automatic mode switches the active flag OFF below this success rate |

The monitor checks every 10 seconds from the dashboard and also runs server-side while the Render process is awake. Render's free web service sleeps while idle, so this is not guaranteed always-on monitoring.

## Environment variables

- `DATABASE_URL`: Render PostgreSQL connection URL (recommended for persistent history)
- `XAI_API_KEY`, `XAI_BASE_URL`, `XAI_MODEL`: xAI Grok connection
- `FLAGSMITH_API_TOKEN`, `FLAGSMITH_ENVIRONMENT_KEY`, `FLAGSMITH_API_URL`: server-side Flagsmith Management API
- `ROLLBACK_ALLOWED_FLAGS`: flags permitted for approved/automatic shutoff
- `ANOMALY_MIN_EVENTS`, `ANOMALY_FAILURE_RATE`, `AUTO_DISABLE_SUCCESS_RATE`: monitor thresholds

Keep credentials in Render's environment settings; never commit secrets.

## Local development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python app.py
```

Run tests with `pytest -q`.

## Production caveats

- The compact 30-event seeded datasets are synthetic demo history, not real customer behaviour.
- The v2 checkout failure is deliberately simulated for the demo.
- Flagsmith switches a feature configuration; it does not revert source code.
- Before real customers, add authentication, role-based permissions, CSRF protection and rate limiting to the dashboard/control APIs.
- Render free services sleep while idle, and the existing free Postgres database has a scheduled expiry.
