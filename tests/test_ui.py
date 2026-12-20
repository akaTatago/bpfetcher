import io

import pytest
from rich.console import Console
from rich.progress import Progress

from bpfetcher.errors import BlockedError
from bpfetcher.scrapers import fnac as fnac_module
from bpfetcher.utils import ui


@pytest.fixture
def progress():
    """A running progress bar attached to the UI, as main() does during a run."""
    bar = Progress(console=Console(file=io.StringIO()))
    bar.add_task("books", total=3)
    bar.start()
    ui.attach_progress(bar)
    yield bar
    ui.detach_progress()
    bar.stop()


def running(bar):
    return bar.live.is_started


# ------------------------------------------------------------------ say

def test_say_prints_the_text_as_it_is(capsys):
    ui.say("[Fnac] CAPTCHA detected [bold]now[/bold]")

    assert "[Fnac] CAPTCHA detected [bold]now[/bold]" in capsys.readouterr().out      # brackets are not markup


def test_say_with_a_style_colours_the_text(monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr(ui, "console", Console(file=out, force_terminal=True, color_system="standard"))

    ui.say("careful", style="yellow")

    assert "\x1b[33mcareful" in out.getvalue()


# ------------------------------------------------------------------ pausing the progress bar

def test_pause_without_a_progress_bar_just_runs_the_body():
    ran = []

    with ui.paused_progress():
        ran.append(1)

    assert ran == [1]


def test_the_progress_bar_is_stopped_during_the_pause_and_back_after(progress):
    with ui.paused_progress():
        assert not running(progress)

    assert running(progress)


def test_the_progress_bar_comes_back_even_if_the_pause_is_interrupted(progress):
    with pytest.raises(KeyboardInterrupt):
        with ui.paused_progress():
            raise KeyboardInterrupt

    assert running(progress)


def test_after_detaching_nothing_is_paused(progress):
    ui.detach_progress()

    with ui.paused_progress():
        assert running(progress)            # no longer ours to stop

    assert ui.current_progress() is None


def test_attach_and_current_progress(progress):
    assert ui.current_progress() is progress


# ------------------------------------------------------------------ ask_enter

def test_ask_enter_shows_the_message_and_waits_with_the_bar_stopped(progress, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr("builtins.input", lambda *a: seen.append(running(progress)) or "")

    ui.ask_enter("[Fnac] Blocked.", "[Fnac] Press ENTER...")

    assert seen == [False]                  # the user types while nothing is redrawing the screen
    assert running(progress)
    out = capsys.readouterr().out
    assert "[Fnac] Blocked." in out and "Press ENTER" in out


def test_ask_enter_without_a_terminal_raises_and_still_restores_the_bar(progress, monkeypatch):
    def no_terminal(*a):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_terminal)

    with pytest.raises(EOFError):
        ui.ask_enter("message")

    assert running(progress)


# ------------------------------------------------------------------ Fnac asking for help

class FakePage:
    def __init__(self, html_after_reload="<p>Resultados</p>", captcha_ok=True):
        self.html_after_reload, self.captcha_ok = html_after_reload, captcha_ok
        self.reloaded = False

    def reload(self, **kwargs):
        self.reloaded = True

    def content(self):
        return self.html_after_reload

    def wait_for_selector(self, *args, **kwargs):
        if not self.captcha_ok:
            raise TimeoutError("not solved")


@pytest.fixture(autouse=True)
def no_sleeping(monkeypatch):
    monkeypatch.setattr("bpfetcher.scrapers.fnac.time.sleep", lambda s: None)


def test_fnac_blocked_ip_asks_with_the_progress_bar_stopped(fnac, progress, monkeypatch):
    seen = []
    monkeypatch.setattr("builtins.input", lambda *a: seen.append(running(progress)) or "")
    fnac.page = FakePage()

    html = fnac._wait_for_unblock()

    assert seen == [False] and fnac.page.reloaded
    assert html == "<p>Resultados</p>" and running(progress)


def test_fnac_blocked_ip_says_what_to_do(fnac, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda *a: "")
    fnac.page = FakePage()

    fnac._wait_for_unblock()

    out = capsys.readouterr().out
    assert "DataDome" in out and "ENTER" in out and "[Fnac]" in out


def test_fnac_blocked_ip_when_not_interactive_does_not_ask(fnac, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("must not ask"))
    fnac.interactive = False

    with pytest.raises(BlockedError):
        fnac._wait_for_unblock()


def test_fnac_blocked_ip_without_a_terminal_is_a_block_not_a_crash(fnac, progress, monkeypatch):
    def no_terminal(*a):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_terminal)

    with pytest.raises(BlockedError, match="no terminal"):
        fnac._wait_for_unblock()

    assert running(progress)


