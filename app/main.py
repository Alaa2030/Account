"""واجهة برمجة منصة القرار التشغيلي (FastAPI)."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import time
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import sample_data
from .engines import inventory, routing, scheduling

BASE = Path(__file__).resolve().parent.parent
DB_PATH = BASE / "data" / "decisions.db"

app = FastAPI(title="منصة القرار التشغيلي", version="0.1.0")


# ---------------------------------------------------------------- سجل القرارات
def db():
    DB_PATH.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS runs(
        id INTEGER PRIMARY KEY AUTOINCREMENT, engine TEXT, created REAL, status TEXT,
        params TEXT, kpis TEXT, result TEXT, note TEXT)""")
    return con


def save_run(engine, params, result):
    with db() as con:
        cur = con.execute("INSERT INTO runs(engine, created, status, params, kpis, result) VALUES (?,?,?,?,?,?)",
                          (engine, time.time(), "proposed", json.dumps(params, ensure_ascii=False),
                           json.dumps(result.get("kpis"), ensure_ascii=False), json.dumps(result, ensure_ascii=False)))
        return cur.lastrowid


def _run(engine, fn, params):
    try:
        t = time.time()
        result = fn()
        result["solve_seconds"] = round(time.time() - t, 2)
    except ValueError as e:
        raise HTTPException(400, str(e))
    result["run_id"] = save_run(engine, params, result)
    return result


# ---------------------------------------------------------------- نماذج الطلبات
class ScheduleReq(BaseModel):
    operations: list[dict]
    downtime: list[dict] = []
    weights: dict = Field(default_factory=lambda: {"tardiness": 10, "makespan": 1})
    time_limit: int = 10


class InventoryReq(BaseModel):
    items: list[dict]
    service_level: float = 0.95
    review_days: int = 7
    budget: float | None = None
    time_limit: int = 10


class RoutingReq(BaseModel):
    depot: dict
    customers: list[dict]
    vehicles: list[dict]
    speed_kmh: float = 40
    use_time_windows: bool = True
    shift_start_min: int = 420
    time_limit: int = 10


class StatusReq(BaseModel):
    status: str
    note: str = ""


# ---------------------------------------------------------------- المحركات
@app.post("/api/schedule")
def api_schedule(r: ScheduleReq):
    return _run("schedule", lambda: scheduling.solve(r.operations, r.downtime, r.weights, min(r.time_limit, 60)),
                {"downtime": r.downtime, "weights": r.weights, "n_ops": len(r.operations)})


@app.post("/api/inventory")
def api_inventory(r: InventoryReq):
    return _run("inventory", lambda: inventory.solve(r.items, r.service_level, r.review_days, r.budget,
                                                     min(r.time_limit, 60)),
                {"service_level": r.service_level, "review_days": r.review_days, "budget": r.budget,
                 "n_items": len(r.items)})


@app.post("/api/routing")
def api_routing(r: RoutingReq):
    return _run("routing", lambda: routing.solve(r.depot, r.customers, r.vehicles, r.speed_kmh,
                                                 min(r.time_limit, 60), r.use_time_windows, r.shift_start_min),
                {"speed_kmh": r.speed_kmh, "n_customers": len(r.customers), "n_vehicles": len(r.vehicles)})


# ---------------------------------------------------------------- البيانات
SAMPLES = {
    "operations": sample_data.operations, "inventory": sample_data.items,
    "customers": sample_data.customers, "vehicles": sample_data.vehicles,
}


@app.get("/api/sample/{kind}")
def api_sample(kind: str):
    if kind == "depot":
        return sample_data.DEPOT
    if kind not in SAMPLES:
        raise HTTPException(404, "نوع غير معروف")
    return SAMPLES[kind]()


@app.get("/api/template/{kind}")
def api_template(kind: str):
    """تحميل ملف CSV نموذجي لملئه ببيانات الشركة."""
    if kind not in SAMPLES:
        raise HTTPException(404, "نوع غير معروف")
    rows = SAMPLES[kind]()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
    return StreamingResponse(io.BytesIO(("﻿" + buf.getvalue()).encode("utf-8")), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename={kind}.csv"})


@app.post("/api/upload")
async def api_upload(file: UploadFile = File(...)):
    """رفع CSV أو Excel وإرجاع الصفوف كـ JSON."""
    raw = await file.read()
    name = (file.filename or "").lower()
    try:
        if name.endswith((".xlsx", ".xls")):
            df = pd.read_excel(io.BytesIO(raw))
        else:
            df = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig", dtype={"demand_history": str})
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"تعذر قراءة الملف: {e}")
    df.columns = [str(c).strip() for c in df.columns]
    df = df.where(pd.notnull(df), None)
    return json.loads(df.to_json(orient="records", force_ascii=False))


# ---------------------------------------------------------------- سجل القرارات والاعتماد
@app.get("/api/runs")
def api_runs(limit: int = 50):
    with db() as con:
        rows = con.execute("SELECT id, engine, created, status, kpis, note FROM runs ORDER BY id DESC LIMIT ?",
                           (limit,)).fetchall()
    return [{**dict(r), "kpis": json.loads(r["kpis"] or "null")} for r in rows]


@app.get("/api/runs/{run_id}")
def api_run(run_id: int):
    with db() as con:
        r = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if not r:
        raise HTTPException(404, "غير موجود")
    return {**dict(r), "kpis": json.loads(r["kpis"]), "result": json.loads(r["result"]),
            "params": json.loads(r["params"])}


@app.post("/api/runs/{run_id}/status")
def api_run_status(run_id: int, s: StatusReq):
    if s.status not in ("proposed", "approved", "rejected"):
        raise HTTPException(400, "حالة غير صالحة")
    with db() as con:
        n = con.execute("UPDATE runs SET status=?, note=? WHERE id=?", (s.status, s.note, run_id)).rowcount
    if not n:
        raise HTTPException(404, "غير موجود")
    return {"ok": True}


@app.get("/api/runs/{run_id}/export")
def api_export(run_id: int):
    """تصدير القرار كملف CSV لإدخاله في الـERP."""
    run = api_run(run_id)
    res = run["result"]
    if run["engine"] == "schedule":
        rows = res["tasks"]
    elif run["engine"] == "inventory":
        rows = [{k: i[k] for k in ("sku", "name", "order_qty", "order_cost", "action", "reorder_point",
                                   "safety_stock")} for i in res["items"]]
    else:
        rows = [{"vehicle": r["vehicle"], "stop_no": n, **{k: s[k] for k in ("id", "name", "demand", "arrival_min")}}
                for r in res["routes"] for n, s in enumerate(r["stops"], start=1)]
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return StreamingResponse(io.BytesIO(("﻿" + buf.getvalue()).encode("utf-8")), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename=decision-{run_id}.csv"})


@app.get("/api/health")
def health():
    return {"ok": True}


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")
