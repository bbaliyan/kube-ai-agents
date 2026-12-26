"""The one way to the log of a job. No other module prints.

GitLab Runner takes a line of the log that is a JSON object with `command_exit_code` as the exit code of the job. A path,
a version or a message of a tool can hold one. So no line has a `{`, and no line has a character that a terminal or the
runner reads as a command.
"""

import sys


def clean(text):
    return "\n".join(
        "".join(character if character.isprintable() else "?" for character in line).replace("{", "(")
        for line in str(text).split("\n"))


def say(text, file=None):
    print(clean(text), file=file or sys.stdout, flush=True)
