from django.shortcuts import render
from django.views import View

from .services import PriceCalculator, list_products


def index(request):
    products = list_products(request.GET.get("q", ""))
    return render(request, "catalog/index.html", {"products": products})


class ProductDetailView(View):
    def get(self, request, pk):
        calc = PriceCalculator()
        return render(request, "catalog/detail.html", {"total": calc.total(10)})


def mystery(request):
    return undefined_function(request)
