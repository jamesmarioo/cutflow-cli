"""Command line entry point: parse, dispatch, and turn errors into exit codes."""

from __future__ import annotations

import argparse
import errno
import os
import sys
from collections.abc import Sequence

from cutflow import __version__
from cutflow.commands import chapters, export_edl, normalize, proxy, silence
from cutflow.console import Console, prepare_streams
from cutflow.errors import FAILED, INTERRUPTED, OK, CutflowError

COMMANDS = {
    "silence": silence,
    "normalize": normalize,
    "export-edl": export_edl,
    "proxy": proxy,
    "chapters": chapters,
}

EPILOG = """\
exit codes:
  0    done
  1    done, but something needs your attention (see the warning)
  2    wrong usage, unreadable input, or FFmpeg missing or failing
  130  stopped with Ctrl+C
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cutflow",
        description="FFmpeg automation for the steps before and after the edit.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"cutflow {__version__}")
    parser.add_argument("--no-color", action="store_true", help="print without colours")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    for name, module in COMMANDS.items():
        command = subparsers.add_parser(name, help=module.HELP, description=module.HELP)
        module.configure(command)
        command.add_argument(
            "--no-color", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS
        )
    return parser


def _reader_has_gone(error: OSError) -> bool:
    """Whether something like `head` closed the pipe. Windows reports that as EINVAL."""
    closed_on_windows = sys.platform == "win32" and error.errno == errno.EINVAL
    return isinstance(error, BrokenPipeError) or (closed_on_windows and not error.filename)


def main(argv: Sequence[str] | None = None) -> int:
    prepare_streams()
    args = build_parser().parse_args(argv)
    console = Console(no_color=args.no_color)
    try:
        code = COMMANDS[args.command].run(args, console)
        sys.stdout.flush()
    except CutflowError as error:
        console.error(str(error))
        return FAILED
    except KeyboardInterrupt:
        console.note("stopped")
        return INTERRUPTED
    except OSError as error:
        if _reader_has_gone(error):
            # Python would try to write the rest once more on exit, and complain.
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return OK
        console.error(f"{error.filename}: {error.strerror}" if error.filename else str(error))
        return FAILED
    return code
