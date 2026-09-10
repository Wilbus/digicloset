"""Command line: serve, back up, restore, verify, and manage accounts."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Annotated

import typer

from . import __version__
from . import backup as backup_mod
from .auth import create_user
from .config import get_settings
from .db import Database
from .maintenance import run_housekeeping
from .storage import Storage

app = typer.Typer(
    help="DigiCloset — a self-hosted digital wardrobe.",
    no_args_is_help=True,
    add_completion=False,
)


def _open() -> tuple[Database, Storage]:
    settings = get_settings()
    storage = Storage(settings.data_dir)
    storage.ensure(settings.data_dir)
    return Database(settings.db_path), storage


@app.command()
def version() -> None:
    """Print the version and where the data lives."""
    settings = get_settings()
    typer.echo(f"digicloset {__version__}")
    typer.echo(f"data dir: {settings.data_dir}")


@app.command()
def serve(
    host: str = "0.0.0.0",
    port: int = 8000,
    reload: bool = False,
) -> None:
    """Run the web server."""
    import uvicorn

    uvicorn.run("digicloset.main:app", host=host, port=port, reload=reload)


@app.command()
def backup(
    out: Annotated[Path | None, typer.Option(help="Directory for the archive")] = None,
) -> None:
    """Write a portable archive of the whole closet."""
    db, storage = _open()
    archive = backup_mod.create(db, storage, out)
    size_mb = archive.stat().st_size / (1024 * 1024)
    typer.echo(f"wrote {archive} ({size_mb:.1f} MB)")


@app.command()
def restore(
    archive: Annotated[Path, typer.Argument(help="Path to a .tar.gz backup")],
    force: Annotated[bool, typer.Option(help="Overwrite an existing closet")] = False,
) -> None:
    """Restore an archive into DATA_DIR."""
    settings = get_settings()
    storage = Storage(settings.data_dir)
    try:
        manifest = backup_mod.restore(archive, storage, force=force)
    except (FileExistsError, ValueError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc

    counts = ", ".join(f"{k}={v}" for k, v in manifest["counts"].items())
    typer.echo(f"restored backup from {manifest['created_at']} ({counts})")
    typer.echo("run `digicloset verify` to confirm every file arrived")


@app.command()
def verify() -> None:
    """Check that every file the database references is present and intact."""
    db, storage = _open()
    report = backup_mod.verify(db, storage)

    typer.echo(f"checked {report.checked} referenced file(s)")
    for entry in report.missing:
        typer.secho(f"  MISSING  {entry}", fg=typer.colors.RED)
    for entry in report.orphans:
        typer.secho(f"  ORPHAN   {entry}", fg=typer.colors.YELLOW)

    if report.ok:
        typer.secho("all good", fg=typer.colors.GREEN)
    else:
        typer.secho(
            f"{len(report.missing)} missing, {len(report.orphans)} orphaned",
            fg=typer.colors.RED,
        )
        raise typer.Exit(1)


@app.command("create-user")
def create_user_cmd(
    email: str,
    password: Annotated[str, typer.Option(prompt=True, hide_input=True, confirmation_prompt=True)],
) -> None:
    """Create an account from the command line."""
    db, _ = _open()
    try:
        user = create_user(db, email, password)
    except sqlite3.IntegrityError as exc:
        typer.secho(f"{email} is already registered", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"created {user.email} ({user.id})")


@app.command()
def recut(
    method: Annotated[
        str | None, typer.Option(help="Model to use; default is the chain's first")
    ] = None,
    only_stale: Annotated[
        bool, typer.Option(help="Skip items already cut with that method")
    ] = True,
    email: Annotated[str | None, typer.Option(help="Limit to one account")] = None,
) -> None:
    """Re-cut every stored item against its archived original.

    Use after changing the default model: existing items keep whatever cutout
    they were created with until they are re-run.
    """
    from .imaging.bg_removal import build_chain
    from .imaging.pipeline import process_item

    settings = get_settings()
    db, storage = _open()
    chain = build_chain(settings)

    target = chain.resolve(method) if method else (chain.names() or [None])[0]
    if target is None or chain.get(target) is None:
        typer.secho(
            f"method {target!r} is not available; have: {chain.names()}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)

    sql = "SELECT id, bg_method, original_path FROM items WHERE status != 'draft'"
    params: list = []
    if email:
        row = db.one("SELECT id FROM users WHERE email = ?", (email.strip().lower(),))
        if row is None:
            typer.secho(f"no account for {email}", fg=typer.colors.RED, err=True)
            raise typer.Exit(1)
        sql += " AND user_id = ?"
        params.append(row["id"])

    rows = [
        r
        for r in db.query(sql + " ORDER BY created_at", tuple(params))
        if r["original_path"] and not (only_stale and chain.resolve(r["bg_method"] or "") == target)
    ]
    if not rows:
        typer.echo("nothing to do")
        return

    typer.echo(f"re-cutting {len(rows)} item(s) with {target}")
    with typer.progressbar(rows, label="cutting") as progress:
        for row in progress:
            process_item(db, storage, chain, settings.max_image_dim, row["id"], target)
    typer.secho("done", fg=typer.colors.GREEN)


@app.command()
def housekeeping() -> None:
    """Sweep abandoned upload drafts and expired sessions."""
    db, storage = _open()
    result = run_housekeeping(db, storage, get_settings().draft_ttl_hours)
    typer.echo(f"removed {result['drafts']} draft(s), {result['sessions']} expired session(s)")


if __name__ == "__main__":
    app()
