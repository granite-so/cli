from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlencode

import typer
from rich.table import Table

from novps.client import NoVPSClient, get_client
from novps.output import console, output, print_json

app = typer.Typer(no_args_is_help=True)
repos_app = typer.Typer(no_args_is_help=True, help="Repositories of a namespace.")
digests_app = typer.Typer(no_args_is_help=True, help="Digests (image manifests) of a repository.")

app.add_typer(repos_app, name="repos")
app.add_typer(digests_app, name="digests")

COLUMNS = [
    ("id", "ID"),
    ("name", "Name"),
    ("region", "Region"),
    ("host", "Host"),
    ("plan", "Plan"),
    ("created_at", "Created At"),
]

REPO_COLUMNS = [
    ("name", "Repository"),
    ("artifact_count", "Digests"),
    ("pull_count", "Pulls"),
    ("updated_at", "Updated At"),
]

DIGEST_COLUMNS = [
    ("digest", "Digest"),
    ("tags", "Tags"),
    ("platform", "Platform"),
    ("size", "Size"),
    ("push_time", "Pushed At"),
    ("pull_time", "Pulled At"),
]

FULL_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
DIGEST_PREFIX = re.compile(r"^(sha256:)?[0-9a-f]{1,64}$")
# Digests in tables: `sha256:` + this many hex characters (any unique prefix is accepted back).
SHORT_DIGEST_LEN = 12

NAMESPACE_HELP = "Namespace name or ID."
REPOSITORY_HELP = "Repository name, e.g. 'api' or 'team/api'."


def _format_size(size: Any) -> str:
    if size is None or size == "":
        return "-"
    try:
        n = float(size)
    except (TypeError, ValueError):
        return str(size)
    if n <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1
    return f"{n:.1f} {units[i]}" if i > 0 else f"{int(n)} {units[i]}"


def _short_digest(digest: Any) -> str:
    text = str(digest or "")
    if text.startswith("sha256:"):
        return text[: len("sha256:") + SHORT_DIGEST_LEN]
    return text


def _format_tags(tags: Any) -> str:
    return ", ".join(tags) if tags else "[dim]untagged[/dim]"


def _format_time(value: Any) -> str:
    return str(value) if value else "-"


def _format_platform(artifact: dict[str, Any]) -> str:
    """The image's platform, or the platforms of a multi-arch index."""
    if artifact.get("platform"):
        return str(artifact["platform"])
    platforms = [m.get("platform") for m in artifact.get("manifests") or [] if m.get("platform")]
    return ", ".join(platforms) if platforms else "-"


def _namespace_path(namespace: str) -> str:
    return f"/registry/{quote(namespace, safe='')}"


def _list_digests(client: NoVPSClient, namespace: str, repository: str) -> list[dict[str, Any]]:
    resp = client.get(f"{_namespace_path(namespace)}/artifacts", params={"repository": repository})
    return resp.get("data", [])


def _match_prefix(artifacts: list[dict[str, Any]], prefix: str) -> list[str]:
    wanted = prefix if prefix.startswith("sha256:") else "sha256:" + prefix
    return [a["digest"] for a in artifacts if str(a.get("digest", "")).startswith(wanted)]


def _resolve_reference(client: NoVPSClient, namespace: str, repository: str, ref: str) -> str:
    """A full digest or a tag as is; a unique digest prefix → the full digest."""
    if FULL_DIGEST.match(ref) or not DIGEST_PREFIX.match(ref):
        return ref
    artifacts = _list_digests(client, namespace, repository)
    if any(ref in (a.get("tags") or []) for a in artifacts):
        return ref  # a tag that looks like hex
    matches = _match_prefix(artifacts, ref)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        typer.echo(f"Error: '{ref}' matches {len(matches)} digests; give more characters.", err=True)
        raise typer.Exit(code=1)
    if ref.startswith("sha256:"):
        typer.echo(f"Error: no digest starting with '{ref}' in {namespace}/{repository}.", err=True)
        raise typer.Exit(code=1)
    return ref


@app.command("list")
def list_registry(
    json: bool = typer.Option(False, "--json", help="Output as JSON."),
    project: str = typer.Option("default", "--project", "-p", help="Project alias."),
) -> None:
    """List registry namespaces."""
    client = get_client(project)
    resp = client.get("/registry")
    data = resp.get("data", [])
    output(data, COLUMNS, title="Registry Namespaces", as_json=json)


