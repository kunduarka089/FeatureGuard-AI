import os
import secrets
import time
from flask import Flask, request, jsonify, render_template
from dotenv import load_dotenv
from featureguard.database import init_db, save_event, recent_events, event_summary
from featureguard.ai import analyse_events
from featureguard.flagsmith_client import (
    FlagsmithError, list_feature_states, set_feature_enabled
)

load_dotenv()
app = Flask(__name__)
init_db()

# Short-lived, one-time approvals. A restart safely invalidates pending approvals.
_pending_rollbacks = {}
APPROVAL_TTL_SECONDS = 300


def _checkout_regression():
    """Summarise version-tagged checkout events without treating correlation as proof."""
    events = recent_events(1000)
    checkout = [
        event for event in events
        if event.get("feature_name") == "checkout"
        and event.get("metadata", {}).get("feature_version")
    ]
    versions = {}
    for version in ("v1.0", "v2.0"):
        rows = [e for e in checkout if e["metadata"].get("feature_version") == version]
        failures = sum(1 for e in rows if not e["success"])
        versions[version] = {
            "events": len(rows),
            "failures": failures,
            "successes": len(rows) - failures,
            "failure_rate": round(failures / len(rows), 3) if rows else None,
        }
    v2_rows = [e for e in checkout if e["metadata"].get("feature_version") == "v2.0"]
    errors = {}
    for event in v2_rows:
        code = event.get("metadata", {}).get("error_code")
        if code:
            errors[code] = errors.get(code, 0) + 1
    try:
        flag = next((f for f in list_feature_states() if f["name"] == "new_checkout"), None)
        current_version = "v2.0" if flag and flag["enabled"] else "v1.0"
    except FlagsmithError:
        current_version = checkout[0].get("metadata", {}).get("feature_version", "v1.0") if checkout else "v1.0"
    rollback_events = [
        event for event in events
        if event.get("event_name") == "rollback_approved"
        and event.get("metadata", {}).get("restored_checkout_version") == "v1.0"
    ]
    latest_rollback_id = rollback_events[0]["id"] if rollback_events else None
    post_rollback_rows = [
        event for event in checkout
        if latest_rollback_id is not None
        and event["id"] > latest_rollback_id
        and event.get("metadata", {}).get("feature_version") == "v1.0"
    ]
    post_rollback_failures = sum(1 for event in post_rollback_rows if not event["success"])
    post_rollback = {
        "events": len(post_rollback_rows),
        "failures": post_rollback_failures,
        "successes": len(post_rollback_rows) - post_rollback_failures,
        "failure_rate": round(post_rollback_failures / len(post_rollback_rows), 3) if post_rollback_rows else None,
    }
    return {
        "feature_name": "checkout",
        "current_version": current_version,
        "versions": versions,
        "post_rollback": post_rollback,
        "v2_error_codes": errors,
        "release_id": next((e.get("metadata", {}).get("release_id") for e in v2_rows if e.get("metadata", {}).get("release_id")), None),
        "simulated_data": any(e.get("metadata", {}).get("simulated") for e in checkout),
    }


def _allowed_rollback_flags():
    raw = os.getenv("ROLLBACK_ALLOWED_FLAGS", "new_checkout")
    return {name.strip() for name in raw.split(",") if name.strip()}


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/shop")
def shop():
    return render_template("shop.html")


@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "service": "FeatureGuard AI"})


@app.post("/api/events")
def ingest_event():
    data = request.get_json(silent=True) or {}
    if not data.get("event_name"):
        return jsonify({"error": "event_name is required"}), 400
    try:
        value = float(data.get("value", 1) or 0)
    except (TypeError, ValueError):
        return jsonify({"error": "value must be numeric"}), 400
    metadata = data.get("metadata", {})
    if not isinstance(metadata, dict):
        return jsonify({"error": "metadata must be an object"}), 400
    event_id = save_event(
        event_name=str(data["event_name"])[:100],
        feature_name=str(data.get("feature_name", "unknown"))[:100],
        success=bool(data.get("success", True)),
        value=value,
        metadata=metadata
    )
    return jsonify({"accepted": True, "event_id": event_id}), 201


