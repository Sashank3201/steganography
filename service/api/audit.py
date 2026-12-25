"""What happened in an account, and whether the service is well."""

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST
from sqlalchemy import select, text

from service.api import metrics
from service.api.common import ERRORS, AccountDep, BackendDep, PagingDep, page
from service.api.schemas import AuditLogAnswer, Json, Page
from service.db.models import AuditLog

router = APIRouter()


@router.get(
    "/v1/audit-logs",
    response_model=Page[AuditLogAnswer],
    tags=["Accounts"],
    responses=ERRORS,
)
def list_audit_logs(account: AccountDep, backend: BackendDep, paging: PagingDep) -> Json:
    """List what was done with your account, when, and from which address."""
    with backend.sessions.begin() as session:
        query = select(AuditLog).where(AuditLog.actor_id == account.id)
        return page(session, query, AuditLog, paging)


@router.get("/healthz", tags=["Service"])
def health(backend: BackendDep, response: Response) -> dict[str, str]:
    """Tell whether everything the API depends on can be reached."""

    def works(name: str) -> bool:
        try:
            if name == "database":
                with backend.engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
            else:
                backend.redis.ping()
        except Exception:  # Whatever is wrong with it, the answer is no.
            return False
        return True

    state = {name: "ok" if works(name) else "unreachable" for name in ("database", "queue")}
    if set(state.values()) != {"ok"}:
        response.status_code = 503
    return state


@router.get("/metrics", include_in_schema=False)
def get_metrics(backend: BackendDep) -> Response:
    """Numbers for Prometheus. The proxy in front of the API must not let anybody else see them."""
    return Response(metrics.export(backend.engine), media_type=CONTENT_TYPE_LATEST)