@app.command("get")
def get_namespace(
    namespace: str = typer.Argument(help=NAMESPACE_HELP),
    json: bool = typer.Option(False, "--json", help="Output as JSON."),
    project: str = typer.Option("default", "--project", "-p", help="Project alias."),
) -> None:
    """Show a namespace: usage and repositories."""
    client = get_client(project)
    data = client.get(_namespace_path(namespace)).get("data", {})
    if json:
        print_json(data)
        return

    table = Table(show_header=False, box=None)
    table.add_column("Field", style="bold")
    table.add_column("Value")
    total = data.get("total_size") or 0
    used = _format_size(data.get("used_size"))
    table.add_row("ID", str(data.get("id", "")))
    table.add_row("Name", str(data.get("name", "")))
    table.add_row("Region", str(data.get("region", "")))
    table.add_row("Host", str(data.get("host", "")))
    table.add_row("Plan", str(data.get("plan", "")))
    table.add_row("Used", f"{used} of {_format_size(total)}" if total > 0 else used)
    table.add_row("Pull", f"docker pull {data.get('host')}/{data.get('name')}/<repository>:<tag>")
    table.add_row("Created At", str(data.get("created_at", "")))
    console.print(table)
    console.print()
    output(data.get("repositories") or [], REPO_COLUMNS, title="Repositories",
           formatters={"updated_at": _format_time})


@repos_app.command("list")
def list_repositories(
    namespace: str = typer.Argument(help=NAMESPACE_HELP),
    json: bool = typer.Option(False, "--json", help="Output as JSON."),
    project: str = typer.Option("default", "--project", "-p", help="Project alias."),
) -> None:
    """List the repositories of a namespace."""
    client = get_client(project)
    data = client.get(_namespace_path(namespace)).get("data", {})
    output(data.get("repositories") or [], REPO_COLUMNS, title=f"Repositories in {data.get('name', namespace)}",
           as_json=json, formatters={"updated_at": _format_time})


@digests_app.command("list")
def list_digests(
    namespace: str = typer.Argument(help=NAMESPACE_HELP),
    repository: str = typer.Argument(help=REPOSITORY_HELP),
    untagged: bool = typer.Option(False, "--untagged", help="Only digests without tags."),
    full: bool = typer.Option(False, "--full", help="Show full digests."),
    json: bool = typer.Option(False, "--json", help="Output as JSON."),
    project: str = typer.Option("default", "--project", "-p", help="Project alias."),
) -> None:
    """List the digests of a repository, newest push first."""
    client = get_client(project)
    data = _list_digests(client, namespace, repository)
    if untagged:
        data = [a for a in data if not a.get("tags")]
    if json:
        print_json(data)
        return
    table = Table(title=f"{namespace}/{repository}")
    for key, header in DIGEST_COLUMNS:
        if key == "digest":
            # A full digest is never cut: the other columns wrap instead.
            table.add_column(header, no_wrap=True, min_width=71 if full else None)
        else:
            table.add_column(header)
    for a in data:
        table.add_row(
            str(a.get("digest", "")) if full else _short_digest(a.get("digest")),
            _format_tags(a.get("tags")),
            _format_platform(a),
            _format_size(a.get("size")),
            _format_time(a.get("push_time")),
            _format_time(a.get("pull_time")),
        )
    console.print(table)


