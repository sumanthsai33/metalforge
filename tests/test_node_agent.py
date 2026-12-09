"""The agent that runs on each server (cloud-init/node_agent.py). The API and AWS are faked."""

import urllib.error
from typing import Any

import node_agent
import pytest

INSTANCE = "i-0a1b2c3d4e5f60001"
FACTS = {"cores": 2, "memory_gib": 1, "storage_gb": 8}


class FakeApi:
    """Answers with the next status code in the list, and remembers every call."""

    def __init__(self, *codes: int | Exception) -> None:
        self.codes = list(codes)
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(self, method: str, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        self.calls.append((method, path, body))
        code = self.codes.pop(0)
        if isinstance(code, Exception):
            raise code
        return code, None


def no_sleep(_: float) -> None:
    return None


def test_the_record_name_is_derived_from_the_instance_id() -> None:
    assert node_agent.record_name(INSTANCE) == "node-0a1b2c3d4e5f60001"


def test_registration_sends_what_the_machine_has() -> None:
    api = FakeApi(201)

    node_agent.register(api, INSTANCE, FACTS, sleep=no_sleep)

    method, path, body = api.calls[0]
    assert (method, path) == ("POST", "/servers")
    assert body == {
        "name": "node-0a1b2c3d4e5f60001",
        "role": "worker",
        "power": "on",
        "status": "deployed",
        **FACTS,
    }


def test_a_restart_refreshes_the_existing_record() -> None:
    api = FakeApi(409, 200)

    node_agent.register(api, INSTANCE, FACTS, sleep=no_sleep)

    method, path, body = api.calls[1]
    assert (method, path) == ("PATCH", "/servers/node-0a1b2c3d4e5f60001")
    assert body is not None
    assert "name" not in body  # the API refuses a name in a PATCH


def test_registration_retries_while_the_api_is_unavailable() -> None:
    api = FakeApi(503, urllib.error.URLError("connection refused"), 201)

    node_agent.register(api, INSTANCE, FACTS, sleep=no_sleep)

    assert [c[0] for c in api.calls] == ["POST", "POST", "POST"]


@pytest.mark.parametrize("code", [401, 403, 422])
def test_registration_does_not_retry_a_refusal(code: int) -> None:
    api = FakeApi(code)

    with pytest.raises(SystemExit, match=str(code)):
        node_agent.register(api, INSTANCE, FACTS, sleep=no_sleep)

    assert len(api.calls) == 1


def test_registration_gives_up_when_the_api_never_comes_back() -> None:
    api = FakeApi(*[503] * 3)

    with pytest.raises(SystemExit, match="unavailable"):
        node_agent.register(api, INSTANCE, FACTS, attempts=3, sleep=no_sleep)


@pytest.mark.parametrize("code", [204, 404])
def test_deregistration_deletes_its_own_record(code: int, caplog: pytest.LogCaptureFixture) -> None:
    api = FakeApi(code)

    node_agent.deregister(api, INSTANCE)

    assert api.calls == [("DELETE", "/servers/node-0a1b2c3d4e5f60001", None)]
    assert "could not" not in caplog.text


def test_a_failed_delete_is_logged_and_does_not_raise(caplog: pytest.LogCaptureFixture) -> None:
    node_agent.deregister(FakeApi(403), INSTANCE)

    assert "could not remove the record" in caplog.text


def test_waiting_ends_only_when_the_group_terminates_the_instance() -> None:
    states = iter(["InService", "InService", "Terminated"])
    sleeps: list[float] = []

    node_agent.wait_for_termination(lambda: next(states), sleep=sleeps.append)

    assert len(sleeps) == 2


def test_waiting_survives_a_metadata_hiccup() -> None:
    answers: list[str | Exception] = [OSError("timeout"), "Terminated"]

    def read() -> str:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    node_agent.wait_for_termination(read, sleep=no_sleep)


def test_machine_facts_reads_cores_memory_and_disk(tmp_path: Any) -> None:
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:         949000 kB\nMemFree: 1 kB\n")

    facts = node_agent.machine_facts(str(meminfo), "/")

    assert facts["memory_gib"] == 1  # 949000 kB is 0.9 GiB, rounded
    assert facts["cores"] >= 1
    assert facts["storage_gb"] >= 1
