"""Business rules for products and reservations."""

from dataclasses import dataclass


class OutOfStock(Exception):
    """Raised when a product does not have enough stock."""


@dataclass
class Product:
    sku: str
    name: str
    stock: int = 0

    def restock(self, quantity):
        self.stock += quantity

    def take(self, quantity):
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        if quantity > self.stock:
            raise OutOfStock(f"only {self.stock} of {self.sku} left")
        self.stock -= quantity

    def give_back(self, quantity):
        self.stock += quantity


@dataclass
class Reservation:
    id: int
    sku: str
    quantity: int
