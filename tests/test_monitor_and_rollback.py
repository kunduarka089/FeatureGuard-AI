import pytest
from app import app
from featureguard import database
import app as app_module


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test.db")
    database.init_db()
    app.config.update(TESTING=True)
    with app.test_client() as test_client:
        yield test_client


def test_monitor_keeps_seeded_features_healthy_and_product_filters_empty(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
    ])
    response = client.get("/api/monitor/anomalies")
    assert response.status_code == 200
    assert response.json["status"] in {"healthy", "insufficient_data"}
    assert response.json["alerts"] == []
    metrics = {item["key"]: item for item in response.json["features"]}
    assert metrics["new_checkout"]["events"] == 9
    assert metrics["new_checkout"]["success_rate"] == 88.9
    assert metrics["ai_recommendations"]["events"] == 21
    assert metrics["ai_recommendations"]["success_rate"] == 76.2
    assert metrics["ai_recommendations"]["enabled"] is False
    assert metrics["product_filters"]["events"] == 0
    assert metrics["product_filters"]["success_rate"] is None


def test_demo_history_is_seeded_only_once(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
    ])
    first = client.get("/api/features").json["overview"]["events_collected"]
    second = client.get("/api/features").json["overview"]["events_collected"]
    assert first == second == 30



def test_monitor_detects_repeated_failures_for_selected_flag(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": True},
    ])
    for index in range(6):
        response = client.post("/api/events", json={
            "event_name": f"filter_attempt_{index}",
            "feature_name": "product_filters",
            "success": index < 2,
        })
        assert response.status_code == 201

    response = client.get("/api/monitor/anomalies")
    assert response.status_code == 200
    assert response.json["status"] == "alert"
    alert = next(item for item in response.json["alerts"] if item["flag_name"] == "product_filters")
    assert alert["failures"] == 4


def test_rollback_request_requires_allowlisted_enabled_flag(client, monkeypatch):
    monkeypatch.setattr(app_module, "_allowed_rollback_flags", lambda: {"new_checkout"})
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": True}
    ])

    denied = client.post("/api/rollback/request", json={"feature_name": "discount_banner"})
    assert denied.status_code == 403

    prepared = client.post("/api/rollback/request", json={
        "feature_name": "new_checkout",
        "reason": "Test-only incident",
    })
    assert prepared.status_code == 200
    assert prepared.json["proposed_state"] == "OFF"
    assert "approval_id" in prepared.json


def test_rollback_approval_changes_flag_only_after_approval(client, monkeypatch):
    monkeypatch.setattr(app_module, "_allowed_rollback_flags", lambda: {"new_checkout"})
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": True}
    ])
    changed = []
    monkeypatch.setattr(app_module, "set_feature_enabled", lambda name, enabled: (
        changed.append((name, enabled)) or {"name": name, "enabled": enabled}
    ))

    prepared = client.post("/api/rollback/request", json={"feature_name": "new_checkout"})
    approval_id = prepared.json["approval_id"]

    assert changed == []
    approved = client.post("/api/rollback/approve", json={"approval_id": approval_id})
    assert approved.status_code == 200
    assert approved.json["success"] is True
    assert changed == [("new_checkout", False)]

    reused = client.post("/api/rollback/approve", json={"approval_id": approval_id})
    assert reused.status_code == 400
    assert len(changed) == 1


def test_real_checkout_flow_records_only_actual_attempts(client, monkeypatch):
    state = {"enabled": False}
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": state["enabled"]},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
    ])
    monkeypatch.setattr(app_module, "set_feature_enabled", lambda name, enabled: (
        state.update(enabled=enabled) or {"name": name, "enabled": enabled}
    ))

    dashboard = client.get("/api/features")
    assert dashboard.status_code == 200
    before = len([e for e in database.recent_events(10000) if e["feature_name"] == "checkout"])

    # A checkout click with v1 selected opens confirmation; it does not record a failure.
    attempt = client.post("/api/checkout/attempt", json={"item_count": 2})
    assert attempt.status_code == 200
    assert attempt.json["redirect"] == "/checkout/confirm"
    assert len([e for e in database.recent_events(10000) if e["feature_name"] == "checkout"]) == before

    confirmed = client.post("/api/checkout/confirm", json={"items": [{"id": "vase"}]})
    assert confirmed.status_code == 200
    assert confirmed.json["success"] is True

    # Switching the flag ON activates the intentionally broken v2 experience.
    state["enabled"] = True
    for _ in range(6):
        failed = client.post("/api/checkout/attempt", json={"item_count": 2})
        assert failed.status_code == 409
    monitor = client.get("/api/monitor/anomalies")
    assert monitor.status_code == 200
    checkout_alert = next(item for item in monitor.json["alerts"] if item["flag_name"] == "new_checkout")
    assert checkout_alert["events"] == 6
    assert checkout_alert["failure_rate"] == 100.0

    prepared = client.post("/api/rollback/request", json={
        "feature_name": "new_checkout",
        "reason": "Repeated real checkout failures",
    })
    approved = client.post("/api/rollback/approve", json={"approval_id": prepared.json["approval_id"]})
    assert approved.status_code == 200
    assert state["enabled"] is False

    restored = client.post("/api/checkout/confirm", json={"items": [{"id": "vase"}]})
    assert restored.status_code == 200
    regression = client.get("/api/monitor/anomalies").json["checkout_regression"]
    assert regression["current_version"] == "v1.0"
    assert regression["versions"]["v2.0"]["events"] == 6
    assert regression["post_rollback"]["events"] == 1



