class Refused(Exception):
    """A rule stops the step. The message goes to the job log. It holds no task data, but the steps of the packages name
    the file and the package that they refuse."""