@digests_app.command("get")
def get_digest(
    namespace: str = typer.Argument(help=NAMESPACE_HELP),
    repository: str = typer.Argument(help=REPOSITORY_HELP),
    reference: str = typer.Argument(help="Digest (full or a unique prefix) or tag."),
    json: bool = typer.Option(False, "--json", help="Output as JSON."),
    project: str = typer.Option("default", "--project", "-p", help="Project alias."),
) -> None:
    """Show a digest: tags, size, platforms and the image config."""
    client = get_client(project)
    ref = _resolve_reference(client, namespace, repository, reference)
    path = f"{_namespace_path(namespace)}/artifacts/{quote(ref, safe=':')}"
    data = client.get(path, params={"repository": repository}).get("data", {})
    if json:
        print_json(data)
        return

    table = Table(show_header=False, box=None)
    table.add_column("Field", style="bold")
    table.add_column("Value", overflow="fold")
    table.add_row("Digest", str(data.get("digest", "")))
    table.add_row("Image", str(data.get("image", "")))
    table.add_row("Tags", _format_tags(data.get("tags")))
    table.add_row("Type", str(data.get("type") or "-"))
    table.add_row("Media Type", str(data.get("media_type") or "-"))
    table.add_row("Size", _format_size(data.get("size")))
    table.add_row("Platform", _format_platform(data))
    table.add_row("Created", _format_time(data.get("created")))
    table.add_row("Pushed At", _format_time(data.get("push_time")))
    table.add_row("Pulled At", _format_time(data.get("pull_time")))
    if data.get("author"):
        table.add_row("Author", str(data["author"]))
    config = data.get("config") or {}
    for key, label in (("entrypoint", "Entrypoint"), ("cmd", "Cmd"), ("working_dir", "Workdir"), ("user", "User")):
        value = config.get(key)
        if value:
            table.add_row(label, " ".join(value) if isinstance(value, list) else str(value))
    if config.get("exposed_ports"):
        table.add_row("Ports", ", ".join(config["exposed_ports"]))
    for name, value in sorted((config.get("labels") or {}).items()):
        table.add_row(f"Label {name}", str(value))
    console.print(table)

    manifests = data.get("manifests") or []
    if manifests:
        console.print()
        output(manifests, [("digest", "Digest"), ("platform", "Platform")], title="Platform manifests")


@digests_app.command("delete")
def delete_digests(
    namespace: str = typer.Argument(help=NAMESPACE_HELP),
    repository: str = typer.Argument(help=REPOSITORY_HELP),
    references: list[str] = typer.Argument(None, help="Digests (full or a unique prefix) or tags.", show_default=False),
    untagged: bool = typer.Option(False, "--untagged", help="Delete every digest without tags."),
    force: bool = typer.Option(False, "--force", help="Skip confirmation."),
    project: str = typer.Option("default", "--project", "-p", help="Project alias."),
) -> None:
    """Delete digests. A digest is deleted with every tag pointing at it."""
    references = references or []
    if not references and not untagged:
        typer.echo("Error: pass digests to delete or --untagged.", err=True)
        raise typer.Exit(code=1)

    client = get_client(project)
    artifacts = _list_digests(client, namespace, repository)
    by_digest = {a["digest"]: a for a in artifacts}
    by_tag = {tag: a["digest"] for a in artifacts for tag in a.get("tags") or []}

    targets: list[str] = []
    for ref in references:
        if FULL_DIGEST.match(ref):
            digest = ref
        elif ref in by_tag:
            digest = by_tag[ref]
        elif DIGEST_PREFIX.match(ref) and len(matches := _match_prefix(artifacts, ref)) == 1:
            digest = matches[0]
        elif DIGEST_PREFIX.match(ref) and len(_match_prefix(artifacts, ref)) > 1:
            typer.echo(f"Error: '{ref}' matches several digests; give more characters.", err=True)
            raise typer.Exit(code=1)
        else:
            typer.echo(f"Error: no digest or tag '{ref}' in {namespace}/{repository}.", err=True)
            raise typer.Exit(code=1)
        if digest not in targets:
            targets.append(digest)
    if untagged:
        targets += [a["digest"] for a in artifacts if not a.get("tags") and a["digest"] not in targets]

    if not targets:
        typer.echo(f"No untagged digests in {namespace}/{repository}.")
        return

    if not force:
        typer.echo(f"About to delete {len(targets)} digest(s) from {namespace}/{repository}:")
        for digest in targets:
            tags = (by_digest.get(digest) or {}).get("tags") or []
            suffix = f"  (tags: {', '.join(tags)})" if tags else ""
            typer.echo(f"  - {digest}{suffix}")
        if not typer.confirm("Continue?", default=False):
            typer.echo("Aborted.", err=True)
            raise typer.Exit(code=1)

    query = urlencode({"repository": repository})
    for digest in targets:
        client.delete(f"{_namespace_path(namespace)}/artifacts/{quote(digest, safe=':')}?{query}")
        typer.echo(f"Deleted {digest}")
