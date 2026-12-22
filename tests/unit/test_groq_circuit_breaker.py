from concurrent.futures import ThreadPoolExecutor
import threading
import time

from app.processing.images import GroqVisionController


class ApiError(Exception):
    def __init__(self, status_code=429):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


def make_controller():
    # execute() est testé sans réseau ; le client factice évite toute clé API.
    return GroqVisionController(client=object(), min_interval_seconds=0)


def test_groq_circuit_opens_after_three_consecutive_errors():
    controller = make_controller()
    calls = []

    def fail():
        calls.append("called")
        raise ApiError(429)

    for _ in range(3):
        try:
            controller.execute(fail)
        except ApiError:
            pass

    # Après l'ouverture du circuit, aucun nouvel appel fournisseur n'est effectué.
    assert controller.execute(fail) is None
    state = controller.snapshot()
    assert calls == ["called", "called", "called"]
    assert state["disabled"] is True
    assert state["errors"] == 3
    assert state["consecutive_errors"] == 3


def test_groq_success_resets_consecutive_error_counter():
    controller = make_controller()

    def fail():
        raise ApiError(503)

    for _ in range(2):
        try:
            controller.execute(fail)
        except ApiError:
            pass

    assert controller.execute(lambda: "ok") == "ok"
    try:
        controller.execute(fail)
    except ApiError:
        pass

    state = controller.snapshot()
    assert state["disabled"] is False
    assert state["errors"] == 3
    assert state["consecutive_errors"] == 1


def test_groq_auth_or_billing_error_opens_circuit_immediately():
    controller = make_controller()
    try:
        controller.execute(lambda: (_ for _ in ()).throw(ApiError(401)))
    except ApiError:
        pass

    assert controller.snapshot()["disabled"] is True
    assert controller.execute(lambda: "must not run") is None


def test_groq_calls_are_serialized_across_workers():
    controller = make_controller()
    state_lock = threading.Lock()
    active = 0
    max_active = 0

    def operation():
        nonlocal active, max_active
        with state_lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.02)
        with state_lock:
            active -= 1
        return "ok"

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: controller.execute(operation), range(8)))

    assert results == ["ok"] * 8
    assert max_active == 1
    assert controller.snapshot()["successes"] == 8


def test_analyze_keeps_image_when_groq_circuit_is_already_open(tmp_path):
    from PIL import Image
    from app.processing.images import analyze

    class OpenController:
        def analyze(self, image, ocr_text, occurrences, model):
            return None

    path = tmp_path / "chart.png"
    Image.new("RGB", (320, 180), "white").save(path)
    result = analyze(
        path,
        "chart.png",
        [],
        use_ocr=False,
        model="groq:qwen/qwen3.8-27b",
        vision_mode="all",
        vision_controller=OpenController(),
    )

    assert result["vision_status"] == "skipped_circuit_open"
    assert result["image_type"] == "unknown"
    assert result["relevant"] is True
