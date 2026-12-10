"""The operator's EC2 and API calls. botocore's Stubber checks requests against the real model."""

import urllib.error
from datetime import UTC, datetime
from typing import Any

import boto3
import node_agent
import pytest
from botocore.exceptions import ClientError
from botocore.stub import ANY, Stubber

from app.controller.cloud import Cloud
from app.controller.inventory import Inventory, InventoryUnavailable, record_name

ID = "i-0a1b2c3d4e5f60001"
LAUNCHED = datetime(2026, 12, 10, tzinfo=UTC)


@pytest.fixture
def ec2() -> Any:
    client = boto3.client(
        "ec2", region_name="ap-south-1", aws_access_key_id="x", aws_secret_access_key="x"
    )
    with Stubber(client) as stub:
        yield client, stub
        stub.assert_no_pending_responses()


def instances(state: str) -> dict[str, Any]:
    raw = {"InstanceId": ID, "State": {"Name": state}, "LaunchTime": LAUNCHED}
    return {"Reservations": [{"Instances": [raw]}]}


def test_launch_uses_the_template_a_token_and_the_tags(ec2: Any) -> None:
    client, stub = ec2
    stub.add_response(
        "run_instances",
        {"Instances": [{"InstanceId": ID}]},
        {
            "LaunchTemplate": {"LaunchTemplateName": "lt", "Version": "$Latest"},
            "SubnetId": ANY,
            "ClientToken": "uid-0",
            "MinCount": 1,
            "MaxCount": 1,
            "TagSpecifications": ANY,
        },
    )

    assert Cloud(client, "lt", ["subnet-a", "subnet-b"]).launch("uid", "web-1", "uid-0", None) == ID


def test_find_by_id_reports_the_state(ec2: Any) -> None:
    client, stub = ec2
    stub.add_response("describe_instances", instances("terminated"), {"InstanceIds": [ID]})

    found = Cloud(client, "lt", ["s"]).find("uid", ID)

    assert found is not None
    assert found.instance.state == "terminated"


def test_failing_status_checks_are_dated(ec2: Any) -> None:
    client, stub = ec2
    stub.add_response("describe_instances", instances("running"), {"InstanceIds": [ID]})
    failing = {
        "Status": "impaired",
        "Details": [{"Name": "reachability", "Status": "failed", "ImpairedSince": LAUNCHED}],
    }
    stub.add_response(
        "describe_instance_status",
        {"InstanceStatuses": [{"InstanceStatus": failing, "SystemStatus": {"Status": "ok"}}]},
        {"InstanceIds": [ID]},
    )

    found = Cloud(client, "lt", ["s"]).find("uid", ID)

    assert found is not None
    assert found.instance.impaired_since == LAUNCHED


def test_an_unknown_id_means_gone(ec2: Any) -> None:
    client, stub = ec2
    stub.add_client_error("describe_instances", "InvalidInstanceID.NotFound")

    assert Cloud(client, "lt", ["s"]).find("uid", ID) is None


def test_any_other_ec2_error_is_not_mistaken_for_gone(ec2: Any) -> None:
    client, stub = ec2
    stub.add_client_error("describe_instances", "RequestLimitExceeded")

    with pytest.raises(ClientError):
        Cloud(client, "lt", ["s"]).find("uid", ID)


class Response:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def api(answer: int | Exception) -> Inventory:
    def open_url(request: Any, timeout: float) -> Response:
        assert request.full_url == f"http://api/servers/node-{ID[2:]}"
        if isinstance(answer, Exception):
            raise answer
        return Response(answer)

    return Inventory("http://api", "ap-south-1", "aud", sign=lambda *_: "sig", open_url=open_url)


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", code, "m", {}, None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "answer, expected",
    [
        (200, True),
        (http_error(404), False),
        (http_error(503), None),
        (http_error(403), None),
        (urllib.error.URLError("refused"), None),
    ],
)
def test_only_a_clear_404_means_there_is_no_record(
    answer: int | Exception, expected: bool | None
) -> None:
    assert api(answer).recorded(ID) is expected


def test_a_delete_that_did_not_happen_raises() -> None:
    api(204).delete(ID)
    api(http_error(404)).delete(ID)
    with pytest.raises(InventoryUnavailable):
        api(http_error(503)).delete(ID)


def test_the_operator_and_the_server_agree_on_the_record_name() -> None:
    assert record_name(ID) == node_agent.record_name(ID)
