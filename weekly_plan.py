"""Teacher-controlled cumulative new/review sets for each lesson in a pilot."""
from datetime import date, timedelta

from core import validate_and_build

DAYS = ("週一", "週二", "週三", "週四", "週五")
SLOTS = tuple(range(10)) + ("delayed",)


def monday(value):
    value = date.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(value, date) or value.weekday() != 0:
        raise ValueError("進課週起始日期必須是週一")
    return value


def word_day(row, key, default):
    value = row.get(key, default)
    if type(value) is not int or not 0 <= value <= 4:
        raise ValueError("生詞進課日及複習保留日須為週一至週五")
    return value


def pending_rows(rows):
    """Included but not yet taught/assigned; do not invent an introduction day."""
    return [r for r in rows if r.get("included", True) and r.get("intro_day") is None]


def selected_rows(rows, slot):
    if slot not in SLOTS:
        raise ValueError("無效的研究排程")
    included = [r for r in rows if r.get("included", True) and r.get("intro_day") is not None]
    if slot == "delayed":
        return included
    if slot < 5:
        return [r for r in included if word_day(r, "intro_day", None) <= slot]
    return [r for r in included if word_day(r, "review_until", 0) >= slot - 5]


def slot_date(start, slot):
    start = monday(start)
    if slot == "delayed":
        return None
    return start + timedelta(days=slot if slot < 5 else slot+2)


def schedule_summary(rows, start):
    start = monday(start)
    return [{"階段": "進課週" if i < 5 else "複習週", "日期": slot_date(start, i).isoformat(),
             "星期": DAYS[i % 5],
             "當日新增": sum(r.get("intro_day") == i for r in rows if r.get("included", True)) if i < 5 else None,
             "生詞數": len(selected_rows(rows, i))}
            for i in range(10)]


def build_scheduled(lesson, rows, meta, start, slot, preview=False):
    start = monday(start)
    selected = selected_rows(rows, slot)
    if (slot == "delayed" or slot >= 5 or slot == 4) and pending_rows(rows):
        pending = "、".join(str(row.get("word") or "未命名") for row in pending_rows(rows))
        return [f"尚有未指定授課日的納入詞：{pending}。請確認實際授課日；未教的詞取消納入。"], None, None
    if not selected:
        return ["此日沒有排定生詞，不必發布"], None, None
    day = slot_date(start, slot)
    suffix = "w4" if day is None else f"w{1 if slot < 5 else 2}d{slot % 5 + 1}"
    label = "第四週延宕測驗（全課）" if day is None else f"{day.isoformat()} {'進課' if slot < 5 else '複習'}"
    version = str(meta.get("version", "")) + "-" + suffix
    errors, public, private = validate_and_build(lesson["冊"], lesson, selected,
        meta | {"version": version, "title": str(meta.get("title", "")) + "｜" + label}, preview=preview)
    if public is None:
        return errors, public, private
    # Preserve course/word IDs across versions; scheduled date is authoritative in the backend.
    fields = {"studyWeekStart": start.isoformat(), "scheduleRole": "delayed" if day is None else
              "intro" if slot < 5 else "review", "practiceDate": day.isoformat() if day else None}
    public.update(fields)
    private.update(fields)
    return errors, public, private


def week4_range(start):
    start = monday(start)
    return start + timedelta(days=21), start + timedelta(days=25)


def delayed_packet(students, course, version, start, test):
    start = monday(start)
    first, last = week4_range(start)
    if not first <= test <= last:
        raise ValueError("請選擇進課後第四週（週一至週五）的日期")
    if not students or not course or not version:
        raise ValueError("請選擇學生並指定全課延宕版本")
    return {"operation":"assign_week4", "students":list(dict.fromkeys(students)),
            "course":course.strip(), "version":version.strip(),
            "end_date":(start+timedelta(days=4)).isoformat(), "regular_test_date":test.isoformat()}
