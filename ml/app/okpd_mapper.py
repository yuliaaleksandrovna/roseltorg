"""OKPD2 code prediction via TF-IDF similarity against the reference catalogue."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Hardcoded Russian stop-words (avoids nltk dependency)
_RU_STOP = frozenset(
    "и в во не что он на я с со как а то все она так его но да ты к у же вы за "
    "бы по только ее мне было вот от меня еще нет о из ему теперь когда даже ну "
    "вдруг ли если уже или ни быть был него до вас нибудь опять уж вам ведь там "
    "потом себя ничего ей может они тут где есть надо ней для мы тебя их чем была "
    "сам чтоб без будто чего раз тоже себе под будет тогда кто этот того потому "
    "этого какой совсем ним здесь этом один почти мой тем чтобы нее сейчас были "
    "куда зачем всех никогда можно при наконец два об другой хоть после над больше "
    "тот через эти нас про всего них какая много разве три эту моя впрочем хорошо "
    "свою этой перед иногда лучше чуть том нельзя такой им более всегда конечно "
    "всю между".split()
)


def _clean_text(text: str) -> str:
    text = str(text).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(w for w in text.split() if w not in _RU_STOP)


class OKPDMapper:
    """Predicts an OKPD2 code for a product using TF-IDF against the reference."""

    def __init__(self, file_path: str | Path) -> None:
        df = pd.read_excel(file_path, header=None, skiprows=6)

        code_col, name_col = 1, 2
        df = df.dropna(subset=[code_col, name_col])
        df[name_col] = df[name_col].astype(str)
        df[code_col] = df[code_col].astype(str).str.strip()
        # Keep only rows where code contains digits (skip section headers)
        df = df[df[code_col].str.contains(r"\d", na=False)]
        df["search_text"] = df[name_col].apply(_clean_text)

        self._df = df.reset_index(drop=True)
        self._code_col = code_col
        self._vectorizer = TfidfVectorizer()
        self._matrix = self._vectorizer.fit_transform(self._df["search_text"])

    def match(self, category: str, name: str) -> dict | None:
        query = _clean_text(f"{category} {name}")
        if not query.strip():
            return None
        qvec = self._vectorizer.transform([query])
        sims = cosine_similarity(qvec, self._matrix).flatten()
        best = int(sims.argmax())
        return {
            "okpd_code": str(self._df.iloc[best][self._code_col]),
            "score": float(sims[best]),
        }

    def match_batch(self, queries: list[str]) -> list[dict]:
        cleaned = [_clean_text(q) for q in queries]
        qvecs = self._vectorizer.transform(cleaned)
        sims = cosine_similarity(qvecs, self._matrix)
        best_indices = sims.argmax(axis=1)
        # sims is a dense ndarray from cosine_similarity
        best_scores = np.asarray(sims.max(axis=1)).flatten()
        return [
            {
                "okpd_code": str(self._df.iloc[int(idx)][self._code_col]),
                "score": float(score),
            }
            for idx, score in zip(best_indices, best_scores)
        ]
