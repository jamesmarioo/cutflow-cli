"""Exit codes, and the one exception for everything a user can act on."""

OK = 0
FINDINGS = 1
FAILED = 2
INTERRUPTED = 130


class CutflowError(Exception):
    """The message is one or two sentences, shown without a traceback; exit code 2."""