@app.get("/api/events")
def get_events():
    # Exclude legacy events that used the feature-flag name as an app feature.
    return jsonify([event for event in recent_events() if event["feature_name"] != "new_checkout"])


@app.get("/api/summary")
def summary():
    # new_checkout is the selector flag, not an application feature event.
    return jsonify([item for item in event_summary() if item["feature_name"] != "new_checkout"])


@app.post("/api/ai/analyse")
def ai_analyse():
    return jsonify(analyse_events({
        "feature_metrics": [item for item in event_summary() if item["feature_name"] != "new_checkout"],
        "checkout_regression": _checkout_regression(),
    }))


@app.get("/api/monitor/anomalies")
def monitor_anomalies():
    """Detect checkout-version regressions plus generic feature failure spikes."""
    min_events = max(3, int(os.getenv("ANOMALY_MIN_EVENTS", "3")))
    failure_threshold = min(1.0, max(0.0, float(os.getenv("ANOMALY_FAILURE_RATE", "0.5"))))
    regression = _checkout_regression()
    alerts = []
    v1 = regression["versions"]["v1.0"]
    v2 = regression["versions"]["v2.0"]
    if regression["current_version"] == "v2.0" and v2["events"] >= min_events and v2["failure_rate"] is not None and v2["failure_rate"] >= failure_threshold:
        alerts.append({
            "feature_name": "checkout",
            "events": v2["events"],
            "failures": v2["failures"],
            "failure_rate": v2["failure_rate"],
            "severity": "high" if v2["failure_rate"] >= 0.8 else "warning",
            "message": (
                f"Checkout v2.0 has {v2['failures']} failures in {v2['events']} attempts "
                f"({round(v2['failure_rate'] * 100)}%)."
            ),
            "baseline": v1,
            "current_version": "v2.0",
            "error_codes": regression["v2_error_codes"],
            "release_id": regression["release_id"],
            "simulated_data": regression["simulated_data"],
        })
    features = event_summary()
    insufficient = []
    for item in features:
        if item["feature_name"] in {"checkout", "new_checkout"}:
            # checkout is analysed by release version; new_checkout is only its selector flag.
            continue
        if int(item["events"]) < min_events:
            insufficient.append({
                "feature_name": item["feature_name"],
                "events": int(item["events"]),
                "failures": int(item["failures"] or 0),
                "failure_rate": float(item["failure_rate"] or 0),
            })
        elif float(item["failure_rate"] or 0) >= failure_threshold:
            alerts.append({
                "feature_name": item["feature_name"],
                "events": int(item["events"]),
                "failures": int(item["failures"] or 0),
                "failure_rate": float(item["failure_rate"] or 0),
                "severity": "high" if float(item["failure_rate"] or 0) >= 0.8 else "warning",
                "message": f"{item['failures']} of {item['events']} events failed ({round(float(item['failure_rate']) * 100)}%).",
            })
    return jsonify({
        "status": "alert" if alerts else ("insufficient_data" if insufficient else "healthy"),
        "thresholds": {"minimum_events": min_events, "failure_rate": failure_threshold},
        "alerts": alerts,
        "insufficient_data": insufficient,
        "checkout_regression": regression,
        "message": (
            "Potential feature regression detected. Compare versions and investigate; correlation is not proof of cause."
            if alerts else
            "Not enough events yet to assess every feature reliably."
            if insufficient else
            "No feature crossed the configured failure threshold."
        ),
    })


@app.post("/api/demo/deploy-v2")
def demo_deploy_v2():
    """Demo release: turn on the Flagsmith selector that routes checkout to v2.0."""
    try:
        current = next((f for f in list_feature_states() if f["name"] == "new_checkout"), None)
        if current is None:
            return jsonify({"error": "The new_checkout selector was not found."}), 404
        updated = current if current["enabled"] else set_feature_enabled("new_checkout", True)
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({
        "success": True,
        "version": "v2.0",
        "flag": updated,
        "message": "Checkout v2.0 is now selected by Flagsmith. Generate test traffic to exercise the demo regression."
    })


