import pytest

from lingomux.errors import InvalidInputError
from lingomux.studio import build_mobile_studio_plan


def test_mobile_studio_plan_uses_desktop_port_by_default() -> None:
    plan = build_mobile_studio_plan(
        desktop_port=8090,
        launch_token="secret/value",
        ssh_destination="iman@desktop.local",
    )

    assert plan.phone_port == 8090
    assert plan.phone_url == "http://127.0.0.1:8090/?token=secret%2Fvalue"
    assert plan.tunnel_command == "ssh -N -L 8090:127.0.0.1:8090 iman@desktop.local"
    assert "secret/value" not in repr(plan)
    assert "secret/value" not in str(plan.model_dump())


def test_mobile_studio_plan_accepts_custom_phone_port() -> None:
    plan = build_mobile_studio_plan(
        desktop_port=8090,
        phone_port=9080,
        ssh_destination="desktop",
        launch_token="token",
    )

    assert plan.phone_url.startswith("http://127.0.0.1:9080/")
    assert "9080:127.0.0.1:8090" in plan.tunnel_command


@pytest.mark.parametrize(
    "destination",
    ["", "user name@desktop", "user@desktop;command", "user@desktop/path"],
)
def test_mobile_studio_plan_rejects_unsafe_ssh_destination(destination: str) -> None:
    with pytest.raises(InvalidInputError, match="SSH destination"):
        build_mobile_studio_plan(
            desktop_port=8090,
            launch_token="token",
            ssh_destination=destination,
        )
