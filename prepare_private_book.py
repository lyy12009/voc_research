"""Build the course-aware import pack locally. Never publish the whole private book."""
import argparse
import csv
import io
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
from core import TEXT_PARTS, unique_words
from vocab_catalog import CATALOG_KEY, LANGS, clean, enrich_row, good_sentence


def make_book(lessons, records):
    volumes = list(dict.fromkeys(str(lesson["冊"]) for lesson in lessons))
    seq = {}
    indexed = {}
    for row in records:
        key = (clean(row.get("course_id")), clean(row.get("word")))
        if not all(key) or key in indexed:
            raise ValueError("詞庫含空白或重複的課次－生詞鍵")
        indexed[key] = row
    matched = set()
    book = []
    for original in lessons:
        lesson = dict(original)
        volume = str(lesson["冊"])
        seq[volume] = seq.get(volume, 0) + 1
        course = f"B{volumes.index(volume)+1:02d}_L{seq[volume]:02d}"
        lesson["course_id"] = course
        vocabulary = []
        for row in unique_words(lesson, TEXT_PARTS):
            word = row["word"]
            record = indexed.get((course, word), {})
            if record:
                matched.add((course, word))
                # The exact course/word lookup is authoritative; original text stays private.
                row["meanings"] = {lang:clean(record.get("meaning_"+lang)) for lang in LANGS}
                row["pinyin"] = clean(record.get("pinyin"))
                row["sentence"] = good_sentence(record.get("candidate_blank"), word)
            row = enrich_row(row, lesson)
            row["vocabulary_status"] = "詞義初稿，需教師確認"
            vocabulary.append(row)
        lesson[CATALOG_KEY] = vocabulary
        book.append(lesson)
    return book, len(matched), len(indexed)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--book", required=True)
    p.add_argument("--lexicon", required=True, help="三語來源底稿 CSV 或既有 ZIP")
    p.add_argument("--out", required=True)
    cfg=p.parse_args()
    lessons=json.loads(Path(cfg.book).read_text(encoding="utf-8-sig"))
    source=Path(cfg.lexicon)
    if source.suffix.lower()==".zip":
        with ZipFile(source) as z:
            raw=z.read("三語詞義_來源與修訂工作底稿.csv")
    else:
        raw=source.read_bytes()
    rows=list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    book, matched, total=make_book(lessons,rows)
    payload=json.dumps(book, ensure_ascii=False, separators=(",",":")).encode()
    if len(payload)>2_000_000:
        raise ValueError("教材庫超過 2 MB 匯入上限")
    with ZipFile(cfg.out,"w",ZIP_DEFLATED) as z:
        z.writestr("teacher_book.json",payload)
    print(f"教材 {len(book)} 課；生詞 {sum(len(x[CATALOG_KEY]) for x in book)} 筆；精準詞義比對 {matched}/{total}；解壓 {len(payload)} bytes")


if __name__=="__main__":
    main()
