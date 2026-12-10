"""The operator's side of EC2: find, launch and terminate the instance behind a `Server`."""

import zlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from botocore.exceptions import ClientError

from app.controller.reconcile import Instance

UID_TAG = "metalforge-server-uid"  # how an instance is found again if its ID was never saved
_LIVE = ["pending", "running", "stopping", "stopped"]
# Set on every instance by the operator itself. Its IAM role may launch only with these, and may
# terminate only an instance carrying UID_TAG, so it can never touch an EKS node.
_TAGS = {"Project": "metalforge", "Env": "dev", "ManagedBy": "metalforge-operator"}


@dataclass(frozen=True)
class Found:
    instance: Instance
    launched_at: datetime


class Cloud:
    def __init__(self, ec2: Any, launch_template: str, subnets: list[str]) -> None:
        self._ec2 = ec2
        self._template = launch_template
        self._subnets = subnets

    def find(self, uid: str, instance_id: str | None) -> Found | None:
        """By ID when we have one, otherwise by the Server's tag."""
        if instance_id:
            query: dict[str, Any] = {"InstanceIds": [instance_id]}
        else:
            query = {
                "Filters": [
                    {"Name": f"tag:{UID_TAG}", "Values": [uid]},
                    {"Name": "instance-state-name", "Values": _LIVE},
                ]
            }
        try:
            reservations = self._ec2.describe_instances(**query)["Reservations"]
        except ClientError as error:
            if error.response["Error"]["Code"] == "InvalidInstanceID.NotFound":
                return None
            raise  # anything else is "we do not know", never "it is gone"
        found = [i for r in reservations for i in r["Instances"]]
        if not found:
            return None
        raw = found[0]
        state = raw["State"]["Name"]
        impaired = self._impaired_since(raw["InstanceId"]) if state == "running" else None
        return Found(Instance(raw["InstanceId"], state, impaired), raw["LaunchTime"])

    def launch(self, uid: str, name: str, token: str, instance_type: str | None) -> str:
        """Start one instance from the launch template. The same token never starts a second one."""
        request: dict[str, Any] = {
            "LaunchTemplate": {"LaunchTemplateName": self._template, "Version": "$Latest"},
            # Spread servers over the AZs, the same Server always to the same one.
            "SubnetId": self._subnets[zlib.crc32(name.encode()) % len(self._subnets)],
            "ClientToken": token,
            "MinCount": 1,
            "MaxCount": 1,
            "TagSpecifications": [
                {
                    "ResourceType": "instance",
                    "Tags": [
                        {"Key": key, "Value": value}
                        for key, value in {
                            **_TAGS,
                            "Name": f"metalforge-ec2-{name}",
                            "metalforge-server": name,
                            UID_TAG: uid,
                        }.items()
                    ],
                }
            ],
        }
        if instance_type:
            request["InstanceType"] = instance_type
        return self._ec2.run_instances(**request)["Instances"][0]["InstanceId"]

    def terminate(self, instance_id: str) -> None:
        try:
            self._ec2.terminate_instances(InstanceIds=[instance_id])
        except ClientError as error:
            if error.response["Error"]["Code"] != "InvalidInstanceID.NotFound":
                raise

    def _impaired_since(self, instance_id: str) -> datetime | None:
        """The earliest moment a status check started failing, or None while they pass."""
        statuses = self._ec2.describe_instance_status(InstanceIds=[instance_id])
        since = [
            detail["ImpairedSince"]
            for status in statuses["InstanceStatuses"]
            for check in (status["InstanceStatus"], status["SystemStatus"])
            if check["Status"] == "impaired"
            for detail in check.get("Details", [])
            if "ImpairedSince" in detail
        ]
        return min(since, default=None)
