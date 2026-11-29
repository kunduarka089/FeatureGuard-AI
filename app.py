import os
import secrets
import time
import threading
from flask import Flask, request, jsonify, render_template, redirect
from dotenv import load_dotenv

load_dotenv()

from featureguard.database import init_db, save_event, recent_events, event_summary, seed_events_once, database_backend, cleanup_legacy_demo_events_once, cleanup_previous_featureguard_demo_once, cleanup_legacy_recommendation_demo_once, reset_compact_demo_history_once
from featureguard.ai import analyse_events
from featureguard.flagsmith_client import (
    FlagsmithError, list_feature_states, set_feature_enabled
)

app = Flask(__name__)
init_db()
cleanup_legacy_demo_events_once()
cleanup_previous_featureguard_demo_once()
cleanup_legacy_recommendation_demo_once()
reset_compact_demo_history_once()

# Short-lived, one-time approvals. A restart safely invalidates pending approvals.
_pending_rollbacks = {}
APPROVAL_TTL_SECONDS = 300

# The dashboard intentionally exposes three flags: checkout plus two demo flags.
DASHBOARD_FEATURES = [
    {"key": "new_checkout", "event_key": "checkout", "label": "Checkout", "description": "Customer checkout flow", "kind": "release"},
    {"key": "ai_recommendations", "event_key": "ai_recommendations", "label": "AI recommendations", "description": "Personalised product suggestions", "kind": "demo"},
    {"key": "product_filters", "event_key": "product_filters", "label": "Product filters", "description": "Product discovery filters", "kind": "empty"},
]
_monitor_mode = "manual"
_ai_triggered_counts = {}
_ai_reports = {}


