from sqlalchemy.orm import Session

from ..models import AuditLog


def log(session: Session, actor_user_id: int | None, action: str, entity: str, entity_id, **detail) -> None:
    session.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            entity=entity,
            entity_id=str(entity_id),
            detail=detail,
        )
    )
