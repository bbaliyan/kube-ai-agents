"""Verifies that handoff.json still is the assembly of its inputs. It writes nothing."""

from . import handoff


def main():
    handoff.main(verify=True)