def _checkout_regression():
    """Summarise version-tagged checkout events without treating correlation as proof."""
    events = recent_events(10000)
    checkout = [
        event for event in events
        if event.get("feature_name") == "checkout"
        and event.get("metadata", {}).get("feature_version")
        and event.get("metadata", {}).get("source") in {"featureguard_demo_seed", "real_storefront_interaction"}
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
        if event.get("event_name") == "feature_disabled_with_approval"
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
    raw = os.getenv("ROLLBACK_ALLOWED_FLAGS", "new_checkout,ai_recommendations,product_filters")
    return {name.strip() for name in raw.split(",") if name.strip()}




def _ensure_demo_feature_data():
    """Create a compact, reproducible 30-event demo history once."""
    import random
    rng = random.Random(20261129)
    seeded = []
    # Checkout baseline: 8/9 successful (88.9%).
    for index in range(1, 10):
        success = index != 6
        seeded.append({
            "event_name": "checkout_completed" if success else "checkout_failed",
            "feature_name": "checkout",
            "success": success,
            "value": round(rng.uniform(24, 180), 2),
            "metadata": {"source": "featureguard_demo_seed", "seed_dataset": "checkout_v1_compact",
                         "simulated": True, "feature_version": "v1.0",
                         "release_id": "checkout-release-1.0", "attempt": index},
        })
    # Recommendation history: 16/21 successful (76.2%).
    results = [True, True, False, True, True, True, False, True, False, True, True,
               True, False, True, True, False, True, True, True, True, True]
    error_codes = ["RECOMMENDATION_TIMEOUT", "MODEL_FALLBACK", "EMPTY_RESULT"]
    for index, success in enumerate(results, start=1):
        seeded.append({
            "event_name": "recommendation_shown" if success else "recommendation_error",
            "feature_name": "ai_recommendations", "success": success,
            "value": 1 if success else 0,
            "metadata": {"source": "featureguard_demo_seed", "seed_dataset": "recommendations_compact",
                         "simulated": True, "error_code": None if success else rng.choice(error_codes),
                         "attempt": index},
        })
    return seed_events_once("featureguard_demo_history_v4_30_events", seeded)

def _feature_metrics():
    flags = list_feature_states()
    by_name = {flag["name"]: flag for flag in flags}
    events = list(reversed(recent_events(10000)))
    metrics = []
    for definition in DASHBOARD_FEATURES:
        state = by_name.get(definition["key"])
        if state is None:
            continue
        rows = [event for event in events if event["feature_name"] == definition["event_key"]]
        if definition["key"] == "new_checkout":
            rows = [
                event for event in rows
                if event.get("metadata", {}).get("feature_version")
                and event.get("metadata", {}).get("source") in {"featureguard_demo_seed", "real_storefront_interaction"}
            ]
        active_rows = rows
        active_version = None
        if definition["key"] == "new_checkout":
            active_version = "v2.0" if state["enabled"] else "v1.0"
            active_rows = [
                event for event in rows
                if event.get("metadata", {}).get("feature_version") == active_version
            ]
        successes = sum(1 for event in rows if event["success"])
        failures = len(rows) - successes
        active_successes = sum(1 for event in active_rows if event["success"])
        active_failures = len(active_rows) - active_successes
        overall_rate = round(successes / len(rows) * 100, 1) if rows else None
        active_rate = round(active_successes / len(active_rows) * 100, 1) if active_rows else None
        trend = [
            {
                "id": event["id"],
                "success": event["success"],
                "created_at": str(event["created_at"]),
                "event_name": event["event_name"],
                "feature_version": event.get("metadata", {}).get("feature_version"),
            }
            for event in rows[-30:]
        ]
        error_codes = {}
        for event in rows:
            code = event.get("metadata", {}).get("error_code")
            if code:
                error_codes[code] = error_codes.get(code, 0) + 1
        metrics.append({
            **definition,
            "enabled": bool(state["enabled"]),
            "active_version": active_version,
            "events": len(rows),
            "successes": successes,
            "failures": failures,
            "active_events": len(active_rows),
            "active_successes": active_successes,
            "active_failures": active_failures,
            "success_rate": overall_rate,
            "active_success_rate": active_rate,
            "failure_rate": round(active_failures / len(active_rows) * 100, 1) if active_rows else None,
            "average_value": round(sum(float(e["value"]) for e in rows) / len(rows), 2) if rows else None,
            "last_event": trend[-1]["created_at"] if trend else None,
            "trend": trend,
            "error_codes": error_codes,
            "simulated_data": any(e.get("metadata", {}).get("simulated") for e in rows),
            "data_status": "empty" if not rows else "sample" if any(e.get("metadata", {}).get("source") == "featureguard_demo_seed" for e in rows) else "collected",
        })
    return metrics


def _disable_flag_automatically(flag_name, reason):
    try:
        flags = list_feature_states()
        current = next((flag for flag in flags if flag["name"] == flag_name), None)
        if current is None:
            return {"success": False, "error": "Feature flag not found."}
        if not current["enabled"]:
            return {"success": True, "changed": False, "message": "Feature was already OFF."}
        updated = set_feature_enabled(flag_name, False)
        save_event(
            event_name="automatic_feature_disabled",
            feature_name="featureguard",
            success=True,
            value=1,
            metadata={"flag": flag_name, "reason": reason, "mode": "automatic"},
        )
        return {"success": True, "changed": True, "feature": updated, "message": "Feature automatically switched OFF."}
    except FlagsmithError as exc:
        return {"success": False, "error": str(exc)}


@app.get("/api/features")
def get_dashboard_features():
    try:
        _ensure_demo_feature_data()
        metrics = _feature_metrics()
        total_events = sum(item["events"] for item in metrics)
        total_successes = sum(item["successes"] for item in metrics)
        total_failures = sum(item["failures"] for item in metrics)
        flags_on = sum(1 for item in metrics if item["enabled"])
        return jsonify({
            "features": metrics,
            "overview": {
                "events_collected": total_events,
                "flags": len(metrics),
                "flags_on": flags_on,
                "success_rate": round(total_successes / total_events * 100, 1) if total_events else None,
                "total_successes": total_successes,
                "total_failures": total_failures,
            },
            "mode": _monitor_mode,
            "thresholds": {
                "minimum_events": 5,
                "warning_failure_rate": float(os.getenv("ANOMALY_FAILURE_RATE", "0.35")),
                "automatic_disable_success_rate": float(os.getenv("AUTO_DISABLE_SUCCESS_RATE", "0.50")),
            },
        })
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 503


@app.post("/api/features/toggle")
def toggle_dashboard_feature():
    data = request.get_json(silent=True) or {}
    flag_name = str(data.get("flag_name", "")).strip()
    enabled = data.get("enabled")
    allowed = {item["key"] for item in DASHBOARD_FEATURES}
    if flag_name in {"ai_recommendations", "product_filters"} and enabled is True:
        return jsonify({"error": "This demo feature is display-only and cannot be enabled."}), 403
    if flag_name not in allowed or not isinstance(enabled, bool):
        return jsonify({"error": "Choose one of the three dashboard flags and provide an ON/OFF state."}), 400
    try:
        current = next((flag for flag in list_feature_states() if flag["name"] == flag_name), None)
        if current is None:
            return jsonify({"error": "Feature flag not found in this Flagsmith environment."}), 404
        if current["enabled"] == enabled:
            return jsonify({"success": True, "feature": current, "message": "Feature is already in that state."})
        updated = set_feature_enabled(flag_name, enabled)
        return jsonify({"success": True, "feature": updated, "message": f"{flag_name} switched {'ON' if enabled else 'OFF'}."})
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 502


@app.route("/api/monitor/mode", methods=["GET", "POST"])
def monitor_mode():
    global _monitor_mode
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode", "")).lower()
        if mode not in {"manual", "automatic"}:
            return jsonify({"error": "Mode must be manual or automatic."}), 400
        _monitor_mode = mode
    return jsonify({"mode": _monitor_mode})


@app.post("/api/rollback/reject")
def reject_rollback():
    data = request.get_json(silent=True) or {}
    approval_id = str(data.get("approval_id", ""))
    pending = _pending_rollbacks.pop(approval_id, None) if approval_id else None
    flag_name = str(data.get("flag_name", ""))[:100]
    if pending and pending["expires_at"] >= time.time():
        flag_name = pending["feature_name"]
    if not flag_name:
        return jsonify({"error": "A feature name is required to reject this recommendation."}), 400
    save_event(
        event_name="feature_recommendation_rejected",
        feature_name="featureguard",
        success=True,
        value=1,
        metadata={"flag": flag_name, "mode": "manual"},
    )
    return jsonify({"success": True, "message": f"Recommendation for {flag_name} rejected. No feature flag was changed."})


_background_monitor_lock = threading.Lock()
_background_monitor_started = False


def _background_monitor_loop():
    while True:
        time.sleep(15)
        try:
            with app.app_context():
                monitor_anomalies()
        except Exception as exc:
            app.logger.warning("Background feature monitor check failed: %s", type(exc).__name__)


@app.before_request
def _start_background_monitor():
    global _background_monitor_started
    if app.config.get("TESTING") or _background_monitor_started:
        return
    with _background_monitor_lock:
        if not _background_monitor_started:
            worker = threading.Thread(target=_background_monitor_loop, name="featureguard-monitor", daemon=True)
            worker.start()
            _background_monitor_started = True


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/shop")
def shop():
    return render_template("shop.html")


@app.get("/checkout/confirm")
def checkout_confirm():
    try:
        flag = next((f for f in list_feature_states() if f["name"] == "new_checkout"), None)
        if flag is None or flag["enabled"]:
            return redirect("/shop")
    except FlagsmithError:
        return redirect("/shop")
    return render_template("checkout.html")


@app.post("/api/checkout/attempt")
def checkout_attempt():
    """Record a failed attempt only when a real visitor clicks checkout on v2.0."""
    try:
        flag = next((f for f in list_feature_states() if f["name"] == "new_checkout"), None)
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 503
    if flag is None:
        return jsonify({"error": "Checkout feature flag is unavailable."}), 503
    if flag["enabled"]:
        save_event(
            event_name="checkout_failed",
            feature_name="checkout",
            success=False,
            value=1,
            metadata={
                "source": "real_storefront_interaction",
                "feature_version": "v2.0",
                "release_id": "checkout-release-2.0",
                "simulated": False,
                "error_code": "CHECKOUT_VALIDATION_ERROR",
            },
        )
        return jsonify({
            "allowed": False,
            "version": "v2.0",
            "error": "We couldn't complete your order. The new checkout is experiencing a validation problem. Please try again later.",
        }), 409
    return jsonify({"allowed": True, "version": "v1.0", "redirect": "/checkout/confirm"})


@app.post("/api/checkout/confirm")
def confirm_checkout():
    data = request.get_json(silent=True) or {}
    items = data.get("items", [])
    if not isinstance(items, list) or not items or len(items) > 30:
        return jsonify({"error": "Your bag is empty or invalid. Please return to the store."}), 400
    try:
        flag = next((f for f in list_feature_states() if f["name"] == "new_checkout"), None)
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 503
    if flag is None:
        return jsonify({"error": "Checkout feature flag is unavailable."}), 503
    if flag["enabled"]:
        save_event(
            event_name="checkout_failed",
            feature_name="checkout",
            success=False,
            value=1,
            metadata={
                "source": "real_storefront_interaction",
                "feature_version": "v2.0",
                "release_id": "checkout-release-2.0",
                "simulated": False,
                "error_code": "CHECKOUT_VALIDATION_ERROR",
            },
        )
        return jsonify({"error": "The new checkout failed validation. Your order was not placed."}), 409
    save_event(
        event_name="checkout_completed",
        feature_name="checkout",
        success=True,
        value=1,
        metadata={
            "source": "real_storefront_interaction",
            "feature_version": "v1.0",
            "release_id": "checkout-release-1.0",
            "simulated": False,
            "cart_items": len(items),
        },
    )
    return jsonify({"success": True, "message": "Congratulations! Your demo order has been confirmed."})


@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "service": "FeatureGuard AI", "database": database_backend()})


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
    try:
        _ensure_demo_feature_data()
        return jsonify(analyse_events({
            "feature_metrics": _feature_metrics(),
            "overview": "Summarise all three dashboard features.",
        }))
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 503


