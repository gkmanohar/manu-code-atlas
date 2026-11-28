from . import helpers
from .base import BaseService
from .models import Product


def list_products(query):
    cleaned = helpers.normalize(query)
    return Product.objects.filter(title__icontains=cleaned)


class PriceCalculator(BaseService):
    def total(self, amount):
        if amount < 0:
            raise ValueError("negative")
        return amount + self.tax(amount)

    def label(self):
        return super().describe()
