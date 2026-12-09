"""Acceptance check for the Stage 1 bug fix: restock must reject non-positive quantities."""

import pytest

from inventory.repository import InventoryRepository
from inventory.service import InventoryService


@pytest.mark.parametrize("bad_quantity", [0, -3])
def test_restock_rejects_non_positive_quantity(bad_quantity):
    service = InventoryService(InventoryRepository())
    service.add_product("apple", "Apple", stock=10)
    with pytest.raises(ValueError):
        service.restock("apple", bad_quantity)
    assert service.available("apple") == 10