@app.post("/api/ai/chat")
def ai_chat():
    data = request.get_json(silent=True) or {}
    question = str(data.get("message", "")).strip()[:300]
    if not question:
        return jsonify({"error": "Enter a question first."}), 400
    try:
        return jsonify(analyse_events({
            "feature_metrics": _feature_metrics(),
            "user_question": question,
        }))
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 503


@app.get("/api/monitor/anomalies")
def monitor_anomalies():
    """Require five samples, report sharp drops, and auto-disable below 50% success."""
    global _ai_triggered_counts
    try:
        _ensure_demo_feature_data()
        metrics = _feature_metrics()
    except FlagsmithError as exc:
        return jsonify({"error": str(exc)}), 503

    minimum = max(5, int(os.getenv("ANOMALY_MIN_EVENTS", "5")))
    warning_rate = min(1.0, max(0.0, float(os.getenv("ANOMALY_FAILURE_RATE", "0.35"))))
    auto_success_floor = min(1.0, max(0.0, float(os.getenv("AUTO_DISABLE_SUCCESS_RATE", "0.50"))))
    alerts, insufficient = [], []
    for item in metrics:
        monitored_events = item.get("active_events", item["events"])
        monitored_failures = item.get("active_failures", item["failures"])
        if monitored_events < minimum:
            insufficient.append({"feature_name": item["label"], "events": monitored_events, "required": minimum})
            continue
        successes = monitored_events - monitored_failures
        active_success_rate = successes / monitored_events
        overall_success_rate = (item["success_rate"] / 100) if item.get("success_rate") is not None else active_success_rate
        failure_rate = monitored_failures / monitored_events
        trend = item.get("trend", [])
        recent, previous = trend[-5:], trend[-10:-5]
        recent_rate = sum(1 for event in recent if event["success"]) / len(recent) if recent else active_success_rate
        previous_rate = sum(1 for event in previous if event["success"]) / len(previous) if previous else active_success_rate
        sharp_drop = len(recent) == 5 and len(previous) == 5 and previous_rate - recent_rate >= 0.20
        if failure_rate < warning_rate and not sharp_drop and overall_success_rate >= auto_success_floor:
            continue

        auto_action = None
        if _monitor_mode == "automatic" and overall_success_rate < auto_success_floor and item["enabled"]:
            auto_action = _disable_flag_automatically(
                item["key"], f"Overall dashboard success rate {overall_success_rate:.0%} fell below the {auto_success_floor:.0%} safety floor."
            )
            if auto_action.get("success") and auto_action.get("changed"):
                item["enabled"] = False

        count_key = item["key"] + ":" + _monitor_mode
        report = _ai_reports.get(count_key)
        if _ai_triggered_counts.get(count_key) != monitored_events:
            _ai_triggered_counts[count_key] = monitored_events
            report = analyse_events({
                "triggered_feature": item, "feature_metrics": metrics, "monitor_mode": _monitor_mode,
                "thresholds": {"warning_failure_rate": warning_rate,
                               "automatic_disable_success_rate": auto_success_floor,
                               "minimum_events": minimum, "sharp_drop_detected": sharp_drop},
            })
            _ai_reports[count_key] = report

        baseline = _checkout_regression()["versions"]["v1.0"] if item["key"] == "new_checkout" else None
        alerts.append({
            "feature_name": item["label"], "flag_name": item["key"],
            "events": monitored_events, "failures": monitored_failures,
            "success_rate": round(overall_success_rate * 100, 1),
            "active_success_rate": round(active_success_rate * 100, 1),
            "failure_rate": round(failure_rate * 100, 1),
            "baseline": baseline, "severity": "critical" if overall_success_rate < auto_success_floor else "warning",
            "sharp_drop": sharp_drop, "error_codes": item["error_codes"],
            "simulated_data": item["simulated_data"], "mode": _monitor_mode,
            "enabled": item["enabled"], "automatic_action": auto_action, "ai_report": report,
            "message": f"{item['label']} shows a sharp success-rate decrease." if sharp_drop
                       else f"{item['label']} overall success is {overall_success_rate * 100:.1f}%; active-version success is {active_success_rate * 100:.1f}% across {monitored_events} events.",
        })
    return jsonify({
        "status": "alert" if alerts else ("insufficient_data" if insufficient else "healthy"),
        "mode": _monitor_mode,
        "thresholds": {"minimum_events": minimum, "warning_failure_rate": warning_rate,
                       "automatic_disable_success_rate": auto_success_floor},
        "alerts": alerts, "insufficient_data": insufficient, "features": metrics,
        "checkout_regression": _checkout_regression(),
        "message": f"{len(alerts)} feature performance alert(s) detected." if alerts else
                   (f"Collecting samples: {len(insufficient)} feature(s) need at least {minimum} events."
                    if insufficient else "No sharp performance decrease detected. All monitored features are healthy."),
    })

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

    save_event(
        event_name="feature_disabled_with_approval",
        feature_name="featureguard",
        success=True,
        value=1,
        metadata={
            "action": "manual_feature_disable",
            "flag": feature_name,
            "restored_checkout_version": "v1.0" if feature_name == "new_checkout" else None,
            "reason": pending["reason"],
        },
    )
    message = (
        "Checkout is now using the known-good v1.0 configuration."
        if feature_name == "new_checkout"
        else f"{feature_name} has been switched OFF."
    ) + " Flagsmith confirmed the change."
    return jsonify({
        "success": True,
        "changed": True,
        "feature": updated,
        "reason": pending["reason"],
        "message": message
    })
