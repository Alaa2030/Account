from fastapi.testclient import TestClient

from app import sample_data as s
from app.engines import inventory, routing, scheduling
from app.main import app

client = TestClient(app)


def test_schedule_respects_machine_and_precedence():
    down = [{"machine": "تعبئة-1", "start": 5, "end": 12}]
    r = scheduling.solve(s.operations(), downtime=down, time_limit=5)
    by_m = {}
    for t in r["tasks"]:
        by_m.setdefault(t["machine"], []).append(t)
    for ts in by_m.values():
        ts.sort(key=lambda t: t["start"])
        for a, b in zip(ts, ts[1:]):
            assert a["end"] <= b["start"]
    for t in by_m.get("تعبئة-1", []):
        assert t["end"] <= 5 or t["start"] >= 12
    by_j = {}
    for t in r["tasks"]:
        by_j.setdefault(t["job_id"], []).append(t)
    for ts in by_j.values():
        ts.sort(key=lambda t: t["op_seq"])
        for a, b in zip(ts, ts[1:]):
            assert a["end"] <= b["start"]
    assert r["kpis"]["weighted_tardiness"] <= r["baseline_kpis"]["weighted_tardiness"]


def test_inventory_budget_and_moq():
    r = inventory.solve(s.items(), budget=20000)
    assert r["kpis"]["total_order_cost"] <= 20000
    for it in r["items"]:
        assert it["order_qty"] % it["moq"] == 0
        assert it["order_qty"] <= it["suggested_qty"]


def test_inventory_orders_below_reorder_point():
    items = [{"sku": "A", "on_hand": 10, "on_order": 0, "lead_time_days": 5, "unit_cost": 1, "moq": 10,
              "demand_history": ";".join(["10"] * 20)}]
    r = inventory.solve(items)
    assert r["items"][0]["order_qty"] >= 50 and r["items"][0]["stockout_risk"]


def test_routing_capacity_and_coverage():
    vs = s.vehicles()
    r = routing.solve(s.DEPOT, s.customers(), vs, time_limit=3)
    caps = {v["id"]: v["capacity"] for v in vs}
    for rt in r["routes"]:
        assert rt["load"] <= caps[rt["vehicle"]]
    assert r["kpis"]["customers_served"] + r["kpis"]["customers_unserved"] == len(s.customers())


def test_api_flow():
    ops = client.get("/api/sample/operations").json()
    res = client.post("/api/schedule", json={"operations": ops, "time_limit": 3}).json()
    rid = res["run_id"]
    assert client.post(f"/api/runs/{rid}/status", json={"status": "approved"}).json()["ok"]
    assert client.get(f"/api/runs/{rid}").json()["status"] == "approved"
    csv_text = client.get(f"/api/runs/{rid}/export").text
    assert "job_id" in csv_text
    up = client.post("/api/upload", files={"file": ("inv.csv", open("sample_data/inventory.csv", "rb"), "text/csv")})
    assert up.status_code == 200 and len(up.json()) == len(s.items())
    assert client.post("/api/schedule", json={"operations": []}).status_code == 400
