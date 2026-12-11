"""محرك جدولة الإنتاج (Job-Shop) باستخدام OR-Tools CP-SAT.

المدخلات:
  operations: قائمة عمليات، كل عملية: job_id, op_seq, machine, duration (ساعات), due (ساعة التسليم), priority (وزن 1-5)
  downtime:   فترات توقف ماكينات (صيانة/عطل) [{machine, start, end}]
  weights:    {"tardiness": وزن التأخير, "makespan": وزن زمن الإنجاز الكلي}
المخرجات: جدول زمني لكل عملية + مؤشرات أداء + مقارنة بخط أساس (جدولة يدوية حسب موعد التسليم).
"""
from __future__ import annotations

from collections import defaultdict
from ortools.sat.python import cp_model


def _group(operations):
    jobs = defaultdict(list)
    meta = {}
    for op in operations:
        jid = str(op["job_id"])
        jobs[jid].append(
            {"seq": int(op["op_seq"]), "machine": str(op["machine"]), "duration": int(round(float(op["duration"])))}
        )
        meta[jid] = {
            "due": int(round(float(op.get("due", 0) or 0))),
            "priority": max(1, int(float(op.get("priority", 1) or 1))),
            "product": str(op.get("product", "") or ""),
        }
    for jid in jobs:
        jobs[jid].sort(key=lambda o: o["seq"])
    return jobs, meta


def _kpis(tasks, meta, machines, horizon_hint=None):
    job_end = defaultdict(int)
    busy = defaultdict(int)
    for t in tasks:
        job_end[t["job_id"]] = max(job_end[t["job_id"]], t["end"])
        busy[t["machine"]] += t["end"] - t["start"]
    makespan = max(job_end.values()) if job_end else 0
    jobs_out = []
    total_tard = 0
    weighted_tard = 0
    on_time = 0
    for jid, end in job_end.items():
        tard = max(0, end - meta[jid]["due"])
        total_tard += tard
        weighted_tard += tard * meta[jid]["priority"]
        on_time += tard == 0
        jobs_out.append({"job_id": jid, "end": end, "due": meta[jid]["due"], "tardiness": tard,
                         "priority": meta[jid]["priority"], "product": meta[jid]["product"]})
    util = {m: round(100 * busy[m] / makespan, 1) if makespan else 0 for m in machines}
    n = len(job_end) or 1
    return {
        "makespan": makespan,
        "total_tardiness": total_tard,
        "weighted_tardiness": weighted_tard,
        "on_time_pct": round(100 * on_time / n, 1),
        "late_jobs": n - on_time if job_end else 0,
        "utilization": util,
    }, sorted(jobs_out, key=lambda j: j["job_id"])


def baseline_schedule(jobs, meta, downtime):
    """خط الأساس: ترتيب الأوامر حسب أقرب موعد تسليم وتنفيذها بالتتابع (يشبه ما يفعله المخطط يدوياً)."""
    machine_free = defaultdict(int)
    down = defaultdict(list)
    for d in downtime:
        down[str(d["machine"])].append((int(d["start"]), int(d["end"])))
    tasks = []
    for jid in sorted(jobs, key=lambda j: (meta[j]["due"], -meta[j]["priority"])):
        t = 0
        for op in jobs[jid]:
            m = op["machine"]
            start = max(t, machine_free[m])
            moved = True
            while moved:
                moved = False
                for s, e in down[m]:
                    if start < e and start + op["duration"] > s:
                        start = e
                        moved = True
            end = start + op["duration"]
            machine_free[m] = end
            t = end
            tasks.append({"job_id": jid, "op_seq": op["seq"], "machine": m, "start": start, "end": end})
    return tasks


