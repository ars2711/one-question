"""Simple keyword clustering + aggregation.

Goal: group similar responses into a small set of "themes" without using heavy ML.
This is intentionally simple, deterministic, and explainable.

We avoid returning any raw responses. We only output:
- theme labels (derived from frequent keywords)
- counts/percentages
- word frequencies

Privacy guardrails:
- We suppress themes with very small counts by folding them into "Other".
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass


_STOPWORDS = {
    "a","an","and","are","as","at","be","but","by","for","from","has","have","had",
    "he","her","hers","him","his","i","if","in","into","is","it","its","just","me",
    "my","no","not","of","on","or","our","ours","she","so","that","the","their","them",
    "then","there","these","they","this","to","up","us","was","we","were","what","with",
    "you","your","yours","would","could","should","really","very","more","less","than",
}


def normalize_text(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s'_-]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text


def tokenize(text: str) -> list[str]:
    text = normalize_text(text)
    tokens: list[str] = []
    for raw in text.split(" "):
        t = raw.strip("'_- ")
        if not t or len(t) < 2:
            continue
        if t in _STOPWORDS:
            continue
        tokens.append(t)
    return tokens


def jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass
class Cluster:
    id: int
    token_set: set[str]
    count: int


def assign_cluster(tokens: list[str], clusters: list[Cluster], *, similarity_threshold: float = 0.34) -> int:
    """Assign to best matching cluster, or create a new one.

    Returns the cluster id.
    """
    token_set = set(tokens)
    best_id: int | None = None
    best_sim = 0.0

    for c in clusters:
        sim = jaccard(token_set, c.token_set)
        if sim > best_sim:
            best_sim = sim
            best_id = c.id

    if best_id is not None and best_sim >= similarity_threshold:
        # update representative set (union keeps it broad but stable)
        for c in clusters:
            if c.id == best_id:
                c.token_set |= token_set
                c.count += 1
                return best_id

    # new cluster
    new_id = (max([c.id for c in clusters]) + 1) if clusters else 1
    clusters.append(Cluster(id=new_id, token_set=set(token_set), count=1))
    return new_id


def build_theme_label(token_counter: Counter[str], *, max_words: int = 3) -> str:
    # Pick the top tokens as a short label.
    tokens = [t for t, _ in token_counter.most_common(max_words)]
    if not tokens:
        return "Other"
    return " ".join(tokens)


def aggregate_responses(
    response_texts: list[str],
    *,
    min_cluster_size: int = 2,
    max_themes: int = 5,
) -> dict:
    """Return aggregate stats for a list of response texts.

    Output contains only aggregated information.
    """
    total = len(response_texts)
    if total == 0:
        return {
            "total": 0,
            "themes": [],
            "top_insights": [],
            "word_frequencies": [],
        }

    # First pass: assign clusters
    clusters: list[Cluster] = []
    cluster_to_tokens: dict[int, list[list[str]]] = {}

    for text in response_texts:
        tokens = tokenize(text)
        if not tokens:
            tokens = ["other"]
        cid = assign_cluster(tokens, clusters)
        cluster_to_tokens.setdefault(cid, []).append(tokens)

    # Build per-cluster keyword counts
    cluster_counts: dict[int, int] = {cid: len(rows) for cid, rows in cluster_to_tokens.items()}
    cluster_keyword_counts: dict[int, Counter[str]] = {}

    for cid, rows in cluster_to_tokens.items():
        c = Counter()
        for tok_list in rows:
            c.update(tok_list)
        cluster_keyword_counts[cid] = c

    # Global word frequencies (for optional future word cloud)
    global_words = Counter()
    for c in cluster_keyword_counts.values():
        global_words.update(c)

    # Create theme rows
    theme_rows = []
    for cid, count in cluster_counts.items():
        label = build_theme_label(cluster_keyword_counts[cid])
        theme_rows.append({
            "cluster_id": cid,
            "label": label,
            "count": count,
            "percent": (count / total) * 100.0,
        })

    # Suppress tiny clusters by folding into "Other".
    kept = [t for t in theme_rows if t["count"] >= min_cluster_size]
    suppressed_count = sum(t["count"] for t in theme_rows if t["count"] < min_cluster_size)

    kept.sort(key=lambda x: x["count"], reverse=True)
    kept = kept[:max_themes]

    if suppressed_count > 0:
        kept.append({
            "cluster_id": 0,
            "label": "Other",
            "count": suppressed_count,
            "percent": (suppressed_count / total) * 100.0,
        })

    # Insights: convert top clusters to short, non-identifying summaries.
    top_insights = []
    for t in kept:
        if t["cluster_id"] == 0:
            continue
        label = t["label"]
        pct = round(t["percent"])
        top_insights.append(f"{pct}% mentioned themes around “{label}”.")
        if len(top_insights) == 3:
            break

    # Word frequencies (top 20)
    word_frequencies = [
        {"word": w, "count": c}
        for w, c in global_words.most_common(20)
        if w not in _STOPWORDS
    ]

    return {
        "total": total,
        "themes": kept,
        "top_insights": top_insights,
        "word_frequencies": word_frequencies,
    }


def where_you_stand(user_text: str, theme_rows: list[dict]) -> dict:
    """Return a lightweight feedback object based on current theme distribution."""
    if not theme_rows:
        return {"match_percent": None, "most_users_label": None, "matched_label": None}

    user_tokens = set(tokenize(user_text))
    if not user_tokens:
        user_tokens = {"other"}

    # Approximate match: choose a theme label token overlap.
    best = None
    best_sim = 0.0
    for t in theme_rows:
        label_tokens = set(tokenize(t["label"]))
        sim = jaccard(user_tokens, label_tokens)
        if sim > best_sim:
            best_sim = sim
            best = t

    most = max(theme_rows, key=lambda x: x["count"]) if theme_rows else None
    return {
        "match_percent": (best["percent"] if best else None),
        "most_users_label": (most["label"] if most else None),
        "matched_label": (best["label"] if best else None),
    }
