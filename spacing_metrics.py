"""Descriptive spacing/exposure summaries; never infer unrecorded practice time."""
from collections import defaultdict
from datetime import date, timedelta

from research_metrics import grouped, integer


def cross_day_first(events):
    """Latest streak over distinct dates with graded cloze events; unknown breaks it."""
    days = grouped(events, ("practice_date",))
    ordered = sorted(days)
    firsts = []
    for day in ordered:
        marked = [e for e in days[day] if e.get("first_attempt") in (True, "true")]
        # Multiple sessions/first flags on a single date are ambiguous.
        known = len(marked) == 1 and len({e["session_id"] for e in days[day]}) == 1
        firsts.append(marked[0]["correct_server"] if known else None)
    streak = 0
    for value in reversed(firsts):
        if value is not True:
            break
        streak += 1
    gaps = [(date.fromisoformat(b[0])-date.fromisoformat(a[0])).days for a,b in zip(ordered,ordered[1:])]
    return {
        "prior_explicit_first_days": sum(x is not None for x in firsts),
        "prior_latest_first_streak": streak if firsts and firsts[-1] is not None else None,
        "prior_latest_gap_days": gaps[-1] if gaps else None,
    }


def _range_label(value, edges):
    for lo,hi,label in edges:
        if lo <= value < hi:
            return label
    return None


def _hits(rows):
    return {"items":len(rows),
            "target_hits":sum(r["target_hit"] is True for r in rows),
            "target_retention":sum(r["target_hit"] is True for r in rows)/len(rows),
            "acceptable_hits":sum(r["correct_server"] is True for r in rows),
            "acceptable_accuracy":sum(r["correct_server"] is True for r in rows)/len(rows)}


def spacing_bands(links):
    """Item-level descriptive comparisons; no inference or pooling regular/makeup."""
    inf = float("inf")
    specs = {
        "prior_retrievals": [(0,1,"0（未記錄）"),(1,2,"1"),(2,3,"2"),(3,5,"3–4"),(5,8,"5–7"),(8,inf,"8+")],
        "prior_practice_days": [(0,1,"0（未記錄）"),(1,2,"1"),(2,3,"2"),(3,5,"3–4"),(5,inf,"5+")],
        "prior_latest_first_streak": [(0,1,"0"),(1,2,"1"),(2,3,"2"),(3,inf,"3+")],
        "prior_latest_gap_days": [(1,2,"1"),(2,3,"2"),(3,5,"3–4"),(5,inf,"5+")],
        "actual_retention_days": [(0,7,"0–6"),(7,14,"7–13"),(14,21,"14–20"),(21,inf,"21+")],
    }
    output=[]
    for (makeup,protocol), group in grouped(links,("is_makeup","schedule_protocol")).items():
        for measure,edges in specs.items():
            bands=defaultdict(list)
            for row in group:
                value=row.get(measure)
                key="資料不足" if value is None else _range_label(value,edges)
                bands[key or "資料不足"].append(row)
            for label in [x[2] for x in edges]+["資料不足"]:
                if label in bands:
                    output.append({"is_makeup":makeup,"schedule_protocol":protocol or "legacy",
                                   "measure":measure,"band":label,**_hits(bands[label])})
    return output


def course_time_retention(links, tests, history):
    """Each student-course once; observed session elapsed, not time actively spent."""
    lookup={(t["student_code"],t["course_id"]):t for t in tests}
    history_by=grouped(history,("student_code","course_id"))
    out=[]
    for key, rows in grouped(links,("student_code","course_id")).items():
        test=lookup[key]
        if not test.get("test_date"):
            continue
        finish=date.fromisoformat(test["test_date"])
        start=date.fromisoformat(test["end_date"])
        pilot=bool(test.get("regular_test_date"))
        by_session={}
        sessions=set()
        for event in history_by[key]:
            day=date.fromisoformat(event["practice_date"])
            if day>=finish or (pilot and not start-timedelta(days=4)<=day<=start+timedelta(days=7)):
                continue
            sid=event["session_id"]
            sessions.add(sid)
            ms=integer(event.get("elapsed_session_ms"))
            if ms is not None:
                by_session[sid]=max(ms,by_session.get(sid,0))
        # Preserve partial coverage rather than interpreting missing as zero.
        out.append({"student_code":key[0],"course_id":key[1],
                    "schedule_protocol":"week4" if pilot else "legacy","is_makeup":rows[0]["is_makeup"],
                    "observed_sessions":len(sessions),"timed_sessions":len(by_session),
                    "observed_elapsed_minutes":round(sum(by_session.values())/60000,3) if by_session else None,
                    "all_observed_sessions_timed":bool(sessions) and len(sessions)==len(by_session),**_hits(rows)})
    return out


def time_bands(course_rows):
    """Student-course count and mean individual-course retention, not pooled word-time."""
    edges=[(0,20,"0–<20"),(20,40,"20–<40"),(40,60,"40–<60"),(60,float("inf"),"60+")]
    output=[]
    for (makeup,protocol), group in grouped(course_rows,("is_makeup","schedule_protocol")).items():
        bands=defaultdict(list)
        for row in group:
            minutes=row["observed_elapsed_minutes"]
            label=_range_label(minutes,edges) if minutes is not None and row["all_observed_sessions_timed"] else "資料不足／部分缺漏"
            bands[label].append(row)
        for label in [x[2] for x in edges]+["資料不足／部分缺漏"]:
            subset=bands[label]
            if subset:
                output.append({"is_makeup":makeup,"schedule_protocol":protocol,"minutes_band":label,
                    "student_courses":len(subset),"items":sum(r["items"] for r in subset),
                    "mean_student_course_target_retention":sum(r["target_retention"] for r in subset)/len(subset),
                    "mean_student_course_acceptable_accuracy":sum(r["acceptable_accuracy"] for r in subset)/len(subset)})
    return output
