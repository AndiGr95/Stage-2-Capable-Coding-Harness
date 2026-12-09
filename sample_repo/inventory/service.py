"""Use cases for callers: add products, reserve and cancel stock."""

from inventory.domain import Product
from inventory.repository import InventoryRepository


class InventoryService:
    def __init__(self, repository: InventoryRepository):
        self.repository = repository

    def add_product(self, sku, name, stock=0):
        self.repository.add_product(Product(sku=sku, name=name, stock=stock))

    def restock(self, sku, quantity):
        self.repository.get_product(sku).restock(quantity)

    def reserve(self, sku, quantity):
        product = self.repository.get_product(sku)
        product.take(quantity)
        return self.repository.add_reservation(sku, quantity)

    def cancel(self, reservation_id):
        reservation = self.repository.get_reservation(reservation_id)
        self.repository.get_product(reservation.sku).give_back(reservation.quantity)
        self.repository.remove_reservation(reservation_id)

    def available(self, sku):
        return self.repository.get_product(sku).stock
