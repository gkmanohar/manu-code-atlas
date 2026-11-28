import importlib


def load(name):
    module = importlib.import_module(name)
    return getattr(module, "entry")
