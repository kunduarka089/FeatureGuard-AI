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


def test_monitor_reports_seeded_demo_feature(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": True},
        {"name": "product_filters", "enabled": False},
    ])
    response = client.get("/api/monitor/anomalies")
    assert response.status_code == 200
    assert response.json["status"] == "alert"
    alert = next(item for item in response.json["alerts"] if item["flag_name"] == "ai_recommendations")
    assert alert["events"] == 12
    assert alert["success_rate"] == 25.0
    assert alert["simulated_data"] is True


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


def test_versioned_checkout_demo_detects_regression_and_recovers(client, monkeypatch):
    state = {"enabled": False}
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": state["enabled"]}
    ])
    def set_flag(name, enabled):
        state["enabled"] = enabled
        return {"name": name, "enabled": enabled}
    monkeypatch.setattr(app_module, "set_feature_enabled", set_flag)

    baseline = client.post("/api/demo/generate-traffic")
    assert baseline.status_code == 201
    assert baseline.json["version"] == "v1.0"
    assert baseline.json["failures"] == 0

    release = client.post("/api/demo/deploy-v2")
    assert release.status_code == 200
    assert release.json["version"] == "v2.0"

    regression = client.post("/api/demo/generate-traffic")
    assert regression.status_code == 201
    assert regression.json["failures"] == 6

    detected = client.get("/api/monitor/anomalies")
    assert detected.status_code == 200
    checkout_alert = next((a for a in detected.json["alerts"] if a["flag_name"] == "new_checkout"), None)
    assert checkout_alert is not None, detected.json
    assert checkout_alert["failure_rate"] == 60.0
    assert checkout_alert["baseline"]["failure_rate"] == 0
    assert checkout_alert["simulated_data"] is True

    prepared = client.post("/api/rollback/request", json={
        "feature_name": "new_checkout",
        "reason": "Regression confirmed in the test scenario",
    })
    assert prepared.status_code == 200
    approved = client.post("/api/rollback/approve", json={
        "approval_id": prepared.json["approval_id"]
    })
    assert approved.status_code == 200
    assert state["enabled"] is False

    post_rollback = client.post("/api/demo/generate-traffic")
    assert post_rollback.status_code == 201
    assert post_rollback.json["version"] == "v1.0"
    recovered = client.get("/api/monitor/anomalies")
    assert recovered.status_code == 200
    assert not any(a["feature_name"] == "checkout" for a in recovered.json["alerts"])
    regression_state = recovered.json["checkout_regression"]
    assert regression_state["current_version"] == "v1.0"
    assert regression_state["post_rollback"]["events"] == 10
    assert regression_state["post_rollback"]["failure_rate"] == 0


def test_dashboard_returns_exactly_three_selected_flags_and_empty_last_flag(client, monkeypatch):
    monkeypatch.setattr(app_module, "list_feature_states", lambda: [
        {"name": "new_checkout", "enabled": False},
        {"name": "ai_recommendations", "enabled": True},
        {"name": "product_filters", "enabled": False},
        {"name": "discount_banner", "enabled": True},
        {"name": "show_demo_button", "enabled": True},
    ])
    response = client.get("/api/features")
    assert response.status_code == 200
    assert [item["key"] for item in response.json["features"]] == [
        "new_checkout", "ai_recommendations", "product_filters"
    ]
    assert response.json["features"][1]["events"] == 12
    assert response.json["features"][1]["simulated_data"] is True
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
        "ai_recommendations": True,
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
