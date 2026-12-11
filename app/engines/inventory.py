"""محرك إعادة طلب المخزون: تنبؤ بالطلب + مخزون أمان + كميات طلب مُحسَّنة تحت قيد الميزانية (CP-SAT).

المدخلات لكل صنف:
  sku, name, on_hand, on_order, lead_time_days, unit_cost, moq, demand_history (أرقام يومية مفصولة بـ ;)
الإعدادات: service_level (مثلاً 0.95)، review_days (فترة المراجعة)، budget (اختياري)
"""
from __future__ import annotations

import math
from statistics import NormalDist

from ortools.sat.python import cp_model


def _history(v):
    if isinstance(v, (list, tuple)):
        return [float(x) for x in v]
    return [float(x) for x in str(v).replace(",", ";").split(";") if str(x).strip() != ""]


def forecast(history, alpha=0.3):
    """تسوية أُسّية بسيطة: متوسط الطلب اليومي المتوقع + الانحراف المعياري للأخطاء."""
    if not history:
        return 0.0, 0.0
    level = history[0]
    errors = []
    for x in history[1:]:
        errors.append(x - level)
        level = alpha * x + (1 - alpha) * level
    if len(errors) >= 2:
        mean_e = sum(errors) / len(errors)
        std = math.sqrt(sum((e - mean_e) ** 2 for e in errors) / (len(errors) - 1))
    else:
        std = 0.0
    return max(level, 0.0), std


def solve(items, service_level=0.95, review_days=7, budget=None, time_limit=10):
    if not items:
        raise ValueError("لا توجد أصناف")
    z = NormalDist().inv_cdf(min(max(float(service_level), 0.5), 0.999))
    rows = []
    for it in items:
        hist = _history(it.get("demand_history", ""))
        mu, sigma = forecast(hist)
        lt = max(float(it.get("lead_time_days", 0) or 0), 0)
        on_hand = float(it.get("on_hand", 0) or 0)
        on_order = float(it.get("on_order", 0) or 0)
        moq = max(int(float(it.get("moq", 1) or 1)), 1)
        cost = float(it.get("unit_cost", 0) or 0)
        ss = z * sigma * math.sqrt(lt + review_days)
        rop = mu * lt + ss
        target = mu * (lt + review_days) + ss
        position = on_hand + on_order
        need = max(0.0, target - position)
        # سياسة (s, S): اطلب فقط عندما يصل الرصيد (المتاح + تحت التوريد) إلى نقطة إعادة الطلب
        qty = int(math.ceil(need / moq) * moq) if position <= rop and need > 0 else 0
        cover = position / mu if mu > 0 else float("inf")
        rows.append({
            "sku": str(it.get("sku")), "name": str(it.get("name", "")),
            "on_hand": on_hand, "on_order": on_order, "lead_time_days": lt, "unit_cost": cost, "moq": moq,
            "forecast_daily": round(mu, 2), "demand_std": round(sigma, 2),
            "safety_stock": round(ss, 1), "reorder_point": round(rop, 1), "target_level": round(target, 1),
            "days_of_cover": round(cover, 1) if cover != float("inf") else None,
            "stockout_risk": position < mu * lt,
            "suggested_qty": qty,
        })

    total_cost = sum(r["suggested_qty"] * r["unit_cost"] for r in rows)
    budget_applied = False
    if budget is not None and float(budget) > 0 and total_cost > float(budget):
        budget_applied = True
        _optimize_budget(rows, float(budget), time_limit)
    else:
        for r in rows:
            r["order_qty"] = r["suggested_qty"]

    for r in rows:
        r["order_cost"] = round(r["order_qty"] * r["unit_cost"], 2)
        r["action"] = "اطلب الآن" if r["order_qty"] > 0 else ("مؤجل (الميزانية)" if r["suggested_qty"] > 0 else "لا حاجة")

    kpis = {
        "items": len(rows),
        "items_to_order": sum(r["order_qty"] > 0 for r in rows),
        "stockout_risk_items": sum(r["stockout_risk"] for r in rows),
        "total_order_cost": round(sum(r["order_cost"] for r in rows), 2),
        "unconstrained_cost": round(total_cost, 2),
        "budget": float(budget) if budget else None,
        "service_level": float(service_level),
    }
    return {"items": rows, "kpis": kpis, "budget_applied": budget_applied, "explanation": explain(rows, kpis, budget_applied)}


def _optimize_budget(rows, budget, time_limit):
    """اختيار عدد دفعات MOQ لكل صنف لتعظيم تغطية الأصناف الأكثر خطراً ضمن الميزانية."""
    m = cp_model.CpModel()
    xs = []
    obj = []
    scale = 100
    for r in rows:
        packs_max = r["suggested_qty"] // r["moq"]
        x = m.NewIntVar(0, packs_max, f"x_{r['sku']}")
        xs.append(x)
        mu = max(r["forecast_daily"], 0.01)
        cover = (r["on_hand"] + r["on_order"]) / mu
        urgency = 1.0 / (1.0 + max(cover - r["lead_time_days"], 0))  # الأصناف التي ستنفد قبل وصول الطلب أولاً
        # قيمة كل دفعة = أيام التغطية التي تضيفها × الإلحاح
        days_per_pack = r["moq"] / mu
        obj.append(int(round(1000 * urgency * min(days_per_pack, 60))) * x)
    m.Add(sum(int(round(r["unit_cost"] * r["moq"] * scale)) * x for r, x in zip(rows, xs)) <= int(budget * scale))
    m.Maximize(sum(obj))
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = float(time_limit)
    s.Solve(m)
    for r, x in zip(rows, xs):
        r["order_qty"] = int(s.Value(x)) * r["moq"]


def explain(rows, k, budget_applied):
    lines = [
        f"تم تحليل {k['items']} صنفاً بمستوى خدمة مستهدف {int(k['service_level'] * 100)}%. "
        f"يوصى بطلب {k['items_to_order']} صنفاً بتكلفة إجمالية {k['total_order_cost']:,.0f}.",
    ]
    if k["stockout_risk_items"]:
        risky = [r["sku"] for r in rows if r["stockout_risk"]][:5]
        lines.append(f"⚠️ {k['stockout_risk_items']} أصناف مخزونها الحالي لا يغطي فترة التوريد وستنفد قبل وصول أي طلب جديد: "
                     + "، ".join(risky))
    if budget_applied:
        lines.append(f"الاحتياج الكامل يكلف {k['unconstrained_cost']:,.0f} ويتجاوز الميزانية {k['budget']:,.0f}، "
                     f"فتم توزيع الميزانية بالأولوية على الأصناف الأقرب للنفاد مع احترام الحد الأدنى للطلب (MOQ).")
    over = [r for r in rows if r["days_of_cover"] and r["days_of_cover"] > 90]
    if over:
        lines.append(f"{len(over)} أصناف مخزونها يكفي أكثر من 90 يوماً (رأس مال مُجمَّد): "
                     + "، ".join(r["sku"] for r in over[:5]))
    lines.append("مخزون الأمان = معامل مستوى الخدمة × تذبذب الطلب × √(مدة التوريد + فترة المراجعة).")
    return lines
