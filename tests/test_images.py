"""A registry's brief failure is retried; a lasting one fails with one clear line."""

import subprocess

import pytest

from tests.images import RegistryUnavailable, pull


class FakeDocker:
    def __init__(self, present: bool, pulls: list[int]) -> None:
        self.present, self.pulls, self.ran = present, pulls, []

    def __call__(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        self.ran.append(command[1])
        if command[1] == "image":
            code = 0 if self.present else 1
        else:
            code = self.pulls.pop(0)
        return subprocess.CompletedProcess(command, code, "", "500 Internal Server Error\n")


def test_an_image_already_here_is_not_pulled() -> None:
    docker = FakeDocker(present=True, pulls=[])
    pull("img", runner=docker, sleep=lambda _: None)
    assert docker.ran == ["image"]


def test_two_failed_pulls_then_one_that_works_is_fine() -> None:
    docker, waited = FakeDocker(present=False, pulls=[1, 1, 0]), []
    pull("img", runner=docker, sleep=waited.append)
    assert docker.ran == ["image", "pull", "pull", "pull"]
    assert waited == [5.0, 15.0]


def test_three_failed_pulls_fail_with_one_clear_line() -> None:
    docker, waited = FakeDocker(present=False, pulls=[1, 1, 1]), []
    with pytest.raises(RegistryUnavailable, match=r"could not pull img in 3 tries: 500 Internal"):
        pull("img", runner=docker, sleep=waited.append)
    assert waited == [5.0, 15.0]  # no wait after the last try
