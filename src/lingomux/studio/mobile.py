from __future__ import annotations

import re
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from lingomux.errors import InvalidInputError

SSH_DESTINATION = re.compile(
    r"(?=.{1,255}\Z)(?:[A-Za-z0-9._-]+@)?(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.%]+\])"
)


class MobileStudioPlan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    desktop_port: int = Field(ge=1, le=65_535)
    phone_port: int = Field(ge=1, le=65_535)
    ssh_destination: str
    launch_token: SecretStr = Field(repr=False)

    @field_validator("ssh_destination")
    @classmethod
    def validate_ssh_destination(cls, value: str) -> str:
        selected = value.strip()
        if SSH_DESTINATION.fullmatch(selected) is None:
            raise ValueError("SSH destination must look like user@computer or computer")
        return selected

    @property
    def tunnel_command(self) -> str:
        return f"ssh -N -L {self.phone_port}:127.0.0.1:{self.desktop_port} {self.ssh_destination}"

    @property
    def phone_url(self) -> str:
        token = quote(self.launch_token.get_secret_value(), safe="")
        return f"http://127.0.0.1:{self.phone_port}/?token={token}"


def build_mobile_studio_plan(
    *,
    desktop_port: int,
    launch_token: str,
    ssh_destination: str,
    phone_port: int | None = None,
) -> MobileStudioPlan:
    try:
        return MobileStudioPlan(
            desktop_port=desktop_port,
            phone_port=desktop_port if phone_port is None else phone_port,
            ssh_destination=ssh_destination,
            launch_token=SecretStr(launch_token),
        )
    except ValueError as error:
        raise InvalidInputError(f"Cannot build mobile Studio tunnel: {error}") from error