@app.post("/api/demo/generate-traffic")
def demo_generate_traffic():
    """Create clearly-labelled, deterministic sample traffic for the hackathon demo."""
    try:
        flags = list_feature_states()
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 503
    selected = next((f for f in flags if f["name"] == "new_checkout"), None)
    if selected is None:
        return jsonify({"error": "The new_checkout selector was not found."}), 404
    version = "v2.0" if selected["enabled"] else "v1.0"
    if version == "v2.0":
        outcomes = [True, False, False, True, False, False, True, False, False, True]
        error_code = "CHECKOUT_VALIDATION_ERROR"
    else:
        outcomes = [True] * 10
        error_code = None
    for index, success in enumerate(outcomes, start=1):
        metadata = {
            "source": "featureguard_demo_traffic",
            "feature_version": version,
            "release_id": "checkout-release-2.0" if version == "v2.0" else "checkout-release-1.0",
            "simulated": True,
            "attempt": index,
        }
        if not success:
            metadata["error_code"] = error_code
        save_event(
            event_name="checkout_completed" if success else "checkout_failed",
            feature_name="checkout",
            success=success,
            value=1,
            metadata=metadata,
        )
    return jsonify({
        "success": True,
        "version": version,
        "events_created": len(outcomes),
        "failures": sum(1 for outcome in outcomes if not outcome),
        "simulated": True,
        "message": f"Recorded 10 clearly labelled demo checkout attempts for {version}."
    }), 201


@app.get("/api/flagsmith/flags")
def flagsmith_flags():
    try:
        return jsonify({"configured": True, "flags": list_feature_states()})
    except FlagsmithError as exc:
        return jsonify({"configured": False, "error": str(exc)}), 503


@app.post("/api/rollback/request")
def request_rollback():
    data = request.get_json(silent=True) or {}
    feature_name = str(data.get("feature_name", "")).strip()
    reason = str(data.get("reason", "FeatureGuard detected a possible incident."))[:300]
    if feature_name not in _allowed_rollback_flags():
        return jsonify({"error": "This flag is not on the rollback allowlist."}), 403
    try:
        flags = list_feature_states()
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 503
    target = next((item for item in flags if item["name"] == feature_name), None)
    if target is None:
        return jsonify({"error": "Flag not found in the configured Flagsmith environment."}), 404
    if not target["enabled"]:
        return jsonify({"error": "This flag is already OFF; no rollback is needed."}), 409

    approval_id = secrets.token_urlsafe(24)
    _pending_rollbacks[approval_id] = {
        "feature_name": feature_name,
        "reason": reason,
        "expires_at": time.time() + APPROVAL_TTL_SECONDS,
    }
    return jsonify({
        "approval_id": approval_id,
        "feature_name": feature_name,
        "current_state": "ON",
        "proposed_state": "OFF",
        "reason": reason,
        "expires_in_seconds": APPROVAL_TTL_SECONDS,
        "message": "Rollback prepared. Nothing has changed yet; explicit approval is required."
    })


@app.post("/api/rollback/approve")
def approve_rollback():
    data = request.get_json(silent=True) or {}
    approval_id = str(data.get("approval_id", ""))
    pending = _pending_rollbacks.pop(approval_id, None)
    if not pending or pending["expires_at"] < time.time():
        return jsonify({"error": "Approval is missing, expired, or already used. Request a new rollback."}), 400

    feature_name = pending["feature_name"]
    if feature_name not in _allowed_rollback_flags():
        return jsonify({"error": "This flag is no longer on the rollback allowlist."}), 403
    try:
        # set_feature_enabled creates, publishes and independently verifies the new Flagsmith version.
        updated = set_feature_enabled(feature_name, False)
    except FlagsmithError as exc:
        return jsonify({"error": str(exc), "changed": False}), 502

    if feature_name == "new_checkout":
        save_event(
            event_name="rollback_approved",
            feature_name="featureguard",
            success=True,
            value=1,
            metadata={
                "action": "flagsmith_feature_version_rollback",
                "flag": feature_name,
                "restored_checkout_version": "v1.0",
                "reason": pending["reason"],
            },
        )
    message = (
        "Rollback complete. Checkout is now using the known-good v1.0 configuration; Flagsmith confirmed the change."
        if feature_name == "new_checkout"
        else f"Rollback complete. {feature_name} is OFF and Flagsmith confirmed the new state."
    )
    return jsonify({
        "success": True,
        "changed": True,
        "feature": updated,
        "reason": pending["reason"],
        "message": message
    })
