import json

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy import select

from .. import gateway_sim
from ..database import SessionLocal, session_scope
from ..models import Booking, SupportRequest, User
from ..ratelimit import rate_limit
from ..schemas import PayIn, ReserveIn, SupportIn
from ..security import current_user, require_roles
from ..services import booking as booking_service
from ..services import payment, tickets
from ..services.errors import AppError

router = APIRouter(prefix="/api", tags=["booking"])


@router.post("/bookings", dependencies=[Depends(rate_limit("reserve", 40, 60))], status_code=201)
def reserve(body: ReserveIn, user: User = Depends(require_roles("customer"))):
    return booking_service.reserve(user, body.show_id, body.seat_ids)


@router.get("/bookings")
def my_bookings(user: User = Depends(require_roles("customer"))):
    return booking_service.list_bookings(user)


@router.get("/bookings/{booking_id}")
def get_booking(booking_id: int, user: User = Depends(current_user)):
    return booking_service.get_booking(user, booking_id)


@router.post("/bookings/{booking_id}/pay", dependencies=[Depends(rate_limit("pay", 30, 60))])
def pay(
    booking_id: int,
    body: PayIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(require_roles("customer")),
):
    return payment.pay(user, booking_id, idempotency_key or "", body.method, body.card_number, body.vpa, body.scenario)


@router.post("/bookings/{booking_id}/cancel")
def cancel(booking_id: int, user: User = Depends(current_user)):
    return booking_service.cancel_booking(user, booking_id)


@router.get("/tickets/qr/{filename}")
def qr(filename: str):
    token = filename[:-4] if filename.endswith(".png") else filename
    return Response(content=tickets.qr_png(token), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/payments/webhook")
async def gateway_webhook(request: Request, x_signature: str = Header(default="", alias="X-Signature")):
    """Where a real gateway would call us. The signature proves the message is genuine."""
    raw = await request.body()
    if not gateway_sim.verify_signature(raw, x_signature):
        raise AppError("BAD_SIGNATURE", "Invalid webhook signature.", 401)
    event = json.loads(raw)
    import asyncio

    return await asyncio.to_thread(payment.handle_event, event)


@router.post("/support", status_code=201)
def create_support(body: SupportIn, user: User = Depends(require_roles("customer"))):
    with session_scope() as s:
        if body.booking_id is not None:
            b = s.get(Booking, body.booking_id)
            if b is None or b.user_id != user.id:
                raise AppError("NOT_FOUND", "Booking not found.", 404)
        req = SupportRequest(user_id=user.id, booking_id=body.booking_id, subject=body.subject.strip(), message=body.message.strip())
        s.add(req)
        s.flush()
        return {"id": req.id, "status": req.status}


@router.get("/support")
def my_support(user: User = Depends(require_roles("customer"))):
    with SessionLocal() as s:
        rows = s.scalars(select(SupportRequest).where(SupportRequest.user_id == user.id).order_by(SupportRequest.id.desc())).all()
        return [
            {"id": r.id, "subject": r.subject, "message": r.message, "status": r.status, "resolution": r.resolution, "at": r.created_at.isoformat()}
            for r in rows
        ]
