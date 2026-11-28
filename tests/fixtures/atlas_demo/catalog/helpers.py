def normalize(text):
    return text.strip().lower()


def unused_helper(value):
    return value * 2


def factorial(n):
    if n <= 1:
        return 1
    return n * factorial(n - 1)
