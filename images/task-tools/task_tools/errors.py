class Refused(Exception):
    """A rule stops the step. The message goes to the job log, so it holds no task data."""