def solve(operations, downtime=None, weights=None, time_limit=10):
    downtime = downtime or []
    weights = {"tardiness": 10, "makespan": 1, **(weights or {})}
    jobs, meta = _group(operations)
    if not jobs:
        raise ValueError("لا توجد عمليات للجدولة")
    machines = sorted({op["machine"] for ops in jobs.values() for op in ops})

    horizon = sum(op["duration"] for ops in jobs.values() for op in ops)
    horizon += max([int(d["end"]) for d in downtime] + [0]) + max(m["due"] for m in meta.values())

    model = cp_model.CpModel()
    intervals_by_machine = defaultdict(list)
    vars_ = {}
    ends = {}
    for jid, ops in jobs.items():
        prev_end = None
        for op in ops:
            s = model.NewIntVar(0, horizon, f"s_{jid}_{op['seq']}")
            e = model.NewIntVar(0, horizon, f"e_{jid}_{op['seq']}")
            iv = model.NewIntervalVar(s, op["duration"], e, f"i_{jid}_{op['seq']}")
            intervals_by_machine[op["machine"]].append(iv)
            vars_[(jid, op["seq"])] = (s, e, op["machine"])
            if prev_end is not None:
                model.Add(s >= prev_end)
            prev_end = e
        ends[jid] = prev_end

    for d in downtime:
        m = str(d["machine"])
        st, en = int(d["start"]), int(d["end"])
        if en > st:
            intervals_by_machine[m].append(model.NewIntervalVar(st, en - st, en, f"down_{m}_{st}"))

    for ivs in intervals_by_machine.values():
        model.AddNoOverlap(ivs)

    makespan = model.NewIntVar(0, horizon, "makespan")
    model.AddMaxEquality(makespan, list(ends.values()))
    tard_terms = []
    for jid, e in ends.items():
        t = model.NewIntVar(0, horizon, f"tard_{jid}")
        model.Add(t >= e - meta[jid]["due"])
        tard_terms.append(t * meta[jid]["priority"])
    model.Minimize(int(weights["tardiness"]) * sum(tard_terms) + int(weights["makespan"]) * makespan)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit)
    solver.parameters.num_workers = 8
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise ValueError("تعذر إيجاد جدول ممكن بالقيود الحالية")

    tasks = [
        {"job_id": jid, "op_seq": seq, "machine": m, "start": solver.Value(s), "end": solver.Value(e)}
        for (jid, seq), (s, e, m) in vars_.items()
    ]
    tasks.sort(key=lambda t: (t["machine"], t["start"]))
    kpis, jobs_out = _kpis(tasks, meta, machines)
    base_tasks = baseline_schedule(jobs, meta, downtime)
    base_kpis, _ = _kpis(base_tasks, meta, machines)

    return {
        "status": "optimal" if status == cp_model.OPTIMAL else "feasible",
        "tasks": tasks,
        "jobs": jobs_out,
        "machines": machines,
        "downtime": downtime,
        "kpis": kpis,
        "baseline_kpis": base_kpis,
        "explanation": explain(kpis, base_kpis, jobs_out, downtime),
    }


def explain(k, b, jobs_out, downtime):
    lines = [
        f"تم توليد جدول لـ {len(jobs_out)} أمر تشغيل. زمن الإنجاز الكلي {k['makespan']} ساعة "
        f"مقابل {b['makespan']} ساعة في الجدولة اليدوية حسب موعد التسليم.",
        f"نسبة الأوامر المسلَّمة في موعدها {k['on_time_pct']}% مقابل {b['on_time_pct']}%، "
        f"وإجمالي ساعات التأخير {k['total_tardiness']} مقابل {b['total_tardiness']}.",
    ]
    if b["weighted_tardiness"] > k["weighted_tardiness"]:
        pct = round(100 * (b["weighted_tardiness"] - k["weighted_tardiness"]) / max(b["weighted_tardiness"], 1))
        lines.append(f"التأخير المرجَّح بالأولوية انخفض بنسبة {pct}%، لأن المحرك يعيد ترتيب الأوامر على كل ماكينة "
                     f"بدلاً من تنفيذها بالتتابع، فيستغل الفراغات بين العمليات.")
    late = [j for j in jobs_out if j["tardiness"] > 0]
    if late:
        worst = max(late, key=lambda j: j["tardiness"])
        lines.append(f"أكثر أمر متأخر: {worst['job_id']} بتأخير {worst['tardiness']} ساعة — "
                     f"راجع طاقة الماكينات أو ورديات إضافية.")
    if k["utilization"]:
        bott = max(k["utilization"], key=k["utilization"].get)
        lines.append(f"عنق الزجاجة: الماكينة {bott} بنسبة استغلال {k['utilization'][bott]}%.")
    if downtime:
        lines.append(f"تم احتساب {len(downtime)} فترة توقف/صيانة وإعادة توزيع الأحمال حولها.")
    return lines
