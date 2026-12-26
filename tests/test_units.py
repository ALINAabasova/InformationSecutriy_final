import httpx
import numpy as np
import pytest

from sysreport.collector import NetCounters, net_rate
from sysreport.incidents import Event, IncidentTracker
from sysreport.model import AnomalyModel, format_rate
from sysreport.telegram import Telegram, TelegramError


def normal_rows(n=1500):
    rng = np.random.default_rng(1)
    cpu = rng.normal(12, 4, n).clip(0, 100)
    return np.column_stack([
        cpu, cpu, rng.normal(45, 1, n), np.full(n, 60.0),
        rng.lognormal(7, 1, n), rng.lognormal(8, 1, n),
    ]).tolist()


def test_net_rate_is_bytes_per_second():
    assert net_rate(NetCounters(1000, 2000, 10), NetCounters(2000, 7000, 15)) == (200, 1000)


def test_net_rate_survives_counter_reset():
    assert net_rate(NetCounters(1000, 2000, 10), NetCounters(5, 5, 15)) == (0, 0)


def test_model_separates_load_from_normal():
    model = AnomalyModel(normal_rows())
    ordinary, loaded = model.score([[12, 12, 45, 60, 1100, 3000], [100, 100, 80, 60, 1100, 3000]])
    assert loaded < model.threshold < ordinary


def test_strange_start_does_not_hide_a_real_load():
    """Happened in a real run: odd samples at startup lowered the threshold,
    and the forest alone stayed silent at 100% CPU."""
    rows = normal_rows(300)
    for i in range(6):
        rows[i] = [50 + i, 50 - i, 47 + i, 60, 9e6 * (i + 1), 9e6 / (i + 1)]
    load = [[100, 100, 45, 60, 1100, 3000]]

    forest_only = AnomalyModel(rows, outside_penalty=0)
    assert forest_only.score(load)[0] > forest_only.threshold

    model = AnomalyModel(rows)
    assert model.score(load)[0] < model.threshold


def test_threshold_marks_about_one_percent_of_normal_data():
    rows = normal_rows()
    model = AnomalyModel(rows, quantile=0.01)
    assert 0.005 <= (model.score(rows) < model.threshold).mean() <= 0.015


def test_reason_names_the_metric():
    reason = AnomalyModel(normal_rows()).reason([100, 100, 45, 60, 1100, 3000])
    assert reason.startswith("CPU выше обычного: 100%")


def test_two_bad_samples_are_not_enough():
    tracker = IncidentTracker(3)
    assert [tracker.update(b) for b in (True, True, False, True, True)] == [Event.NONE] * 5


def test_incident_opens_once_and_closes_after_three_good():
    tracker = IncidentTracker(3)
    events = [tracker.update(b) for b in [True] * 6 + [False, True] + [False] * 3]
    assert events.count(Event.OPEN) == 1 and events[2] is Event.OPEN
    assert events.count(Event.CLOSE) == 1 and events[-1] is Event.CLOSE


def test_format_rate():
    assert format_rate(500) == "500 Б/с"
    assert format_rate(5 * 1024 * 1024) == "5 МБ/с"


def fake_bot(handler):
    return Telegram("SECRET", "42", httpx.Client(transport=httpx.MockTransport(handler)))


def test_telegram_sends_text_to_chat():
    seen = []

    def handler(request):
        seen.append((request.url.path, request.read()))
        return httpx.Response(200, json={"ok": True, "result": {}})

    fake_bot(handler).send("hello")
    path, body = seen[0]
    assert path == "/botSECRET/sendMessage" and b'"42"' in body and b"hello" in body


@pytest.mark.parametrize("answer", ["network", "refused"])
def test_telegram_error_never_shows_token(answer):
    def handler(request):
        if answer == "network":
            raise httpx.ConnectError(f"cannot open {request.url}", request=request)
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})

    with pytest.raises(TelegramError) as error:
        fake_bot(handler).send("hello")
    assert "SECRET" not in str(error.value)
