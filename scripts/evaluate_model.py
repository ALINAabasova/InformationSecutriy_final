"""How good is the detector? Checks it on synthetic laptop data.

Every run: train on 1500 normal samples, count false alarms on the next 8 hours,
then add 90 seconds of 100% CPU and look if an incident opens.
"Bad start" is the same check, but the first minute of training data is strange,
as it often is while everything is still starting.
The numbers depend on how the data is simulated, so use them to compare
settings, not as a promise for a real computer.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sysreport.incidents import Event, IncidentTracker  # noqa: E402
from sysreport.model import AnomalyModel  # noqa: E402

TRAIN, EIGHT_HOURS, LOAD = 1500, 5760, 18  # one sample is 5 seconds
RUNS = 20


def laptop(n: int, rng: np.random.Generator) -> np.ndarray:
    """cpu, ram, disk, net_sent, net_recv with short CPU spikes and downloads."""
    cpu, level, spike, height = np.zeros(n), 10.0, 0, 0.0
    for i in range(n):
        if spike == 0 and rng.random() < 0.005:
            spike, height = rng.integers(1, 8), rng.uniform(40, 100)
        level = 0.8 * level + 0.2 * rng.normal(12, 8)
        cpu[i] = np.clip(height + rng.normal(0, 5) if spike else level, 0, 100)
        spike = max(spike - 1, 0)
    ram = np.cumsum(rng.normal(0, 0.05, n))
    ram = 50 + (ram - ram.mean()).clip(-8, 8)
    downloads = np.repeat(rng.random(n // 12 + 1) < 0.05, 12)[:n]
    net = np.exp(rng.normal(7, 1, n)) * np.where(downloads, 1000, 1)
    return np.column_stack([cpu, ram, np.full(n, 60.0), net / 8, net])


def with_average(x: np.ndarray, use_average: bool) -> list:
    cpu = np.concatenate([np.full(6, x[0, 0]), x[:, 0]])
    average = np.convolve(cpu, np.ones(7) / 7, "valid")  # 30 s back plus the current one
    if not use_average:
        average = np.zeros(len(x))  # a constant column gives the forest nothing
    return np.insert(x, 1, average, axis=1).tolist()


def opened(model: AnomalyModel, rows: list) -> list[int]:
    tracker = IncidentTracker(3)
    bad = model.score(rows) < model.threshold
    return [i for i, is_bad in enumerate(bad) if tracker.update(is_bad) is Event.OPEN]


def finds_load(train: np.ndarray, settings: dict, use_average: bool) -> bool:
    model = AnomalyModel(with_average(train, use_average), **settings)
    # A calm minute first, so that the average starts from normal values.
    load = np.repeat(np.median(train, axis=0)[None], 12 + LOAD, axis=0)
    load[12:, 0] = 100
    return any(i >= 12 for i in opened(model, with_average(load, use_average)))


def evaluate(use_average: bool, **settings: float) -> tuple[float, float, float]:
    found = found_bad_start = false_alarms = 0
    for seed in range(RUNS):
        rng = np.random.default_rng(seed)
        data = laptop(TRAIN + EIGHT_HOURS, rng)
        train, later = data[:TRAIN], data[TRAIN:]

        model = AnomalyModel(with_average(train, use_average), **settings)
        false_alarms += len(opened(model, with_average(later, use_average))) / 8
        found += finds_load(train, settings, use_average)

        bad_start = train.copy()
        bad_start[:12, 0] = rng.uniform(50, 100, 12)
        bad_start[:12, 1] += 12
        bad_start[:12, 3:] *= rng.uniform(1e3, 1e5, (12, 2))
        found_bad_start += finds_load(bad_start, settings, use_average)
    return found / RUNS, found_bad_start / RUNS, false_alarms / RUNS


if __name__ == "__main__":
    variants = [
        ("forest only, 1%", False, 0.01, 0),
        ("+ cpu_avg, 1%", True, 0.01, 0),
        ("+ cpu_avg, 0.5%", True, 0.005, 0),
        ("+ cpu_avg + penalty, 0.5%", True, 0.005, 0.05),
        ("+ cpu_avg + penalty, 1%", True, 0.01, 0.05),
    ]
    print(f"{'variant':<28}{'load found':>11}{'bad start':>11}{'false alarms/h':>16}")
    for name, use_average, quantile, penalty in variants:
        found, bad_start, alarms = evaluate(use_average, quantile=quantile, outside_penalty=penalty)
        print(f"{name:<28}{found:>11.0%}{bad_start:>11.0%}{alarms:>16.1f}")
