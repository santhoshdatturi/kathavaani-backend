# Re-export all table=True SQLModel models here so Alembic discovers them automatically.
from src.models.file import StoredFile
from src.models.user import User

__all__ = ["StoredFile", "User"]