def test_dashboard_returns_exactly_three_selected_flags_and_empty_last_flag(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
        {"name": "discount_banner", "enabled": True},
        {"name": "show_demo_button", "enabled": True},
    ])
    response = client.get("/api/features")
    assert response.status_code == 200
    assert [item["key"] for item in response.json["features"]] == [
        "new_checkout", "ai_recommendations", "product_filters"
    ]
    assert response.json["features"][1]["events"] == 21
    assert response.json["features"][1]["simulated_data"] is True
    assert response.json["features"][1]["enabled"] is False
    assert response.json["features"][2]["events"] == 0
    assert response.json["features"][2]["success_rate"] is None


def test_monitor_mode_can_switch_between_manual_and_automatic(client):
    manual = client.post("/api/monitor/mode", json={"mode": "manual"})
    assert manual.status_code == 200
    automatic = client.post("/api/monitor/mode", json={"mode": "automatic"})
    assert automatic.status_code == 200
    assert automatic.json["mode"] == "automatic"
    invalid = client.post("/api/monitor/mode", json={"mode": "turbo"})
    assert invalid.status_code == 400
    app_module._monitor_mode = "manual"


def test_automatic_mode_disables_flags_past_the_severe_benchmark(client, monkeypatch):
    state = {
        "new_checkout": False,
        "ai_recommendations": False,
        "product_filters": True,
    }
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": name, "enabled": enabled}
        for name, enabled in state.items()
    ])
    def set_flag(name, enabled):
        state[name] = enabled
        return {"name": name, "enabled": enabled}
    monkeypatch.setattr(app_module, "set_feature_enabled", set_flag)
    app_module._monitor_mode = "automatic"

    for index in range(10):
        client.post("/api/events", json={
            "event_name": f"filter_attempt_{index}",
            "feature_name": "product_filters",
            "success": index < 3,
        })

    response = client.get("/api/monitor/anomalies")
    assert response.status_code == 200
    assert state["ai_recommendations"] is False
    assert state["product_filters"] is False
    alerts = {item["flag_name"]: item for item in response.json["alerts"]}
    assert alerts["product_filters"]["automatic_action"]["changed"] is True
    app_module._monitor_mode = "manual"


def test_demo_metrics_have_exact_compact_targets(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
    ])
    data = client.get("/api/features").json
    assert data["overview"]["events_collected"] == 30
    metrics = {item["key"]: item for item in data["features"]}
    assert metrics["new_checkout"]["success_rate"] == 88.9
    assert metrics["ai_recommendations"]["success_rate"] == 76.2
    monitor = client.get("/api/monitor/anomalies").json
    assert monitor["thresholds"]["minimum_events"] == 5
    assert monitor["thresholds"]["automatic_disable_success_rate"] == 0.5


def test_demo_only_flags_cannot_be_enabled(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
    ])
    for flag in ("ai_recommendations", "product_filters"):
        response = client.post("/api/features/toggle", json={"flag_name": flag, "enabled": True})
        assert response.status_code == 403


def test_demo_metrics_have_exact_compact_targets(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
    ])
    data = client.get("/api/features").json
    assert data["overview"]["events_collected"] == 30
    metrics = {item["key"]: item for item in data["features"]}
    assert metrics["new_checkout"]["success_rate"] == 88.9
    assert metrics["ai_recommendations"]["success_rate"] == 76.2
    monitor = client.get("/api/monitor/anomalies").json
    assert monitor["thresholds"]["minimum_events"] == 5
    assert monitor["thresholds"]["automatic_disable_success_rate"] == 0.5


def test_demo_only_flags_cannot_be_enabled(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
    ])
    for flag in ("ai_recommendations", "product_filters"):
        response = client.post("/api/features/toggle", json={"flag_name": flag, "enabled": True})
        assert response.status_code == 403


def test_automatic_checkout_uses_dashboard_success_rate_for_shutoff(client, monkeypatch):
    state = {"enabled": True}
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": state["enabled"]},
        {"name": "ai_recommendations", "enabled": False},
        {"name": "product_filters", "enabled": False},
    ])
    def set_flag(name, enabled):
        state["enabled"] = enabled
        return {"name": name, "enabled": enabled}
    monkeypatch.setattr(app_module, "set_feature_enabled", set_flag)
    app_module._monitor_mode = "automatic"
    client.get("/api/features")  # Seeds the 9-event, 88.9% checkout baseline.

    for _ in range(5):
        assert client.post("/api/checkout/attempt", json={}).status_code == 409
    first = client.get("/api/monitor/anomalies").json
    checkout = next(item for item in first["alerts"] if item["flag_name"] == "new_checkout")
    assert checkout["active_success_rate"] == 0.0
    assert checkout["success_rate"] > 50.0
    assert state["enabled"] is True
    assert checkout["automatic_action"] is None

    for _ in range(4):
        assert client.post("/api/checkout/attempt", json={}).status_code == 409
    second = client.get("/api/monitor/anomalies").json
    checkout = next(item for item in second["alerts"] if item["flag_name"] == "new_checkout")
    assert checkout["success_rate"] < 50.0
    assert checkout["automatic_action"]["changed"] is True
    assert state["enabled"] is False
    app_module._monitor_mode = "manual"
