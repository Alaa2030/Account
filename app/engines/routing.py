"""محرك مسارات التوزيع (CVRP مع نوافذ زمنية اختيارية) باستخدام OR-Tools Routing.

المدخلات:
  depot:     {name, lat, lon}
  customers: [{id, name, lat, lon, demand, tw_start, tw_end (دقائق من بداية اليوم، اختياري), service_min}]
  vehicles:  [{id, capacity, cost_per_km}]
  speed_kmh: متوسط السرعة
"""
from __future__ import annotations

import math

from ortools.constraint_solver import pywrapcp, routing_enums_pb2


def haversine_km(a, b):
    r = 6371.0
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h)) * 1.3  # معامل 1.3 لتقريب مسافة الطريق الفعلية


def _route_km(seq, pts):
    return sum(haversine_km(pts[seq[i]], pts[seq[i + 1]]) for i in range(len(seq) - 1))


def baseline(customers, vehicles, pts):
    """خط الأساس: أقرب جار مع ملء العربية حتى سعتها (طريقة الإرسال اليدوي الشائعة)."""
    remaining = set(range(1, len(pts)))
    total = 0.0
    trips = 0
    vi = 0
    while remaining and vi < len(vehicles) * 10:
        cap = float(vehicles[vi % len(vehicles)]["capacity"])
        cur, load, seq = 0, 0.0, [0]
        while True:
            cand = [j for j in remaining if load + float(customers[j - 1]["demand"]) <= cap]
            if not cand:
                break
            nxt = min(cand, key=lambda j: haversine_km(pts[cur], pts[j]))
            seq.append(nxt)
            load += float(customers[nxt - 1]["demand"])
            remaining.discard(nxt)
            cur = nxt
        seq.append(0)
        if len(seq) == 2:
            break
        total += _route_km(seq, pts)
        trips += 1
        vi += 1
    return {"total_km": round(total, 1), "trips": trips, "unserved": len(remaining)}


