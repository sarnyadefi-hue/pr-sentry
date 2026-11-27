"""Small arithmetic helpers used as the PR Sentry fixture target repo."""


def add(a, b):
    return a + b


def subtract(a, b):
    return a - b


def multiply(a, b):
    return a * b


def divide(a, b):
    if b == 0:
        raise ZeroDivisionError("cannot divide by zero")
    return a / b


def clamp(value, low, high):
    return max(low, min(high, value))
