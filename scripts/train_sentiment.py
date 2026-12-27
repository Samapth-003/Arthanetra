"""Train the sentiment model and measure it.

    python -m pip install -r requirements-ml.txt
    python scripts/train_sentiment.py            # measure the stored model
    python scripts/train_sentiment.py --train    # train again, store, then measure

Training text:
- 11,412 headlines from Indian business news (SEntFiN, MIT licence, downloaded
  from Hugging Face). Each headline is labelled for one company or market in it.
- eval/report_sentences_train.csv, sentences from Indian annual reports. Claude
  labelled them, not a finance expert.

The test headlines and eval/report_sentences.csv are never used for training.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from arthanetra.sentiment import LABELS, MODEL_FILE, TrainedModel, WordList, features  # noqa: E402

SOURCE = ("https://huggingface.co/datasets/tasksource/sentfin/resolve/"
          "d6294b768091ae7198051294c7fdeee2fbfbd224/data/{}-00000-of-00001.parquet")
REPORT_WEIGHT = 8  # there are 25 times fewer report sentences than headlines
SMALLEST_WEIGHT = 0.05  # smaller weights change almost nothing and make the file large

Example = tuple[str, str, str]  # text, company, label


def headlines(part: str) -> list[Example]:
    table = pd.read_parquet(SOURCE.format(part))
    return list(zip(table.sentence1, table.sentence2, table.labels, strict=True))


def report_sentences(name: str) -> list[Example]:
    with open(ROOT / "eval" / name, encoding="utf-8", newline="") as file:
        return [(row["sentence"], "", row["label"]) for row in csv.DictReader(file)]


def train() -> None:
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression

    news, reports = headlines("train"), report_sentences("report_sentences_train.csv")
    found = [features(text, company) for text, company, _ in news + reports]
    seen = Counter(f for row in found for f in row)
    table = DictVectorizer()
    x = table.fit_transform([{f: 1 for f in row if seen[f] > 1} for row in found])
    model = LogisticRegression(alpha=5, max_iter=200, tol=1e-3).fit(
        x, [label for *_, label in news + reports], sample_weight=[1] * len(news) + [REPORT_WEIGHT] * len(reports))
    weights = {name: [round(float(v), 2) for v in column]
               for name, column in zip(table.get_feature_names_out(), model.coef_.T, strict=True)
               if abs(column).max() >= SMALLEST_WEIGHT}
    MODEL_FILE.write_text(json.dumps({
        "labels": [str(c) for c in model.classes_], "bias": [round(float(b), 3) for b in model.intercept_],
        "weights": weights}, separators=(",", ":")) + "\n", "utf-8")
    print(f"Stored {len(weights):,} weights in {MODEL_FILE.name}")


def score(truth: list[str], answers: list[str]) -> str:
    right = sum(a == b for a, b in zip(truth, answers, strict=True))
    f1 = [2 * sum(a == b == k for a, b in zip(truth, answers, strict=True))
          / max(1, truth.count(k) + answers.count(k)) for k in LABELS]
    detail = ", ".join(f"{k} {v:.2f}" for k, v in zip(LABELS, f1, strict=True))
    return f"{right}/{len(truth)} = {right / len(truth):.1%}, macro F1 {sum(f1) / 3:.2f} ({detail})"


def measure(name: str, examples: list[Example]) -> None:
    truth = [label for *_, label in examples]
    print(f"\n{name}")
    print("  always neutral:", score(truth, ["neutral"] * len(truth)))
    for model in (WordList(), TrainedModel()):
        print(f"  {model.name}:", score(truth, [model.classify([t], c)[0][0] for t, c, _ in examples]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--train", action="store_true")
    if parser.parse_args().train:
        train()
    measure("Unseen headlines (SEntFiN test part)", headlines("test"))
    measure("Unseen annual report sentences", report_sentences("report_sentences.csv"))