def solve(depot, customers, vehicles, speed_kmh=40, time_limit=10, use_time_windows=True, shift_start_min=420):
    if not customers:
        raise ValueError("لا يوجد عملاء")
    if not vehicles:
        raise ValueError("لا توجد مركبات")
    pts = [(float(depot["lat"]), float(depot["lon"]))] + [(float(c["lat"]), float(c["lon"])) for c in customers]
    n = len(pts)
    dist = [[int(round(haversine_km(pts[i], pts[j]) * 1000)) for j in range(n)] for i in range(n)]  # متر
    speed_m_per_min = float(speed_kmh) * 1000 / 60
    service = [0] + [int(float(c.get("service_min", 10) or 10)) for c in customers]
    demand = [0] + [int(round(float(c.get("demand", 0) or 0))) for c in customers]

    mgr = pywrapcp.RoutingIndexManager(n, len(vehicles), 0)
    routing = pywrapcp.RoutingModel(mgr)

    for v, veh in enumerate(vehicles):
        cpk = float(veh.get("cost_per_km", 1) or 1)

        def cost_cb(i, j, cpk=cpk):
            return int(dist[mgr.IndexToNode(i)][mgr.IndexToNode(j)] * cpk)

        routing.SetArcCostEvaluatorOfVehicle(routing.RegisterTransitCallback(cost_cb), v)
        routing.SetFixedCostOfVehicle(int(float(veh.get("fixed_cost", 0) or 0) * 1000), v)

    def demand_cb(i):
        return demand[mgr.IndexToNode(i)]

    dcb = routing.RegisterUnaryTransitCallback(demand_cb)
    routing.AddDimensionWithVehicleCapacity(dcb, 0, [int(float(v["capacity"])) for v in vehicles], True, "Load")

    def time_cb(i, j):
        a, b = mgr.IndexToNode(i), mgr.IndexToNode(j)
        return int(dist[a][b] / speed_m_per_min) + service[a]

    tcb = routing.RegisterTransitCallback(time_cb)
    day_end = 24 * 60
    routing.AddDimension(tcb, 24 * 60, day_end, False, "Time")
    tdim = routing.GetDimensionOrDie("Time")
    has_tw = False
    if use_time_windows:
        for k, c in enumerate(customers, start=1):
            s, e = c.get("tw_start"), c.get("tw_end")
            if s not in (None, "") and e not in (None, "") and not (isinstance(s, float) and math.isnan(s)):
                tdim.CumulVar(mgr.NodeToIndex(k)).SetRange(int(float(s)), int(float(e)))
                has_tw = True
    for v in range(len(vehicles)):
        tdim.CumulVar(routing.Start(v)).SetRange(int(shift_start_min), day_end)
        routing.AddVariableMinimizedByFinalizer(tdim.CumulVar(routing.End(v)))

    # السماح بإسقاط عميل بعقوبة كبيرة حتى لا يفشل الحل كله إذا كانت القيود مستحيلة
    penalty = 10_000_000
    for k in range(1, n):
        routing.AddDisjunction([mgr.NodeToIndex(k)], penalty)

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.FromSeconds(int(max(1, time_limit)))
    sol = routing.SolveWithParameters(params)
    if sol is None:
        raise ValueError("تعذر إيجاد مسارات ممكنة")

    routes = []
    served = set()
    for v, veh in enumerate(vehicles):
        idx = routing.Start(v)
        stops = []
        load = 0
        seq_nodes = []
        while not routing.IsEnd(idx):
            node = mgr.IndexToNode(idx)
            seq_nodes.append(node)
            if node != 0:
                load += demand[node]
                served.add(node)
                c = customers[node - 1]
                stops.append({"id": str(c.get("id")), "name": str(c.get("name", "")), "demand": demand[node],
                              "arrival_min": sol.Value(tdim.CumulVar(idx)), "lat": pts[node][0], "lon": pts[node][1]})
            idx = sol.Value(routing.NextVar(idx))
        seq_nodes.append(0)
        if not stops:
            continue
        km = _route_km(seq_nodes, pts)
        routes.append({
            "vehicle": str(veh.get("id")), "capacity": float(veh["capacity"]), "load": load,
            "load_pct": round(100 * load / float(veh["capacity"]), 1), "distance_km": round(km, 1),
            "cost": round(km * float(veh.get("cost_per_km", 1) or 1), 1),
            "return_min": sol.Value(tdim.CumulVar(idx)), "stops": stops,
        })
    unserved = [customers[k - 1] for k in range(1, n) if k not in served]
    total_km = round(sum(r["distance_km"] for r in routes), 1)
    base = baseline(customers, vehicles, pts)
    kpis = {
        "vehicles_used": len(routes), "vehicles_available": len(vehicles),
        "total_km": total_km, "total_cost": round(sum(r["cost"] for r in routes), 1),
        "customers_served": len(served), "customers_unserved": len(unserved),
        "avg_load_pct": round(sum(r["load_pct"] for r in routes) / len(routes), 1) if routes else 0,
        "time_windows": has_tw,
    }
    return {
        "depot": {"name": depot.get("name", "المستودع"), "lat": pts[0][0], "lon": pts[0][1]},
        "routes": routes, "unserved": [{"id": str(c.get("id")), "name": str(c.get("name", ""))} for c in unserved],
        "kpis": kpis, "baseline_kpis": base, "explanation": explain(kpis, base, routes, unserved),
    }


def _hhmm(m):
    return f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def explain(k, b, routes, unserved):
    lines = [f"تم توزيع {k['customers_served']} عميلاً على {k['vehicles_used']} مركبة من أصل {k['vehicles_available']}، "
             f"بإجمالي {k['total_km']} كم ومتوسط امتلاء {k['avg_load_pct']}%."]
    if b["total_km"] > 0:
        saving = round(100 * (b["total_km"] - k["total_km"]) / b["total_km"], 1)
        if saving > 0:
            lines.append(f"المسافة أقل بنسبة {saving}% من طريقة الإرسال اليدوية (أقرب عميل ثم الذي يليه) "
                         f"التي تحتاج {b['total_km']} كم في {b['trips']} رحلة.")
        elif k["time_windows"]:
            lines.append(f"الطريقة اليدوية تقطع {b['total_km']} كم لكنها لا تلتزم بمواعيد استلام العملاء؛ "
                         f"المسارات هنا تحترم كل النوافذ الزمنية.")
    if routes:
        longest = max(routes, key=lambda r: r["return_min"])
        lines.append(f"آخر مركبة تعود ({longest['vehicle']}) الساعة {_hhmm(longest['return_min'])}.")
        low = [r["vehicle"] for r in routes if r["load_pct"] < 50]
        if low:
            lines.append(f"مركبات ممتلئة بأقل من 50%: {'، '.join(low)} — يمكن دمج حمولتها أو استخدام مركبة أصغر.")
    if unserved:
        lines.append(f"⚠️ {len(unserved)} عميل لم يمكن خدمتهم بسبب السعة أو المواعيد: "
                     + "، ".join(str(c.get('name') or c.get('id')) for c in unserved[:5]))
    return lines
