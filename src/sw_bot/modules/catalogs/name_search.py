"""Rank visible catalog names without treating fuzzy suggestions as identities."""

import re
from difflib import SequenceMatcher
from functools import lru_cache

from sw_bot.modules.catalogs.import_contract import name_key

_WORDS = re.compile(r"[^\W_]+")
_RANK = re.compile(r"\s*\[([edcbasевса])\]\s*$", re.I)
_RANK_LETTERS = str.maketrans("ЕВСА", "EBCA")
_LATIN_KEYS = "qwertyuiop[]asdfghjkl;'zxcvbnm,."
_RUSSIAN_KEYS = "йцукенгшщзхъфывапролджэячсмитьбю"
_KEYBOARD = str.maketrans(_LATIN_KEYS + _RUSSIAN_KEYS, _RUSSIAN_KEYS + _LATIN_KEYS)
_QUALIFIER_ENDINGS = ("ыми", "ими", "ого", "ему", "ому", "ами", "ями", "ым", "им", "ом", "ой")


@lru_cache(maxsize=16384)
def _words(name):
    return tuple(_WORDS.findall(name_key(name)))


def _stem(token):
    return next(
        (
            token[: -len(ending)]
            for ending in _QUALIFIER_ENDINGS
            if len(token) - len(ending) >= 2 and token.endswith(ending)
        ),
        token,
    )


@lru_cache(maxsize=32768)
def _word_score(query, token):
    if query == token:
        return 100
    if query.isdecimal() or token.isdecimal():
        return 86 if len(query) >= 2 and query.isdecimal() and token.isdecimal() and token.startswith(query) else 0
    if len(query) >= 3 and token.startswith(query):
        return 86
    if _stem(query) == _stem(token):
        return 84
    if min(len(query), len(token)) < 4 or abs(len(query) - len(token)) > 2:
        return 0
    if len(query) == len(token):
        different = [index for index, pair in enumerate(zip(query, token)) if pair[0] != pair[1]]
        if len(different) == 2:
            left, right = different
            if right == left + 1 and query[left : right + 1] == token[left : right + 1][::-1]:
                return 80
    ratio = SequenceMatcher(None, query, token, autojunk=False).ratio()
    return int(ratio * 90) if ratio >= (0.75 if max(len(query), len(token)) <= 5 else 0.8) else 0


def _name_score(query, wanted, name):
    tokens = _words(name)
    if wanted == tokens:
        return 300 if query == name_key(name) else 290
    if sorted(wanted) == sorted(tokens):
        return 280
    if len(wanted) == 1 and len(wanted[0]) >= 2 and wanted[0] == "".join(word[0] for word in tokens):
        return 140
    if len(wanted) > len(tokens):
        return 0
    # Match each query word to at most one candidate word, keeping modifiers meaningful.
    remaining = list(tokens)
    scores = []
    for word in sorted(wanted, key=len, reverse=True):
        index, score = max(enumerate(_word_score(word, token) for token in remaining), key=lambda pair: pair[1])
        if not score:
            return 50 if len(wanted) == 1 and len(word) >= 2 and word in name_key(name) else 0
        scores.append(score)
        remaining.pop(index)
    return 80 + sum(scores) / len(scores) - min(len(remaining), 20)


def rank_names(rows, query):
    """Rank already authorized candidates, preserving input order for equal scores."""
    query = name_key(query)
    qualifier = _RANK.search(query)
    rank = qualifier[1].upper().translate(_RANK_LETTERS) if qualifier else None
    if qualifier:
        query = query[: qualifier.start()].rstrip()
    variants = [(query, _words(query), 0)]
    switched = query.translate(_KEYBOARD)
    if switched != query:
        variants.append((switched, _words(switched), 24))
    matches = []
    for row in rows:
        if rank and "rank" in row and row["rank"] != rank:
            continue
        score = max(
            (_name_score(value, words, row["name"]) - penalty for value, words, penalty in variants if words),
            default=0,
        )
        if score > 0:
            matches.append((score, row))
    return [row for _, row in sorted(matches, key=lambda match: -match[0])]
