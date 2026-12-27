"""Require the typed role input, even when a caller omits the whole assessment."""

from . import review


def main():
    review.main(require_assessment=True)
