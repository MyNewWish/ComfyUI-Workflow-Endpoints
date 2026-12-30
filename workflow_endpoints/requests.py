"""The shape of request bodies."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, ValidationError

from .errors import Refused


# JSON has no NaN or infinity, but Python reads and writes them.
FiniteNumber = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class GraphNode(BaseModel):
    model_config = ConfigDict(extra="allow")

    class_type: str
    inputs: dict


class Target(BaseModel):
    node: str
    input: str


class Parameter(BaseModel):
    name: str
    default: StrictInt | FiniteNumber | StrictStr
    targets: list[Target]


class Mapping(BaseModel):
    task: str
    parameters: list[Parameter]
    outputs: list[str]


class DownloadRequest(BaseModel):
    template: str


class ModelRequest(BaseModel):
    directory: str
    name: str


class SuggestionRequest(BaseModel):
    template: str
    graph: dict[str, GraphNode]


class EndpointRequest(SuggestionRequest):
    mapping: Mapping


async def read(request, model):
    """The request's JSON body as a dict in the shape of the model."""
    try:
        return model.model_validate_json(await request.read()).model_dump()
    except ValidationError as error:
        first = error.errors()[0]
        param = ".".join(str(part) for part in first["loc"])
        raise Refused(400, "invalid_request", f"{param or 'body'}: {first['msg']}.", param) from None
