"""``deeptutor run chat --auto-route`` — one-turn routing via a CLI option.

``auto`` is a deliberately removed capability name (upstream keeps a
regression test on that), so one-turn cognitive routing is exposed as the
``--auto-route`` option instead: it sets the per-turn ``auto_route`` flag
that request_preparer already honours, without touching global settings and
without re-using the reserved word.
"""

from __future__ import annotations

from typer.testing import CliRunner

from deeptutor.app import TurnRequest
from deeptutor_cli.main import app

runner = CliRunner()


def _install_fake_runtime(monkeypatch, captured_requests: list[TurnRequest]) -> None:
    async def _start_turn(self, request):  # noqa: ANN001
        if isinstance(request, dict):
            request = TurnRequest(**request)
        captured_requests.append(request)
        return {"id": request.session_id or "session-1"}, {"id": "turn-1"}

    async def _stream_turn(self, turn_id: str, after_seq: int = 0):  # noqa: ANN001
        yield {"type": "session", "turn_id": turn_id, "seq": after_seq}
        yield {"type": "content", "content": "response body"}
        yield {"type": "result", "metadata": {"response": "response body"}}
        yield {"type": "done"}

    monkeypatch.setattr("deeptutor.app.facade.DeepTutorApp.start_turn", _start_turn)
    monkeypatch.setattr("deeptutor.app.facade.DeepTutorApp.stream_turn", _stream_turn)


def test_auto_route_flag_opts_one_turn_into_routing(monkeypatch) -> None:
    captured_requests: list[TurnRequest] = []
    _install_fake_runtime(monkeypatch, captured_requests)

    result = runner.invoke(
        app, ["run", "chat", "hello world", "--auto-route", "--format", "json"]
    )

    assert result.exit_code == 0, result.output
    assert captured_requests[0].capability == "chat"
    assert captured_requests[0].auto_route is True


def test_auto_route_defaults_to_following_the_settings(monkeypatch) -> None:
    captured_requests: list[TurnRequest] = []
    _install_fake_runtime(monkeypatch, captured_requests)

    result = runner.invoke(app, ["run", "chat", "hello world", "--format", "json"])

    assert result.exit_code == 0, result.output
    assert captured_requests[0].auto_route is None


def test_no_auto_route_flag_opts_out_for_one_turn(monkeypatch) -> None:
    captured_requests: list[TurnRequest] = []
    _install_fake_runtime(monkeypatch, captured_requests)

    result = runner.invoke(
        app, ["run", "chat", "hello world", "--no-auto-route", "--format", "json"]
    )

    assert result.exit_code == 0, result.output
    assert captured_requests[0].auto_route is False
