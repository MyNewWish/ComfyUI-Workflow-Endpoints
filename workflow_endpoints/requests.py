"""The shape of request bodies."""

from pydantic import BaseModel, ConfigDict, ValidationError

from .errors import Refused


class GraphNode(BaseModel):
    model_config = ConfigDict(extra="allow")

    class_type: str
    inputs: dict


class Target(BaseModel):
    node: str
    input: str


class Parameter(BaseModel):
    name: str
    default: int | float | str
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
