"""The shape of request bodies."""

import json
import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, ValidationError, model_serializer

from .errors import Refused


# JSON has no NaN or infinity, but Python reads and writes them.
FiniteNumber = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class GraphNode(BaseModel):
    model_config = ConfigDict(extra="allow")

    class_type: str
    inputs: dict


class ToInteger(BaseModel):
    to: Literal["integer"]


class ToFrames(BaseModel):
    to: Literal["frames"]
    fps: StrictInt | FiniteNumber
    step: StrictInt
    offset: StrictInt


class Target(BaseModel):
    node: str
    input: str
    convert: Annotated[ToInteger | ToFrames, Field(discriminator="to")] | None = None


class Parameter(BaseModel):
    name: str
    kind: str | None = None
    default: StrictBool | StrictInt | FiniteNumber | StrictStr | None = None  # files have none
    minimum: StrictInt | FiniteNumber | None = None
    maximum: StrictInt | FiniteNumber | None = None
    step: StrictInt | None = None
    hidden: bool = False
    targets: list[Target]

    @model_serializer(mode="wrap")
    def _keep_step_only_if_given(self, dump):
        """No step at all means that nobody chose one, so an update may add it. None means that the user removed it."""
        found = dump(self)
        if "step" not in self.model_fields_set:
            del found["step"]
        return found


class Mapping(BaseModel):
    task: str
    parameters: list[Parameter]
    outputs: list[str]


class LoginRequest(BaseModel):
    key: str


class KeyRequest(BaseModel):
    key: str | None


class TokenRequest(BaseModel):
    token: StrictStr | None


class DownloadRequest(BaseModel):
    template: str


class OverrideRequest(BaseModel):
    allowed: StrictBool


class DefaultRequest(BaseModel):
    endpoint: str | None


class ModelRequest(BaseModel):
    directory: str
    name: str


class MappingRequest(BaseModel):
    mapping: Mapping


class GraphRequest(BaseModel):
    graph: dict[str, GraphNode] | None = None  # only for templates that the page converts


class SuggestionRequest(GraphRequest):
    template: str


class UpdateRequest(GraphRequest, MappingRequest):
    pass


class EndpointRequest(SuggestionRequest, MappingRequest):
    pass


async def read_object(request):
    """The request's JSON body as a dict. No body counts as an empty one."""
    body = await request.read()
    try:
        value = json.loads(body, parse_float=_finite, parse_constant=_finite) if body.strip() else {}
    except (ValueError, RecursionError):
        value = None
    if not isinstance(value, dict):
        raise Refused(400, "invalid_request", "The body must be a JSON object.")
    return value


def _finite(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("JSON numbers must be finite")
    return number


async def read(request, model):
    """The request's JSON body as a dict in the shape of the model."""
    try:
        return model.model_validate_json(await request.read()).model_dump()
    except ValidationError as error:
        first = error.errors()[0]
        param = ".".join(str(part) for part in first["loc"])
        raise Refused(400, "invalid_request", f"{param or 'body'}: {first['msg']}.", param) from None
