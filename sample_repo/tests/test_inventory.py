import pytest

from inventory.domain import OutOfStock
from inventory.repository import InventoryRepository
from inventory.service import InventoryService


def make_service():
    service = InventoryService(InventoryRepository())
    service.add_product("apple", "Apple", stock=10)
    return service


def test_reserve_reduces_available_stock():
    service = make_service()
    reservation = service.reserve("apple", 3)
    assert reservation.quantity == 3
    assert service.available("apple") == 7


def test_cancel_gives_stock_back():
    service = make_service()
    reservation = service.reserve("apple", 3)
    service.cancel(reservation.id)
    assert service.available("apple") == 10
    assert service.repository.list_reservations() == []


def test_cannot_reserve_more_than_stock():
    service = make_service()
    with pytest.raises(OutOfStock):
        service.reserve("apple", 11)


def test_unknown_product_is_rejected():
    service = make_service()
    with pytest.raises(ValueError):
        service.reserve("pear", 1)


def test_restock_adds_stock():
    service = make_service()
    service.restock("apple", 5)
    assert service.available("apple") == 15
