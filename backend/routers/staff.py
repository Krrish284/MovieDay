"""Theatre staff and ticket-checker endpoints. They use the SAME inventory as customers."""
from fastapi import APIRouter, Depends

from ..models import User
from ..schemas import ReserveIn, ScanIn, ShowIn
from ..security import require_roles
from ..services import booking as booking_service
from ..services import catalog, tickets

router = APIRouter(prefix="/api", tags=["staff"])


@router.get("/theatre/dashboard")
def dashboard(user: User = Depends(require_roles("theatre"))):
    return catalog.theatre_dashboard(user)


@router.post("/theatre/shows", status_code=201)
def create_show(body: ShowIn, user: User = Depends(require_roles("theatre", "admin"))):
    return catalog.create_show(user, body.movie_id, body.screen_id, body.start_time, body.prices)


@router.post("/theatre/counter-booking", status_code=201)
def counter_booking(body: ReserveIn, user: User = Depends(require_roles("theatre"))):
    held = booking_service.reserve(user, body.show_id, body.seat_ids, channel="COUNTER")
    return booking_service.confirm_counter_sale(user, held["id"])


@router.post("/checker/scan")
def scan(body: ScanIn, user: User = Depends(require_roles("checker", "admin"))):
    return tickets.scan(user, body.token)
