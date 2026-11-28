class BaseService:
    def tax(self, amount):
        return amount * 0.18

    def describe(self):
        return self.__class__.__name__
