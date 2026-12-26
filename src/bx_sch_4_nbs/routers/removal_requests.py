from fastapi import APIRouter, BackgroundTasks, status

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.helpers import DatabaseSession
from bx_sch_4_nbs.database.queries import removal_requests
from bx_sch_4_nbs.helpers.authentication import CurrentUser
from bx_sch_4_nbs.helpers.common import utc_now
from bx_sch_4_nbs.helpers.email import send_removal_request_notification
from bx_sch_4_nbs.routers.schemas.removal_requests import NewRemovalRequest, RemovalRequestResult
from bx_sch_4_nbs.routers.schemas.responses import PendingRemovalRequestResponse, RemovalRequestResponse

router = APIRouter(prefix="/removal-requests", tags=["Removal requests"])


@router.post(
    "",
    description=(
        "Ask for a removal, without a day or time: they are agreed with @nailsbyscooby on Instagram, "
        "and the studio books it"
    ),
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_409_CONFLICT: {"description": "You already have a pending request"}},
)
def request_removal(
    session: DatabaseSession, user: CurrentUser, data: NewRemovalRequest, background_tasks: BackgroundTasks
) -> RemovalRequestResponse:
    if user.id is None:
        raise RuntimeError("Authenticated user without id.")

    request = removal_requests.create_request(session, user.id, data.notes, utc_now())
    background_tasks.add_task(
        send_removal_request_notification,
        settings.studio_notification_email,
        user.instagram,
        f"{user.name} {user.last_name}",
        request.notes,
    )
    return RemovalRequestResponse(status="OK", detail=RemovalRequestResult.model_validate(request))


@router.get("/pending", description="Your removal request still without a day and time, or null")
def get_my_pending_request(session: DatabaseSession, user: CurrentUser) -> PendingRemovalRequestResponse:
    if user.id is None:
        raise RuntimeError("Authenticated user without id.")

    request = removal_requests.get_pending_request(session, user.id)
    return PendingRemovalRequestResponse(
        status="OK", detail=RemovalRequestResult.model_validate(request) if request is not None else None
    )
