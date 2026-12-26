"""Isolation Forest around our metrics.

Besides the five raw metrics the model gets cpu_avg, the average CPU for the last
30 seconds. A short 100% spike is normal for a laptop, 30 seconds of 100% is not.
Without this feature the model cannot tell one from the other.

The forest alone has a weak spot: it gives almost the same score to a value just
above the usual maximum and to a value five times higher. So a sample outside
everything seen in training gets a penalty that grows with the distance.
"""
from collections.abc import Sequence

import numpy as np
from sklearn.ensemble import IsolationForest

FEATURES = ("cpu", "cpu_avg", "ram", "disk", "net_sent", "net_recv")
NET_COLUMNS = [4, 5]

# Smallest spread we treat as real. Without it a flat metric (disk is almost
# always flat) would look "very unusual" after a change of 0.1%.
MIN_SPREAD = np.array([5.0, 5.0, 2.0, 1.0, 0.5, 0.5])


def to_features(rows: Sequence[Sequence[float]]) -> np.ndarray:
    x = np.array(rows, dtype=float).reshape(-1, len(FEATURES))
    # Traffic jumps from bytes to megabytes. The logarithm makes the scale even.
    x[:, NET_COLUMNS] = np.log1p(x[:, NET_COLUMNS])
    return x


class AnomalyModel:
    def __init__(
        self,
        rows: Sequence[Sequence[float]],
        quantile: float = 0.005,
        outside_penalty: float = 0.05,
    ) -> None:
        x = to_features(rows)
        self.forest = IsolationForest(n_estimators=200, random_state=42).fit(x)
        # Threshold: only `quantile` of the normal data scores lower than this.
        # Training data has no penalty, because it cannot be outside itself.
        self.threshold = float(np.quantile(self.forest.score_samples(x), quantile))
        self.outside_penalty = outside_penalty
        self.low, self.high = x.min(axis=0), x.max(axis=0)
        self.median = np.median(x, axis=0)
        q25, q75 = np.quantile(x, [0.25, 0.75], axis=0)
        self.spread = np.maximum(q75 - q25, MIN_SPREAD)

    def score(self, rows: Sequence[Sequence[float]]) -> np.ndarray:
        """Lower score means a stranger sample."""
        x = to_features(rows)
        outside = np.maximum(np.maximum(self.low - x, x - self.high), 0) / self.spread
        return self.forest.score_samples(x) - self.outside_penalty * outside.max(axis=1)

    def reason(self, row: Sequence[float]) -> str:
        """Which metrics are the furthest from their usual values.

        This is a hint for a person. The decision itself is made by the forest.
        """
        x = to_features([row])[0]
        distance = (x - self.median) / self.spread
        distance[FEATURES.index("cpu_avg")] = 0  # repeats cpu, not needed in the text
        order = np.argsort(-np.abs(distance))
        parts = [self._describe(i, row, distance[i]) for i in order[:2] if abs(distance[i]) >= 1.5]
        return ", ".join(parts) or "необычное сочетание метрик"

    def _describe(self, i: int, row: Sequence[float], distance: float) -> str:
        direction = "выше" if distance > 0 else "ниже"
        if i in NET_COLUMNS:
            now, usual = format_rate(row[i]), format_rate(float(np.expm1(self.median[i])))
        else:
            now, usual = f"{row[i]:.0f}%", f"{self.median[i]:.0f}%"
        name = {"cpu": "CPU", "ram": "RAM", "disk": "диск",
                "net_sent": "исходящая сеть", "net_recv": "входящая сеть"}[FEATURES[i]]
        return f"{name} {direction} обычного: {now} (обычно {usual})"


def format_rate(value: float) -> str:
    for unit in ("Б/с", "КБ/с", "МБ/с"):
        if value < 1024:
            return f"{value:.0f} {unit}"
        value /= 1024
    return f"{value:.1f} ГБ/с"
