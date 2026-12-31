"""Parameter types the container tools share."""

from typing import Annotated

from pydantic import Field

from mcp_synology.modules.params import NumberIsText

ContainerName = Annotated[
    NumberIsText,
    Field(description="The container's name, as list_containers shows it, or its ID."),
]