def test_fnac_still_restricted_after_the_retry_is_a_block(fnac, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: "")
    fnac.page = FakePage(html_after_reload="<p>O acesso está temporariamente restrito</p>")

    with pytest.raises(BlockedError, match="still restricted"):
        fnac._wait_for_unblock()


def test_fnac_captcha_when_not_interactive_does_not_wait(fnac):
    fnac.interactive = False

    with pytest.raises(BlockedError):
        fnac._wait_for_captcha()


def test_fnac_captcha_waits_for_the_user_and_returns_the_page(fnac, capsys):
    fnac.page = FakePage(html_after_reload="<article class='Article-itemGroup'></article>")

    html = fnac._wait_for_captcha()

    assert "Article-itemGroup" in html
    assert "CAPTCHA" in capsys.readouterr().out


def test_fnac_captcha_not_solved_in_time_is_a_block(fnac):
    fnac.page = FakePage(captcha_ok=False)

    with pytest.raises(BlockedError, match="not solved"):
        fnac._wait_for_captcha()


def test_fnac_captcha_still_visible_after_waiting_is_a_block(fnac):
    fnac.page = FakePage(html_after_reload='<iframe src="https://geo.captcha-delivery.com/captcha/"></iframe>')

    with pytest.raises(BlockedError, match="not solved"):
        fnac._wait_for_captcha()


class FakeFetchPage:
    url = "https://www.fnac.pt/x"

    def __init__(self, html):
        self.html = html

    def goto(self, *args, **kwargs):
        pass

    def content(self):
        return self.html


def test_fnac_captcha_in_a_script_is_not_a_captcha(fnac, monkeypatch):
    html = ('<html><head><script src="https://captcha-delivery.com/js/"></script></head>'
            '<body><iframe style="display: none;"></iframe><article class="Article-itemGroup"></article></body></html>')
    monkeypatch.setattr(fnac, "_wait_for_captcha", lambda: pytest.fail("must not wait for a CAPTCHA"))
    fnac.page = FakeFetchPage(html)

    soup, _ = fnac._fetch("https://www.fnac.pt/x")

    assert soup.find("article", class_="Article-itemGroup")


def test_fnac_hidden_captcha_iframe_is_not_a_captcha(fnac, monkeypatch):
    html = '<iframe src="https://geo.captcha-delivery.com/captcha/" style="display: none;"></iframe>'
    monkeypatch.setattr(fnac, "_wait_for_captcha", lambda: pytest.fail("must not wait for a CAPTCHA"))
    fnac.page = FakeFetchPage(html)

    fnac._fetch("https://www.fnac.pt/x")


def test_fnac_visible_captcha_iframe_waits_for_the_user(fnac, monkeypatch):
    html = '<iframe src="https://geo.captcha-delivery.com/captcha/"></iframe>'
    waited = []
    monkeypatch.setattr(fnac, "_wait_for_captcha", lambda: waited.append(True) or "<p>ok</p>")
    fnac.page = FakeFetchPage(html)

    soup, _ = fnac._fetch("https://www.fnac.pt/x")

    assert waited and soup.find("p").get_text() == "ok"


def test_fnac_browser_startup_failure_stops_playwright(fnac, monkeypatch):
    class NoBrowser:
        def launch_persistent_context(self, **kwargs):
            raise RuntimeError("browser did not start")

    class Playwright:
        chromium = NoBrowser()
        stopped = False

        def stop(self):
            self.stopped = True

    playwright = Playwright()

    class SyncPlaywright:
        def start(self):
            return playwright

    monkeypatch.setattr(fnac_module, "sync_playwright", lambda: SyncPlaywright())
    monkeypatch.setattr(fnac_module.os, "makedirs", lambda *a, **k: None)

    with pytest.raises(RuntimeError, match="browser did not start"):
        fnac._init_browser()

    assert playwright.stopped
    assert fnac.playwright is None and fnac.context is None and fnac.page is None


def test_fnac_close_survives_a_broken_driver_and_stops_playwright(fnac):
    class BrokenContext:
        def close(self):
            raise RuntimeError("Connection closed while reading from the driver")

    class Playwright:
        stopped = False

        def stop(self):
            self.stopped = True

    playwright = Playwright()
    fnac.context = BrokenContext()
    fnac.playwright = playwright

    fnac.close()

    assert playwright.stopped
    assert fnac.context is None and fnac.playwright is None
    fnac.close()      # safe to call twice