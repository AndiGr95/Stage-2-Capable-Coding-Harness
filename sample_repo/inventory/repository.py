"""Stores products and reservations in memory."""

from inventory.domain import Product, Reservation


class InventoryRepository:
    def __init__(self):
        self._products = {}
        self._reservations = {}
        self._next_id = 1

    def add_product(self, product: Product):
        self._products[product.sku] = product

    def get_product(self, sku) -> Product:
        if sku not in self._products:
            raise ValueError(f"unknown product: {sku}")
        return self._products[sku]

    def add_reservation(self, sku, quantity) -> Reservation:
        reservation = Reservation(id=self._next_id, sku=sku, quantity=quantity)
        self._reservations[reservation.id] = reservation
        self._next_id += 1
        return reservation

    def get_reservation(self, reservation_id) -> Reservation:
        if reservation_id not in self._reservations:
            raise ValueError(f"unknown reservation: {reservation_id}")
        return self._reservations[reservation_id]

    def remove_reservation(self, reservation_id):
        del self._reservations[reservation_id]

    def list_reservations(self):
        return list(self._reservations.values())
