"""What the user sees in the terminal, shared by the CLI and the scrapers.

The CLI shows a live progress bar. While it is on screen, a scraper that prints a message or waits
for the user (Fnac asking to solve a CAPTCHA or to change network) would fight with it: the bar
redraws many times a second, over the message and over the line where the user is typing.
So everything that talks to the user goes through here, and anything that waits for the user
stops the bar first and starts it again afterwards.
"""
from contextlib import contextmanager

from rich.console import Console
from rich.markup import escape

console = Console()

_progress = None      # the progress bar of the run in progress, if any


def attach_progress(progress):
    """The CLI says which progress bar is on screen, so that a pause can stop it."""
    global _progress
    _progress = progress


def detach_progress():
    global _progress
    _progress = None


def current_progress():
    return _progress


def say(text, style=None, soft_wrap=False):
    """Print a message above the progress bar. The text is shown as it is: [brackets] are not markup."""
    console.print(escape(text), style=style, soft_wrap=soft_wrap)


@contextmanager
def paused_progress():
    """Stop the progress bar while the user has to do something, and start it again after (even on Ctrl+C)."""
    progress = _progress
    if progress is not None:
        progress.stop()
    try:
        yield
    finally:
        if progress is not None:
            progress.start()


def ask_enter(*lines, style="yellow"):
    """Show these lines and wait for ENTER, with the progress bar stopped.
    Raises EOFError if there is no terminal to answer on."""
    with paused_progress():
        for line in lines:
            say(line, style=style)
        input()