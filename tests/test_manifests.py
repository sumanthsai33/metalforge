"""Things in the manifests that must stay true together."""

import re
from pathlib import Path

K8S = Path(__file__).parent.parent / "k8s"


def image_pin(bundle: str) -> tuple[str, str]:
    text = (K8S / bundle / "kustomization.yaml").read_text()
    tag = re.search(r"newTag: (\S+)", text)
    digest = re.search(r"digest: (sha256:\w+)", text)
    assert tag and digest
    return tag.group(1), digest.group(1)


def test_the_operator_and_the_api_run_the_same_image() -> None:
    assert image_pin("operator") == image_pin("inventory-api")
