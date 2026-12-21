from fastapi import APIRouter, Depends

from ..models import User
from ..schemas import ReviewIn
from ..security import require_roles
from ..services import catalog

router = APIRouter(prefix="/api", tags=["catalog"])


@router.get("/cities")
def cities():
    return catalog.cities()


@router.get("/movies")
def movies(city: str | None = None):
    return catalog.list_movies(city)


@router.get("/movies/{movie_id}")
def movie(movie_id: int, city: str | None = None):
    return catalog.movie_detail(movie_id, city)


@router.post("/movies/{movie_id}/reviews")
def review(movie_id: int, body: ReviewIn, user: User = Depends(require_roles("customer"))):
    return catalog.add_review(user, movie_id, body.rating, body.comment)


@router.get("/shows/{show_id}")
def show(show_id: int):
    return catalog.show_detail(show_id)
