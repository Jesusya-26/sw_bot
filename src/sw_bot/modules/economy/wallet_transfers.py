"""Transfer a character's own funds between two balances without issuing new ryo."""

from hashlib import sha256

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.modules.workflow.storage import add, one, utcnow
from sw_bot.modules.workflow.submissions import _player_character

MAX_BALANCE = 2**63 - 1


class WalletTransfers:
    """Apply audited, idempotent transfers for the active owner's character."""

    def __init__(self, operations):
        """Use actor-scoped transactions for wallet ownership checks and writes."""
        self._operations = operations

    async def transfer(self, *, telegram_id, character_id, direction, amount_ryo, submission_key):
        """Move ryo between carried and stored funds and return both resulting balances.

        Repeating the same submission key and parameters returns current balances. A reused key with different
        parameters raises a conflict.
        """
        if (
            direction not in {"deposit", "withdraw"}
            or not isinstance(amount_ryo, int)
            or isinstance(amount_ryo, bool)
            or not 1 <= amount_ryo <= MAX_BALANCE
            or not isinstance(submission_key, str)
            or not submission_key.strip()
            or len(submission_key) > 96
        ):
            raise ApplicationValidationError("Укажи направление и целую положительную сумму в рё.")

        amount = -amount_ryo if direction == "deposit" else amount_ryo
        key = f"storage-transfer:{character_id}:{sha256(submission_key.encode()).hexdigest()}"
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            await _player_character(connection, actor, character_id, lock=True)
            wallet = await one(
                connection, db.CharacterWallet, db.CharacterWallet.character_id == character_id, lock=True
            )
            if wallet is None:
                raise ApplicationValidationError("У персонажа ещё нет кошелька.")
            carried, stored = wallet["balance_ryo"], wallet["storage_balance_ryo"]
            previous = await one(connection, db.WalletTransaction, db.WalletTransaction.operation_key == key)
            if previous is not None:
                if previous["amount_ryo"] != amount or previous["created_by"] != actor.user_id:
                    raise ConflictError("Этот перевод уже выполнен с другими параметрами. Открой новую форму.")
                return {"carried": str(carried), "storage": str(stored)}

            next_carried, next_stored = carried + amount, stored - amount
            if next_carried < 0:
                raise ApplicationValidationError("В кошельке недостаточно рё.")
            if next_stored < 0:
                raise ApplicationValidationError("В хранилище недостаточно рё.")
            if max(next_carried, next_stored) > MAX_BALANCE:
                raise ApplicationValidationError("Сумма превышает допустимый остаток.")
            await add(
                connection,
                db.WalletTransaction,
                character_id=character_id,
                amount_ryo=amount,
                balance_before_ryo=carried,
                balance_after_ryo=next_carried,
                storage_balance_before_ryo=stored,
                storage_balance_after_ryo=next_stored,
                operation_key=key,
                created_by=actor.user_id,
                description="Перевод в хранилище" if amount < 0 else "Перевод из хранилища",
            )
            if connection.dialect.name == "sqlite":
                await connection.execute(
                    sa.update(db.CharacterWallet)
                    .where(db.CharacterWallet.character_id == character_id)
                    .values(balance_ryo=next_carried, storage_balance_ryo=next_stored, updated_at=utcnow())
                )
            return {"carried": str(next_carried), "storage": str(next_stored)}
