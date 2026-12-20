"""Private, course-aware vocabulary lookup and exercise draft generation. No external AI."""
import re
from collections import defaultdict
from core import TEXT_PARTS, normalize_blank, sentence_candidates, unique_words, valid_blank

LANGS = ("en", "vi", "id")
CATALOG_KEY = "teacher_vocabulary"


def clean(value):
    return value.strip() if isinstance(value, str) else ""


def parse_words(text):
    """Each supplemental item may be a line or a comma-separated word."""
    return list(dict.fromkeys(w.strip() for w in re.split(r"[\r\n、,，;；]+", text or "") if w.strip()))


def good_sentence(sentence, word):
    s = normalize_blank(sentence)
    return s if word and valid_blank(s) and word not in s else ""


def source_index(lesson):
    rows = lesson.get(CATALOG_KEY, [])
    return {clean(row.get("word")): row for row in rows
            if isinstance(row, dict) and clean(row.get("word"))} if isinstance(rows, list) else {}


def catalog_words(lesson, parts=TEXT_PARTS):
    return [row["word"] for row in unique_words(lesson, parts)]


def make_lookup(lessons):
    """Only use consistent cross-lesson meanings. Never pick an ambiguous meaning silently."""
    found = defaultdict(list)
    for lesson in lessons:
        for word, row in source_index(lesson).items():
            found[word].append(row)
    return found


def enrich_row(row, lesson, parts=TEXT_PARTS, lookup=None):
    result = {**row, "meanings": dict(row.get("meanings") or {})}
    word = clean(row.get("word"))
    source = source_index(lesson).get(word)
    notes = []
    if source:
        candidates = [source]
        notes.append("本課詞庫")
    else:
        candidates = (lookup or {}).get(word, [])
        if candidates:
            notes.append("其他課次同詞候選，須核對語境")
    for key in ("pinyin", "part_of_speech"):
        if not clean(result.get(key)):
            values = {clean(c.get(key)) for c in candidates if clean(c.get(key))}
            if len(values) == 1:
                result[key] = values.pop()
            elif len(values) > 1:
                notes.append(f"{key} 有多個候選")
    if not clean(result.get("pinyin")):
        # Offline dictionary only; missing library/codepoints stay blank.
        try:
            from pypinyin import Style, lazy_pinyin
            guess = " ".join(lazy_pinyin(word, style=Style.TONE, errors=lambda x: [""] * len(x)))
            if guess.strip() and not any(not x for x in guess.split(" ")):
                result["pinyin"] = guess
                notes.append("離線拼音候選（請核對多音字）")
        except ImportError:
            pass
    for lang in LANGS:
        if clean(result["meanings"].get(lang)):
            continue
        values = {clean((c.get("meanings") or {}).get(lang)) for c in candidates
                  if isinstance(c.get("meanings"), dict) and clean(c["meanings"].get(lang))}
        if len(values) == 1:
            result["meanings"][lang] = values.pop()
        elif len(values) > 1:
            notes.append(f"{lang} 詞義有歧義，待教師指定")
    if not clean(result.get("sentence")):
        # A stored same-course draft is preferable; never borrow a future lesson sentence.
        stored = good_sentence(source.get("sentence"), word) if source else ""
        options = [s for s in sentence_candidates(lesson, word, parts) if good_sentence(s, word)]
        result["sentence"] = stored or (options[0] if options else "")
        if result["sentence"]:
            notes.append("本課例句候選")
    result["catalog_source"] = "；".join(dict.fromkeys(notes)) or "待教師補充"
    return result


def build_rows(lesson, parts, selected, supplementary, lessons):
    parts = tuple(parts)
    original = unique_words(lesson, TEXT_PARTS)
    ordered = {row["word"]: row for row in original}
    selected_set = set(selected)
    selected_order = [word for word in catalog_words(lesson, parts) if word in selected_set]
    words = list(dict.fromkeys(selected_order + list(supplementary)))
    lookup = make_lookup(lessons)
    rows = []
    for word in words:
        if word in ordered:
            row = ordered[word]
        else:
            row = {"word":word,"pinyin":"","meaning":"","meanings":{},"sentence":"",
                   "accepted":"","category":"supplement","sources":"教師補充"}
        rows.append(enrich_row(row, lesson, parts, lookup))
    return rows


def missing_fields(row, vietnamese_only=False):
    fields = []
    if not clean(row.get("pinyin")):
        fields.append("拼音")
    for lang, label in ([("vi","越南語")] if vietnamese_only else zip(LANGS, ("英語", "越南語", "印尼語"))):
        if not clean((row.get("meanings") or {}).get(lang)):
            fields.append(label)
    if not good_sentence(row.get("sentence"), clean(row.get("word"))):
        fields.append("填空句")
    return fields
