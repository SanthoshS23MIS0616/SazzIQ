"""
Topic matching + importance scoring.

Why TF-IDF and not a transformer embedding model: TF-IDF (scikit-learn)
needs no model download and no GPU, so it runs anywhere with zero setup —
good for getting the feature working end-to-end first. The matching
quality ceiling is lower than a real sentence-embedding model (it won't
catch a question and a topic that are worded completely differently
but mean the same thing). When you're ready to upgrade accuracy, swap
`TopicMatcher` for one built on `sentence-transformers`
(all-MiniLM-L6-v2 is a good free starting model) — the function
signatures below are written so that swap doesn't touch any calling
code.
"""

from typing import List, Dict
from sklearn.feature_extraction.text import TfidfVectorizer, ENGLISH_STOP_WORDS
from sklearn.metrics.pairwise import cosine_similarity
from nltk.stem import PorterStemmer
import re
import numpy as np

_stemmer = PorterStemmer()
# Stop words need to be stemmed too, otherwise e.g. "during" survives
# stemming as "dure" and no longer matches the (unstemmed) stop list —
# sklearn warns about exactly this if you pass stop_words="english"
# alongside a custom preprocessor.
_STEMMED_STOP_WORDS = {_stemmer.stem(w) for w in ENGLISH_STOP_WORDS}


def _stem_text(text: str) -> str:
    """
    Reduce words to their stem before vectorizing, e.g.
    'normalization' / 'normalizing' / 'normal' all become 'normal'.
    Without this, plain TF-IDF treats reworded versions of the same
    question as unrelated — confirmed in testing, where a question
    about 'normalization' and one about 'normalizing a schema' scored
    a 0.0 similarity despite being the same topic.
    """
    words = re.findall(r"[a-zA-Z]+", text.lower())
    return " ".join(_stemmer.stem(w) for w in words)


def _make_vectorizer() -> TfidfVectorizer:
    return TfidfVectorizer(stop_words=list(_STEMMED_STOP_WORDS), preprocessor=_stem_text, token_pattern=r"[a-zA-Z]+")


class TopicMatcher:
    def __init__(self):
        self.vectorizer = _make_vectorizer()

    def match_questions_to_topics(
        self,
        questions: List[Dict],
        topics: List[Dict],
        threshold: float = 0.15,
    ) -> List[Dict]:
        """
        questions: [{"id": int, "text": str}, ...]
        topics:    [{"id": int, "label": str}, ...]   (e.g. one per syllabus module)

        Returns: [{"question_id": int, "topic_id": int, "confidence": float}, ...]
        one entry per question, for its single best-matching topic
        (only if confidence clears `threshold` — otherwise it's left
        unmatched, since a forced low-confidence match is worse than
        an honest "couldn't place this one").
        """
        if not questions or not topics:
            return []

        q_texts = [q["text"] for q in questions]
        t_texts = [t["label"] for t in topics]

        # Fit the vectorizer on topics + questions together so they
        # share the same vocabulary space.
        all_texts = t_texts + q_texts
        tfidf = self.vectorizer.fit_transform(all_texts)

        topic_vecs = tfidf[: len(t_texts)]
        question_vecs = tfidf[len(t_texts):]

        similarity_matrix = cosine_similarity(question_vecs, topic_vecs)

        results = []
        for i, question in enumerate(questions):
            best_topic_idx = int(np.argmax(similarity_matrix[i]))
            best_score = float(similarity_matrix[i][best_topic_idx])
            if best_score >= threshold:
                results.append({
                    "question_id": question["id"],
                    "topic_id": topics[best_topic_idx]["id"],
                    "confidence": round(best_score, 3),
                })
        return results

    def search_by_topic(
        self,
        query: str,
        questions: List[Dict],
        top_k: int = 20,
        threshold: float = 0.1,
    ) -> List[Dict]:
        """
        Free-text topic search: 'Normalization in DBMS' -> ranked list
        of matching past questions. This is what powers the
        'important topic' search box.
        """
        if not questions:
            return []

        q_texts = [q["text"] for q in questions]
        all_texts = [query] + q_texts
        tfidf = self.vectorizer.fit_transform(all_texts)

        query_vec = tfidf[0:1]
        question_vecs = tfidf[1:]

        scores = cosine_similarity(query_vec, question_vecs)[0]

        ranked = sorted(
            zip(questions, scores), key=lambda pair: pair[1], reverse=True
        )
        return [
            {**q, "relevance": round(float(score), 3)}
            for q, score in ranked
            if score >= threshold
        ][:top_k]


def cluster_duplicate_questions(
    questions: List[Dict], similarity_threshold: float = 0.6
) -> List[Dict]:
    """
    Groups near-duplicate questions (same question asked across
    multiple years/papers, possibly reworded) and returns one row per
    group with a count — this count IS the "important question" signal:
    a question that recurs across 4 of the last 6 papers is high-value
    exam prep, a question that appeared once isn't.

    questions: [{"id": int, "text": str, "year": int, "exam_type": str}, ...]
    Returns: [{"representative_text": str, "occurrences": int, "years": [...], "question_ids": [...]}, ...]
    sorted by occurrences, descending.
    """
    if not questions:
        return []

    texts = [q["text"] for q in questions]
    vectorizer = _make_vectorizer()
    tfidf = vectorizer.fit_transform(texts)
    sim_matrix = cosine_similarity(tfidf)

    visited = set()
    groups = []

    for i in range(len(questions)):
        if i in visited:
            continue
        group_indices = [i]
        visited.add(i)
        for j in range(i + 1, len(questions)):
            if j in visited:
                continue
            if sim_matrix[i][j] >= similarity_threshold:
                group_indices.append(j)
                visited.add(j)

        group_questions = [questions[idx] for idx in group_indices]
        groups.append({
            "representative_text": group_questions[0]["text"],
            "occurrences": len(group_questions),
            "years": sorted({q.get("year") for q in group_questions if q.get("year")}),
            "question_ids": [q["id"] for q in group_questions],
        })

    return sorted(groups, key=lambda g: g["occurrences"], reverse=True)
