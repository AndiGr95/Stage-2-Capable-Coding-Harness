"""Acceptance check for the Stage 2 feature: optional expiry for reservations.

This folder is outside the agent's working copy. It is mounted read-only.
"""

import pytest

from inventory.repository import InventoryRepository
from inventory.service import InventoryService


def make_service():
    service = InventoryService(InventoryRepository())
    service.add_product("apple", "Apple", stock=10)
    return service


def test_reserve_without_expiry_still_works():
    service = make_service()
    reservation = service.reserve("apple", 3)
    assert reservation.expires_at is None
    assert service.available("apple") == 7


def test_reservation_stores_expiry():
    service = make_service()
    reservation = service.reserve("apple", 2, expires_at=100.0)
    assert reservation.expires_at == 100.0
    assert service.repository.get_reservation(reservation.id).expires_at == 100.0


def test_release_expired_gives_stock_back():
    service = make_service()
    service.reserve("apple", 2, expires_at=100.0)
    service.reserve("apple", 3, expires_at=200.0)
    service.reserve("apple", 1)
    released = service.release_expired(now=150.0)
    assert released == 1
    assert service.available("apple") == 6
    assert len(service.repository.list_reservations()) == 2


@pytest.mark.parametrize("bad_value", [0, -5, "tomorrow"])
def test_invalid_expiry_is_rejected(bad_value):
    service = make_service()
    with pytest.raises(ValueError, match="expires_at"):
        service.reserve("apple", 1, expires_at=bad_value)
    assert service.available("apple") == 10
