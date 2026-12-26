"""Optional word-only suggestions for the synthetic classroom."""
import requests


def translate(word, language):
    try:
        result = requests.get(
            'https://translate.googleapis.com/translate_a/single',
            params=dict(client='gtx', sl='zh-TW', tl=language, dt='t', q=word),
            timeout=4, allow_redirects=False)
        result.raise_for_status()
        text = ''.join(item[0] for item in result.json()[0]).strip()
        if text and text != word and len(text) <= 100:
            return text
    except (requests.RequestException, ValueError, IndexError, KeyError, TypeError):
        pass
    return ''


def suggestions(state, prefix, word, enabled, retry=False):
    if not enabled or not word:
        return {}
    key = prefix + 'translations'
    if retry or state.get(key, {}).get('word') != word:
        previous = state.get(key, {})
        current = {'word': word}
        for column, lang in ((2, 'en'), (5, 'vi')):
            result = translate(word, lang)
            if not result and previous.get('word') == word:
                result = previous.get(column, '')
            current[column] = result
        state[key] = current
    return state[key]


def fill_translation(state, key, original, candidate):
    previous = state.get(key + '-suggestion')
    if key not in state:
        state[key] = original or candidate
    elif not state[key].strip() or state[key] == previous:
        state[key] = candidate
    state[key + '-suggestion'] = candidate
