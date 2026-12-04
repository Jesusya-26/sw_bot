"""Wallet deltas backed by the immutable wallet transaction journal."""

from typing import Any, cast

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.contracts import (
    EffectChange,
    EffectContext,
    EffectHandler,
    WalletEffect,
)
from sw_bot.modules.workflow.storage import add, one


class WalletHandler(EffectHandler[WalletEffect]):
    """Project wallet changes and record the before-and-after balance in the ledger."""

    fields = frozenset({"amount_ryo", "expected_balance_ryo"})
    model = m.RequestWalletEffect

    def normalize(self, effect: dict[str, Any]) -> WalletEffect:
        """Require a nonzero signed amount in whole ryo."""
        amount = effect.get("amount_ryo")
        if isinstance(amount, bool) or not isinstance(amount, int) or not amount or abs(amount) > 2**62:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.wallet.WalletHandler.normalize.text_01")
            )
        expected = effect.get("expected_balance_ryo")
        if expected is not None and (
            not isinstance(expected, int) or isinstance(expected, bool) or not 0 <= expected < 2**63
        ):
            raise ApplicationValidationError("Укажи допустимый исходный баланс.")
        return cast(WalletEffect, effect)

    async def project(self, context: EffectContext, effect: WalletEffect) -> tuple[int, int]:
        """Compute the ordered wallet balance and reject a negative result."""
        wallet = await one(
            context.connection,
            m.CharacterWallet,
            m.CharacterWallet.character_id == effect["character_id"],
            lock=context.lock,
        )
        if wallet is None:
            raise ApplicationValidationError(copy_text("economy.effect_handlers.wallet.WalletHandler.project.text_01"))
        before, after = context.advance(("wallet", effect["character_id"]), wallet["balance_ryo"], effect["amount_ryo"])
        expected = effect.get("expected_balance_ryo")
        if expected is not None and before != expected:
            raise ConflictError("Баланс кошелька изменился. Проверь сумму по актуальному досье.")
        if after < 0:
            raise ApplicationValidationError(copy_text("economy.effect_handlers.wallet.WalletHandler.project.text_02"))
        if after >= 2**63:
            raise ApplicationValidationError("Сумма превышает допустимый остаток.")
        return before, after

    async def apply(
        self, context: EffectContext, request_id: int, change: EffectChange[WalletEffect], effect_id: int
    ) -> None:
        """Insert the ledger entry that applies the projected balance in PostgreSQL."""
        effect = change["effect"]
        # The journal trigger updates the balance; direct writes would bypass the audit contract.
        await add(
            context.connection,
            m.WalletTransaction,
            character_id=effect["character_id"],
            amount_ryo=effect["amount_ryo"],
            balance_before_ryo=change["before"],
            balance_after_ryo=change["after"],
            source_request_id=request_id,
            source_effect_id=effect_id,
            operation_key=f"effect:{effect_id}",
            description="Последствие одобренной заявки",
            created_by=context.actor.user_id,
        )
