"""Normalize source offers to individual inventory units without losing sale terms."""

import math
from fractions import Fraction

from sw_bot.messages import text as copy_text


def normalize_item_units(fields: dict, attributes: dict, issues: list[dict]) -> None:
    """Update copied item data in place; weights already refer to one piece or metre.

    Source annotations retain historical offer counts in ``pack_size``. Length
    offers take precedence because some legacy entries describe one ten-metre
    offer. Manufacturing output and uses never determine the purchased quantity.
    """
    offer_count = fields.pop("pack_size", None)
    length = attributes.pop("sale_unit_length_m", None)
    notation = {key: attributes.pop(key) for key in ("sale_unit", "price_unit", "quantity_unit") if key in attributes}
    unit = attributes.get("weight_rule", {}).get("unit")
    unit = "metre" if length is not None or unit == "metre" or notation.get("quantity_unit") == "metre" else "piece"
    quantity = length if length is not None else (1 if offer_count is None else offer_count)
    if isinstance(quantity, float) and not math.isfinite(quantity):
        raise ValueError("Nonfinite source offer quantity.")
    price = fields.get("price_ryo")
    attributes["inventory_unit"] = unit
    attributes["source_offer"] = {
        "quantity": quantity,
        "unit": unit,
        "price_ryo": price,
        "quantity_was_unspecified": length is None and offer_count is None,
        "notation": notation,
    }
    if type(quantity) not in (int, float) or quantity <= 0:
        issues.append(
            {
                "code": "invalid_source_quantity",
                "message": copy_text("catalogs.preparation_units.normalize_item_units.text_01"),
                "severity": "blocking",
            }
        )
        fields["price_ryo"] = None
        return
    # Invalid source prices remain visible and blocked by the field validator.
    if not isinstance(price, int) or isinstance(price, bool) or price < 0:
        return
    unit_price = Fraction(price) / Fraction(str(quantity))
    if unit_price.denominator == 1:
        fields["price_ryo"] = unit_price.numerator
        return
    attributes["source_offer"]["unit_price_ryo_exact"] = str(unit_price)
    fields["price_ryo"] = None
    issues.append(
        {
            "code": "fractional_unit_price",
            "message": copy_text("catalogs.preparation_units.normalize_item_units.text_02"),
            "severity": "blocking",
        }
    )
