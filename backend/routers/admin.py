from fastapi import APIRouter, Depends

from ..models import User
from ..schemas import ResolveIn
from ..security import require_roles
from ..services import admin as admin_service
from ..services import payment

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_roles("admin"))])


@router.get("/stats")
def stats():
    return admin_service.stats()


@router.get("/analytics")
def analytics():
    return admin_service.analytics()


@router.get("/health")
def health():
    return admin_service.health()


@router.get("/discrepancies")
def discrepancies():
    return payment.find_discrepancies()


@router.post("/reconcile")
def reconcile():
    result = payment.reconcile_pending()
    return {**result, "after": payment.find_discrepancies()}


@router.get("/audit")
def audit(limit: int = 100):
    return admin_service.audit_logs(min(limit, 500))


@router.get("/support")
def support(status: str | None = None):
    return admin_service.list_support(status)


@router.post("/support/{request_id}/resolve")
def resolve(request_id: int, body: ResolveIn):
    return admin_service.resolve_support(request_id, body.resolution)
