"""Typer CLI for Newsbot."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Optional

import typer

from newsbot.config import load_config
from newsbot.cultural.collector import collect_cultural_dataset
from newsbot.cultural.discovery import DEFAULT_CULTURAL_QUERIES
from newsbot.cultural.export import export_cultural_dataset
from newsbot.cultural.repo import CulturalRepository
from newsbot.logging_setup import setup_logging
from newsbot.notify import send_notification
from newsbot.pipeline.extract import run_extract
from newsbot.pipeline.fetch import fetch_articles
from newsbot.pipeline.runner import execute_pipeline
from newsbot.store.db import Database

app = typer.Typer(help="Newsbot: Daily RSS news scraping pipeline.")
sources_app = typer.Typer(help="Manage and inspect configured sources.")
cultural_app = typer.Typer(help="Manage Bali Cultural Research Dataset.")
app.add_typer(sources_app, name="sources")
app.add_typer(cultural_app, name="cultural")


@app.command()
def run(
    stage: Optional[str] = typer.Option(
        None, "--stage", help="Run a single stage: ingest, select, fetch, extract, or summarize."
    ),
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """Run the full scraping pipeline or a single stage."""
    setup_logging()
    cfg = load_config(config_path)
    with Database(cfg.global_cfg.db_path) as db:
        try:
            run_id, status, stats = execute_pipeline(db=db, config=cfg, stage=stage)
        except Exception as exc:
            send_notification(cfg.notifications, "Newsbot Run Failed", f"Error: {exc}")
            raise typer.Exit(code=1) from exc

        selected_count = stats.get("select", {}).get("selected", None)
        if status == "failed" or (stage is None and selected_count == 0):
            send_notification(
                cfg.notifications,
                f"Newsbot Alert ({status})",
                f"run_id={run_id} status={status} selected={selected_count}",
            )

        typer.echo(f"Run {run_id} finished with status={status}")


@app.command()
def status(
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """Show last run summary and article counts per status."""
    cfg = load_config(config_path)
    with Database(cfg.global_cfg.db_path) as db:
        last_run = db.get_last_run()
        counts = db.get_status_counts()

    if last_run is None:
        typer.echo("No runs recorded yet.")
    else:
        typer.echo(
            f"Last run: id={last_run['id']} status={last_run['status']} "
            f"started={last_run['started_at']} finished={last_run['finished_at']}"
        )
        typer.echo(f"Stats: {last_run['stats']}")

    typer.echo("Articles by status:")
    if not counts:
        typer.echo("  (none)")
    else:
        for st, cnt in sorted(counts.items()):
            typer.echo(f"  {st}: {cnt}")


@app.command("retry-failed")
def retry_failed(
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """Retry failed articles that are still within max_retries."""
    setup_logging()
    cfg = load_config(config_path)
    with Database(cfg.global_cfg.db_path) as db:
        articles = db.get_retryable_failed_articles(cfg.global_cfg.max_retries)
        if not articles:
            typer.echo("No retryable failed articles.")
            return

        run_id = db.start_run()
        fetch_stats = fetch_articles(db=db, config=cfg, run_id=run_id, articles=articles)
        extract_stats = run_extract(db=db, config=cfg, run_id=run_id)
        stats = {"retry_fetch": fetch_stats, "extract": extract_stats}
        run_status = "partial" if fetch_stats["failed"] > 0 else "success"
        db.finish_run(run_id, run_status, stats)
        typer.echo(f"Retry run {run_id} finished: {stats}")


@app.command()
def export(
    format: str = typer.Option("json", "--format", help="Export format: json or csv."),
    date: Optional[str] = typer.Option(None, "--date", help="Filter by discovered date (YYYY-MM-DD)."),
    output: Optional[str] = typer.Option(None, "--output", help="Output file path."),
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """Export extracted articles from SQLite to JSON or CSV."""
    fmt = format.lower()
    if fmt not in ("json", "csv"):
        typer.echo("Invalid format. Use 'json' or 'csv'.", err=True)
        raise typer.Exit(code=2)

    cfg = load_config(config_path)
    with Database(cfg.global_cfg.db_path) as db:
        rows = db.export_articles(date_str=date)

    out_dir = Path("exports")
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = date or "all"
    out_path = Path(output) if output else out_dir / f"newsbot_{suffix}.{fmt}"

    if fmt == "json":
        out_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        fieldnames = [
            "id",
            "source",
            "title",
            "url",
            "published_at",
            "discovered_at",
            "status",
            "content_source",
            "content_hash",
            "rss_summary",
            "content_text",
        ]
        with out_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    typer.echo(f"Exported {len(rows)} articles to {out_path}")


@sources_app.command("list")
def sources_list(
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """List active sources."""
    cfg = load_config(config_path)
    with Database(cfg.global_cfg.db_path) as db:
        db.sync_sources(
            cfg.sources,
            default_max_per_run=cfg.global_cfg.default_max_per_run,
            default_delay_seconds=cfg.global_cfg.default_delay_seconds,
        )
        rows = db.list_sources(enabled_only=True)

    for row in rows:
        typer.echo(
            f"[{row['id']}] {row['name']} | max={row['max_per_run']} | "
            f"delay={row['delay_seconds']}s | {row['feed_url']}"
        )


@cultural_app.command("stats")
def cultural_stats(
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """Show Bali Cultural Research Dataset statistics."""
    cfg = load_config(config_path)
    with Database(cfg.global_cfg.db_path) as db:
        repo = CulturalRepository(db)
        stats = repo.get_stats()
    for table, count in stats.items():
        typer.echo(f"{table}: {count}")


@cultural_app.command("export")
def cultural_export(
    format: str = typer.Option("json", "--format", help="Export format: json, jsonl, or csv."),
    output: str = typer.Option("exports/cultural_dataset.json", "--output", help="Output file path."),
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """Export Bali Cultural Research Dataset."""
    cfg = load_config(config_path)
    with Database(cfg.global_cfg.db_path) as db:
        repo = CulturalRepository(db)
        count = export_cultural_dataset(repo=repo, output_path=output, fmt=format)
    typer.echo(f"Exported {count} cultural entities to {output}")


@cultural_app.command("collect")
def cultural_collect(
    limit: int = typer.Option(20, "--limit", help="Maximum discovered URLs to process."),
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """Discover, scrape, and extract Bali cultural entities into SQLite."""
    setup_logging()
    cfg = load_config(config_path)
    with Database(cfg.global_cfg.db_path) as db:
        stats = collect_cultural_dataset(db=db, config=cfg, limit=limit)
    typer.echo(f"Cultural collection finished: {stats}")


@cultural_app.command("sources")
def cultural_sources(
    config_path: str = typer.Option("config/config.yaml", "--config", help="Path to config.yaml."),
) -> None:
    """List discovery queries and recorded cultural sources."""
    cfg = load_config(config_path)
    typer.echo("Default discovery queries:")
    for q in DEFAULT_CULTURAL_QUERIES:
        typer.echo(f"  - {q}")
    with Database(cfg.global_cfg.db_path) as db:
        rows = db.conn.execute(
            "SELECT id, name, url, access_method FROM cultural_sources ORDER BY id ASC"
        ).fetchall()
    typer.echo("Recorded cultural sources:")
    if not rows:
        typer.echo("  (none)")
    else:
        for r in rows:
            typer.echo(f"  [{r['id']}] {r['name']} ({r['access_method']}) | {r['url']}")


if __name__ == "__main__":
    app()
