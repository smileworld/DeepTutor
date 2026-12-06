"""Inspect and distill the cognition decision ledger (Phase 4 learning loop)."""

from __future__ import annotations

import json
import time

import typer


def _window(days: int) -> tuple[float, float]:
    end = time.time()
    return end - max(int(days), 1) * 86400.0, end


def register(group: typer.Typer) -> None:
    @group.command("stats")
    def stats(
        days: int = typer.Option(7, "--days", help="Look back this many days."),
        as_json: bool = typer.Option(False, "--json", help="Print the aggregate as JSON."),
    ) -> None:
        """Summarize recent routing decisions from the decision ledger."""
        from deeptutor.services.cognition.ledger import KIND_ROUTE, decision_records
        from deeptutor.services.cognition.priors import distill, format_summary

        start, end = _window(days)
        summary = distill(decision_records(start, end, kind=KIND_ROUTE))
        if summary["route_turns"] <= 0:
            typer.echo("No routing decisions recorded (ledger off, or the window is empty).")
            return
        if as_json:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            typer.echo(format_summary(summary, window=(start, end)))

    @group.command("distill")
    def distill(
        days: int = typer.Option(7, "--days", help="Look back this many days."),
    ) -> None:
        """Write ledger-derived routing priors into L2 chat memory."""
        from deeptutor.services.cognition.priors import distill_and_write

        from .common import maybe_run

        start, end = _window(days)

        async def _run():
            return await distill_and_write(start, end)  # noqa: ANN001

        result = maybe_run(_run())
        if result is None:
            typer.echo("No routing decisions in the window; nothing written.")
            return
        summary = result["summary"]
        outcome = "written" if result["written"] else "NOT written"
        typer.echo(
            f"{outcome}: {summary['route_turns']} routing turns, "
            f"{len(summary['pairs'])} pair(s) -> L2 chat memory (Routing priors)."
        )
