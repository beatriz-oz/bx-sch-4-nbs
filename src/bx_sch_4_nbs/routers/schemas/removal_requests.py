from pydantic import BaseModel, ConfigDict, Field, field_validator

from bx_sch_4_nbs.database.models import RemovalRequest, User
from bx_sch_4_nbs.database.types import RemovalRequestStatus
from bx_sch_4_nbs.helpers.common import blank_to_none
from bx_sch_4_nbs.routers.schemas.admin import ClientResult
from bx_sch_4_nbs.routers.schemas.types import StudioDatetime


class NewRemovalRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, notes: str | None) -> str | None:
        return blank_to_none(notes)


class RemovalRequestResult(BaseModel):
    """What the client sees of her own request."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: RemovalRequestStatus
    notes: str | None
    created_at: StudioDatetime


class AdminRemovalRequestResult(RemovalRequestResult):
    client: ClientResult

    @classmethod
    def from_row(cls, request: RemovalRequest, user: User) -> AdminRemovalRequestResult:
        return cls(
            **RemovalRequestResult.model_validate(request).model_dump(),
            client=ClientResult.from_user(user),
        )
