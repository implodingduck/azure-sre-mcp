import importlib.util
import json
import logging
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

spec = importlib.util.spec_from_file_location(
    "sample_workload", Path(__file__).parents[1] / "examples" / "sample-workload" / "app.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@pytest.fixture
def sample_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()
    server.server_close()


def test_health_endpoint(sample_server):
    with urlopen(f"{sample_server}/health") as response:
        assert response.status == 200
        assert json.load(response) == {"status": "ok"}


def test_failure_endpoint_logs_and_returns_500(sample_server, caplog):
    with caplog.at_level(logging.ERROR), pytest.raises(HTTPError) as error:
        urlopen(f"{sample_server}/fail")
    assert error.value.code == 500
    assert json.load(error.value) == {"error": "simulated upstream dependency failure"}
    assert "simulated upstream dependency failure" in caplog.text


def test_unknown_endpoint_returns_404(sample_server):
    with pytest.raises(HTTPError) as error:
        urlopen(f"{sample_server}/missing")
    assert error.value.code == 404
