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


def test_monitor_reports_insufficient_data(client):
    response = client.get("/api/monitor/anomalies")
    assert response.status_code == 200
    assert response.json["status"] in {"healthy", "insufficient_data"}
    assert "alerts" in response.json


def test_monitor_detects_repeated_failures(client):
    for index in range(3):
        response = client.post("/api/events", json={
            "event_name": f"checkout_attempt_{index}",
            "feature_name": "shopping_bag",
            "success": index == 0,
        })
        assert response.status_code == 201

    response = client.get("/api/monitor/anomalies")
    assert response.status_code == 200
    assert response.json["status"] == "alert"
    assert response.json["alerts"][0]["feature_name"] == "shopping_bag"
    assert response.json["alerts"][0]["failures"] == 2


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
    checkout_alert = next(a for a in detected.json["alerts"] if a["feature_name"] == "checkout")
    assert checkout_alert["failure_rate"] == 0.6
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
