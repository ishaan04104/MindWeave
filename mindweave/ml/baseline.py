"""Leakage-checked baseline ML models (linear & logistic regression) using NumPy only."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd


class BaselineMLError(ValueError):
    """Input data is unsuitable for baseline model training."""


@dataclass(frozen=True, slots=True)
class BaselineMLResult:
    task: str
    target: str
    features: list[str]
    train_rows: int
    test_rows: int
    split_mode: str
    metrics: dict[str, float]
    coefficients: dict[str, float]
    intercept: float
    sample_predictions: list[dict[str, Any]]


def _standardise(
    x_train: np.ndarray,
    x_test: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    mean = x_train.mean(axis=0)
    std = x_train.std(axis=0)
    safe_std = np.where(std > 1e-8, std, 1.0)
    return (x_train - mean) / safe_std, (x_test - mean) / safe_std, mean, safe_std


def _fit_ridge(
    x_train: np.ndarray, y_train: np.ndarray, alpha: float = 1e-2
) -> tuple[np.ndarray, float]:
    n_samples, n_features = x_train.shape
    design = np.column_stack([np.ones(n_samples), x_train])
    reg = np.eye(n_features + 1) * alpha
    reg[0, 0] = 0.0
    weights = np.linalg.solve(design.T @ design + reg, design.T @ y_train)
    return weights[1:], float(weights[0])


def _fit_logistic(
    x_train: np.ndarray,
    y_train: np.ndarray,
    *,
    lr: float = 0.2,
    steps: int = 300,
    l2: float = 1e-2,
) -> tuple[np.ndarray, float]:
    w = np.zeros(x_train.shape[1], dtype=np.float64)
    b = 0.0
    n = float(len(y_train))
    for _ in range(steps):
        z = np.clip(x_train @ w + b, -30.0, 30.0)
        p = 1.0 / (1.0 + np.exp(-z))
        err = p - y_train
        grad_w = (x_train.T @ err) / n + l2 * w
        grad_b = float(err.mean())
        w -= lr * grad_w
        b -= lr * grad_b
    return w, b


def train_baseline(
    frame: pd.DataFrame,
    *,
    target: str,
    features: list[str],
    task: str = "auto",
    test_fraction: float = 0.2,
) -> BaselineMLResult:
    """Train a leakage-checked chronological split baseline on numeric columns."""
    if target not in frame.columns:
        raise BaselineMLError(f"Target column '{target}' was not found")
    missing = [col for col in features if col not in frame.columns]
    if missing:
        raise BaselineMLError(f"Feature column(s) not found: {', '.join(missing)}")
    if target in features:
        raise BaselineMLError("Target column cannot also be used as a feature (leakage)")
    if not features:
        raise BaselineMLError("At least one numeric feature column is required")

    subset = frame[[*features, target]].copy()
    for col in features:
        subset[col] = pd.to_numeric(subset[col], errors="coerce")
    subset[target] = pd.to_numeric(subset[target], errors="coerce")
    subset = subset.dropna()
    if len(subset) < 10:
        raise BaselineMLError("Need at least 10 complete numeric rows to train a baseline model")

    y_all = subset[target].to_numpy(dtype=np.float64)
    x_all = subset[features].to_numpy(dtype=np.float64)
    unique_y = np.unique(y_all)
    resolved_task = task
    if resolved_task == "auto":
        resolved_task = (
            "classification"
            if len(unique_y) == 2 and set(unique_y.tolist()).issubset({0.0, 1.0})
            else "regression"
        )
    if resolved_task == "classification" and not set(unique_y.tolist()).issubset({0.0, 1.0}):
        raise BaselineMLError("Binary classification requires target values in {0, 1}")

    split_idx = max(1, min(len(subset) - 1, int(len(subset) * (1.0 - test_fraction))))
    x_tr_raw, x_te_raw = x_all[:split_idx], x_all[split_idx:]
    y_tr, y_te = y_all[:split_idx], y_all[split_idx:]
    x_tr, x_te, _mean, _std = _standardise(x_tr_raw, x_te_raw)

    if resolved_task == "classification":
        w, b = _fit_logistic(x_tr, y_tr)
        probs = 1.0 / (1.0 + np.exp(-np.clip(x_te @ w + b, -30.0, 30.0)))
        preds = (probs >= 0.5).astype(np.float64)
        tp = float(np.sum((preds == 1.0) & (y_te == 1.0)))
        fp = float(np.sum((preds == 1.0) & (y_te == 0.0)))
        fn = float(np.sum((preds == 0.0) & (y_te == 1.0)))
        acc = float(np.mean(preds == y_te))
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
        metrics = {
            "accuracy": round(acc, 6),
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
        }
        samples = [
            {
                "actual": float(y_te[i]),
                "predicted": float(preds[i]),
                "probability": round(float(probs[i]), 4),
            }
            for i in range(min(10, len(y_te)))
        ]
    else:
        w, b = _fit_ridge(x_tr, y_tr)
        preds = x_te @ w + b
        mae = float(np.mean(np.abs(y_te - preds)))
        rmse = float(math.sqrt(np.mean((y_te - preds) ** 2)))
        ss_res = float(np.sum((y_te - preds) ** 2))
        ss_tot = float(np.sum((y_te - np.mean(y_te)) ** 2))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
        metrics = {
            "mae": round(mae, 6),
            "rmse": round(rmse, 6),
            "r2": round(r2, 6),
        }
        samples = [
            {
                "actual": round(float(y_te[i]), 4),
                "predicted": round(float(preds[i]), 4),
            }
            for i in range(min(10, len(y_te)))
        ]

    return BaselineMLResult(
        task=resolved_task,
        target=target,
        features=list(features),
        train_rows=len(y_tr),
        test_rows=len(y_te),
        split_mode="chronological",
        metrics=metrics,
        coefficients={col: round(float(w[i]), 6) for i, col in enumerate(features)},
        intercept=round(b, 6),
        sample_predictions=samples,
    )
