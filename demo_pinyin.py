"""Teacher-reviewed pinyin suggestions for the isolated classroom."""
import re
from functools import lru_cache
from urllib.parse import quote

import requests
from opencc import OpenCC
from pypinyin import Style, lazy_pinyin

from core import normalize_blank, valid_blank


@lru_cache(maxsize=1)
def converter():
    return OpenCC("t2s")


def lookup(word):
    if not re.fullmatch(r"[一-鿿]{1,24}", word):
        return []
    try:
        response = requests.get("https://www.moedict.tw/uni/" + quote(word) + ".json",
                                timeout=4, allow_redirects=False)
        response.raise_for_status()
        entry = response.json()
        if entry.get("title") == word:
            return list(dict.fromkeys(h["pinyin"].strip() for h in entry["heteronyms"]
                                      if h.get("pinyin")))
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        pass
    return []


def blank(word, sentence):
    prompt = normalize_blank(sentence)
    if word and word in prompt and "＿＿" not in prompt and prompt.count(word) == 1:
        prompt = prompt.replace(word, "＿＿", 1)
    if not word or not valid_blank(prompt) or word in prompt:
        raise ValueError("例句請包含一次目標生詞，或用一處 ＿＿ 標出填空位置。")
    return prompt


def suggest(word, sentence, readings, override=""):
    sentence = normalize_blank(sentence)
    full = sentence.replace("＿＿", word)
    start = full.find(word)
    text = full if start >= 0 else word
    tokens = lazy_pinyin(converter().convert(text), style=Style.TONE, errors=list)
    offset = max(0, start)
    guess = " ".join(tokens[offset:offset+len(word)])
    compact = lambda v: "".join(v.split()).lower()
    match = next((r for r in readings if compact(r) == compact(guess)), None)
    if not readings and word == '垃圾':
        guess = 'lè sè'
    choice = override or match or (readings[0] if len(readings) == 1 else guess)
    if start < 0 or not sentence:
        return choice, ""
    tokens[start:start+len(word)] = [choice]
    return choice, re.sub(r" +([，。！？、；：,.!?])", r"\1", " ".join(tokens))


def alternatives(word, readings):
    """One list per character, without a Cartesian product of pronunciations."""
    from pypinyin import pinyin
    groups = []
    for i, char in enumerate(word):
        parts = [r.split()[i] for r in readings if len(r.split()) == len(word)]
        if char == '和':
            parts.append('hàn')
        for form in dict.fromkeys([char, converter().convert(char)]):
            for syllables in pinyin(form, style=Style.TONE, heteronym=True):
                parts.extend(syllables)
        groups.append(list(dict.fromkeys(parts)))
    return groups


def select_reading(state, prefix, word, sentence, value):
    state[prefix+'1'] = value
    state[prefix+'6'] = suggest(word, sentence, [], value)[1]
    state[prefix+'6-auto'] = state[prefix+'6']
