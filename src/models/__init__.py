# Re-export all table=True SQLModel models here so Alembic discovers them automatically.
from src.models.customer import Customer
from src.models.file import StoredFile
from src.models.transaction import Transaction
from src.models.user import User

__all__ = ["Customer", "StoredFile", "Transaction", "User"]
