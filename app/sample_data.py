"""توليد بيانات تجريبية واقعية (مصنع في العاشر من رمضان يوزع في القاهرة الكبرى) وحفظها كملفات CSV."""
from __future__ import annotations

import csv
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "sample_data"


def operations(seed=7):
    rnd = random.Random(seed)
    machines = ["خلط-1", "تعبئة-1", "تعبئة-2", "تغليف-1"]
    products = ["عصير مانجو 1ل", "عصير برتقال 1ل", "عصير جوافة 250مل", "مياه غازية 330مل", "شاي مثلج 500مل"]
    rows = []
    for j in range(1, 13):
        prod = rnd.choice(products)
        due = rnd.randint(15, 55)
        prio = rnd.choice([1, 1, 2, 3, 5])
        fill = rnd.choice(["تعبئة-1", "تعبئة-2"])
        route = [("خلط-1", rnd.randint(2, 5)), (fill, rnd.randint(3, 7)), ("تغليف-1", rnd.randint(1, 4))]
        for seq, (m, d) in enumerate(route, start=1):
            rows.append({"job_id": f"أمر-{j:03d}", "product": prod, "op_seq": seq, "machine": m,
                         "duration": d, "due": due, "priority": prio})
    return rows


def items(seed=11):
    rnd = random.Random(seed)
    names = ["سكر أبيض", "مركز مانجو", "مركز برتقال", "زجاجات PET 1ل", "زجاجات PET 250مل", "أغطية", "ملصقات",
             "كرتون تغليف", "حمض ستريك", "مواد حافظة", "علب ألومنيوم 330مل", "شرنك"]
    rows = []
    for i, n in enumerate(names, start=1):
        base = rnd.uniform(20, 400)
        hist = [max(0, round(rnd.gauss(base, base * rnd.uniform(0.1, 0.4)))) for _ in range(30)]
        lt = rnd.choice([3, 5, 7, 10, 14, 21])
        on_hand = round(base * rnd.uniform(2, 40))
        rows.append({"sku": f"RM-{i:03d}", "name": n, "on_hand": on_hand,
                     "on_order": rnd.choice([0, 0, 0, round(base * 5)]), "lead_time_days": lt,
                     "unit_cost": round(rnd.uniform(0.5, 60), 2), "moq": rnd.choice([50, 100, 200, 500, 1000]),
                     "demand_history": ";".join(map(str, hist))})
    return rows


def customers(seed=3):
    rnd = random.Random(seed)
    areas = [("مدينة نصر", 30.056, 31.330), ("مصر الجديدة", 30.091, 31.322), ("المعادي", 29.960, 31.257),
             ("الدقي", 30.038, 31.212), ("المهندسين", 30.056, 31.200), ("شبرا", 30.108, 31.245),
             ("التجمع الخامس", 30.008, 31.428), ("الشروق", 30.143, 31.626), ("العبور", 30.228, 31.476),
             ("6 أكتوبر", 29.938, 30.914), ("الشيخ زايد", 30.045, 30.976), ("حلوان", 29.850, 31.334),
             ("الزمالك", 30.062, 31.219), ("وسط البلد", 30.044, 31.240), ("عين شمس", 30.131, 31.328),
             ("المقطم", 30.011, 31.301), ("الرحاب", 30.061, 31.494), ("فيصل", 30.012, 31.168)]
    rows = []
    for i, (n, la, lo) in enumerate(areas, start=1):
        tw = rnd.choice([(480, 720), (540, 900), (600, 1020), None, None])
        rows.append({"id": f"C{i:02d}", "name": f"سوبر ماركت {n}", "lat": round(la + rnd.uniform(-.01, .01), 5),
                     "lon": round(lo + rnd.uniform(-.01, .01), 5), "demand": rnd.randint(20, 85),
                     "tw_start": tw[0] if tw else "", "tw_end": tw[1] if tw else "", "service_min": 15})
    return rows


def vehicles():
    return [{"id": "نقل-1", "capacity": 400, "cost_per_km": 6}, {"id": "نقل-2", "capacity": 400, "cost_per_km": 6},
            {"id": "ربع نقل-3", "capacity": 250, "cost_per_km": 4}, {"id": "ربع نقل-4", "capacity": 250, "cost_per_km": 4}]


DEPOT = {"name": "مصنع العاشر من رمضان", "lat": 30.296, "lon": 31.742}


def write_all():
    ROOT.mkdir(exist_ok=True)
    for name, rows in [("operations", operations()), ("inventory", items()),
                       ("customers", customers()), ("vehicles", vehicles())]:
        with open(ROOT / f"{name}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    write_all()
