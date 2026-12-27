"""Cross-platform client configurator for hachimic-voice-mcp (OpenAI Codex & DeepSeek DSH).

Zero third-party dependencies (Python 3 stdlib only).
Used by install.ps1 / install.sh / uninstall.ps1 / uninstall.sh and directly runnable via CLI:
  python3 scripts/configure_clients.py install --targets codex,dsh --python ... --mcp-script ...
  python3 scripts/configure_clients.py uninstall --targets codex,dsh
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

PACKAGE_VERSION = "0.4.0"
CODEX_SERVER_NAME = "hachimic-voice"
DSH_BUNDLE_NAME = "@local/hachimic-voice-mcp"
DSH_SERVER_NAME = "hachimic_voice"
DSH_SKILL_NAME = "hachimic-voice"

BEGIN_MARKER = "<!-- BEGIN hachimic-voice-mcp -->"
END_MARKER = "<!-- END hachimic-voice-mcp -->"

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _yaml_single_quote(value: str) -> str:
    """Safely format a literal string as a YAML single-quoted scalar (Windows-path safe)."""
    return "'" + value.replace("'", "''") + "'"


def _toml_basic_string(value: str) -> str:
    """Format a Python string as a valid TOML basic string (JSON string escaping matches TOML)."""
    return json.dumps(value, ensure_ascii=False)


def _strip_toml_comment(line: str) -> str:
    """Strip an unquoted trailing # comment from a TOML line."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#":
                return line[:idx]
    return line


def _parse_toml_table_header(line: str) -> list[str] | None:
    """Return dotted table path parts if line is a TOML [table] or [[array]] header, else None."""
    clean = _strip_toml_comment(line).strip()
    if not clean.startswith("[") or not clean.endswith("]"):
        return None
    if clean.startswith("[[") and clean.endswith("]]"):
        inner = clean[2:-2].strip()
    else:
        inner = clean[1:-1].strip()
    if not inner:
        return None

    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escaped = False
    for ch in inner:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if quote is not None:
            if quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            else:
                buf.append(ch)
        else:
            if ch in ('"', "'"):
                quote = ch
            elif ch == ".":
                parts.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
    parts.append("".join(buf).strip())
    return [p for p in parts if p]


def _is_codex_server_header(parts: list[str] | None, server_name: str) -> bool:
    if not parts or len(parts) < 2:
        return False
    return parts[0] == "mcp_servers" and parts[1] == server_name


def _strip_codex_server_sections(toml_text: str, server_name: str) -> str:
    """Remove [mcp_servers.<server_name>] and any subtables without altering other TOML content."""
    lines = toml_text.splitlines()
    out: list[str] = []
    skipping = False
    for line in lines:
        header = _parse_toml_table_header(line)
        if header is not None:
            if _is_codex_server_header(header, server_name):
                skipping = True
                continue
            skipping = False
        if not skipping:
            out.append(line)

    # Collapse excessive trailing blank lines while keeping tidy formatting
    while out and not out[-1].strip():
        out.pop()
    return ("\n".join(out) + "\n") if out else ""


def render_codex_server_block(
    server_name: str,
    command: str,
    args: list[str],
    env_map: dict[str, str],
) -> str:
    """Render a Codex config.toml [mcp_servers.<name>] + .env block."""
    if re.fullmatch(r"[A-Za-z0-9_-]+", server_name):
        key_expr = server_name
    else:
        key_expr = _toml_basic_string(server_name)

    args_expr = "[" + ", ".join(_toml_basic_string(a) for a in args) + "]"
    lines = [
        f"[mcp_servers.{key_expr}]",
        f"command = {_toml_basic_string(command)}",
        f"args = {args_expr}",
    ]
    if env_map:
        lines.append("")
        lines.append(f"[mcp_servers.{key_expr}.env]")
        for k, v in env_map.items():
            lines.append(f"{k} = {_toml_basic_string(str(v))}")
    return "\n".join(lines) + "\n"


def upsert_codex_toml(
    config_path: Path,
    server_name: str,
    command: str,
    args: list[str],
    env_map: dict[str, str],
) -> Path:
    """Safely upsert [mcp_servers.<name>] into Codex config.toml preserving all other config."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    existing = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
    base = _strip_codex_server_sections(existing, server_name)
    block = render_codex_server_block(server_name, command, args, env_map)
    new_text = (base.rstrip() + "\n\n" + block) if base.strip() else block

    if tomllib is not None:
        # Sanity-check our generated TOML when the existing file itself was valid TOML
        existing_valid = True
        if existing.strip():
            try:
                tomllib.loads(existing)
            except Exception:
                existing_valid = False
        if existing_valid:
            tomllib.loads(new_text)

    config_path.write_text(new_text, encoding="utf-8", newline="\n")
    return config_path


def remove_codex_toml(config_path: Path, server_name: str = CODEX_SERVER_NAME) -> bool:
    """Remove [mcp_servers.<name>] from Codex config.toml without touching other sections."""
    if not config_path.is_file():
        return False
    existing = config_path.read_text(encoding="utf-8")
    updated = _strip_codex_server_sections(existing, server_name)
    if updated == existing:
        return False
    config_path.write_text(updated, encoding="utf-8", newline="\n")
    return True


def upsert_marked_block(
    path: Path,
    body: str,
    begin_marker: str = BEGIN_MARKER,
    end_marker: str = END_MARKER,
) -> Path:
    """Idempotently insert or replace a marked Markdown block inside path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    wrapped = f"{begin_marker}\n{body.strip()}\n{end_marker}"
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""

    pattern = re.compile(
        re.escape(begin_marker) + r".*?" + re.escape(end_marker),
        flags=re.DOTALL,
    )
    if pattern.search(existing):
        new_text = pattern.sub(lambda _: wrapped, existing, count=1)
        if not new_text.endswith("\n"):
            new_text += "\n"
    elif existing.strip():
        new_text = existing.rstrip() + "\n\n" + wrapped + "\n"
    else:
        new_text = wrapped + "\n"

    path.write_text(new_text, encoding="utf-8", newline="\n")
    return path


def remove_marked_block(
    path: Path,
    begin_marker: str = BEGIN_MARKER,
    end_marker: str = END_MARKER,
) -> bool:
    """Remove only the marked Markdown block; delete the file only if nothing else remains."""
    if not path.is_file():
        return False
    existing = path.read_text(encoding="utf-8")
    pattern = re.compile(
        r"\n*" + re.escape(begin_marker) + r".*?" + re.escape(end_marker) + r"\n*",
        flags=re.DOTALL,
    )
    if not pattern.search(existing):
        return False

    cleaned = pattern.sub("\n\n", existing).strip()
    if not cleaned:
        path.unlink()
    else:
        path.write_text(cleaned + "\n", encoding="utf-8", newline="\n")
    return True


def resolve_codex_home(explicit: str = "") -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_home = os.getenv("CODEX_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".codex").resolve()


def resolve_dsh_home(explicit: str = "") -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_home = os.getenv("DSH_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".dsh").resolve()


def _load_template(repo_root: Path, rel_path: str, fallback: str) -> str:
    candidate = repo_root / rel_path
    if candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    return fallback


def install_codex(
    *,
    codex_home: Path,
    python_exe: str,
    mcp_script: str,
    env_map: dict[str, str],
    repo_root: Path = _REPO_ROOT,
    write_agents_md: bool = True,
) -> dict[str, Any]:
    config_path = upsert_codex_toml(
        codex_home / "config.toml",
        server_name=CODEX_SERVER_NAME,
        command=python_exe,
        args=["-u", "-X", "utf8", mcp_script],
        env_map=env_map,
    )
    agents_path: Path | None = None
    if write_agents_md:
        rule_text = _load_template(
            repo_root,
            "clients/codex/AGENTS.md",
            "# HachiMic Voice MCP\nUse hachimic_speak, hachimic_stop, and hachimic_status for real-time voice output.\n",
        )
        agents_path = upsert_marked_block(codex_home / "AGENTS.md", rule_text)
    return {
        "target": "codex",
        "config_toml": str(config_path),
        "agents_md": str(agents_path) if agents_path else None,
    }


def uninstall_codex(*, codex_home: Path) -> dict[str, Any]:
    removed_toml = remove_codex_toml(codex_home / "config.toml", server_name=CODEX_SERVER_NAME)
    removed_agents = remove_marked_block(codex_home / "AGENTS.md")
    return {
        "target": "codex",
        "removed_config_entry": removed_toml,
        "removed_agents_block": removed_agents,
    }


def generate_dsh_bundle(
    *,
    bundle_dir: Path,
    python_exe: str,
    mcp_script: str,
    env_map: dict[str, str],
    repo_root: Path = _REPO_ROOT,
    version: str = PACKAGE_VERSION,
) -> Path:
    """Create a spec-compliant DeepSeek DSH configuration-only MCP bundle directory."""
    bundle_dir.mkdir(parents=True, exist_ok=True)
    locale_dir = bundle_dir / "locale"
    locale_dir.mkdir(parents=True, exist_ok=True)

    pkg = {
        "name": DSH_BUNDLE_NAME,
        "version": version,
        "private": True,
        "type": "module",
        "exports": {
            "./locale/*.json": "./locale/*.json",
            "./icon": "./icon.svg",
        },
        "files": ["cordis.patch.yml", "locale/*.json", "README.md", "icon.svg"],
        "dsh": {
            "bundle": {
                "patch": "./cordis.patch.yml",
            }
        },
    }
    (bundle_dir / "package.json").write_text(
        json.dumps(pkg, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    locale_en = {
        "meta": {
            "title": "HachiMic streaming voice",
            "description": (
                "Connects the zero-dependency hachimic-voice stdio MCP server for real-time "
                "streaming TTS via local HachiMic, OpenAI-compatible APIs, or OS speech."
            ),
        }
    }
    locale_zh = {
        "meta": {
            "title": "HachiMic 实时语音播报",
            "description": (
                "接入零依赖 hachimic-voice Stdio MCP 服务，支持本地 HachiMic 离线克隆、"
                "OpenAI 兼容流式 TTS 与系统内置语音三后端自动路由与 FIFO 防叠音播报。"
            ),
        }
    }
    (locale_dir / "en.json").write_text(
        json.dumps(locale_en, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (locale_dir / "zh.json").write_text(
        json.dumps(locale_zh, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    logo_src = repo_root / "assets" / "logo.svg"
    if logo_src.is_file():
        shutil.copyfile(logo_src, bundle_dir / "icon.svg")

    env_lines = [f"          {k}: {_yaml_single_quote(str(v))}" for k, v in env_map.items()]
    needs_openai_key = (
        env_map.get("TTS_BACKEND") == "openai"
        or bool(env_map.get("TTS_OPENAI_BASE_URL"))
    )
    if needs_openai_key and "TTS_OPENAI_API_KEY" not in env_map:
        env_lines.append(
            "          TTS_OPENAI_API_KEY: !!js process.env.TTS_OPENAI_API_KEY || process.env.OPENAI_API_KEY || ''"
        )

    patch_lines = [
        "- insert:",
        "    - id: mcp-hachimic-voice",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        f"        serverName: {DSH_SERVER_NAME}",
        "        transport: stdio",
        f"        command: {_yaml_single_quote(python_exe)}",
        "        args:",
        "          - '-u'",
        "          - '-X'",
        "          - 'utf8'",
        f"          - {_yaml_single_quote(mcp_script)}",
        "        env:",
        *env_lines,
        "        failOnStartupError: false",
    ]
    (bundle_dir / "cordis.patch.yml").write_text(
        "\n".join(patch_lines) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    detail_md = (
        "# HachiMic Voice MCP Bundle for DeepSeek DSH\n\n"
        "Provides three non-blocking streaming TTS tools under namespace `hachimic_voice`:\n\n"
        "- `mcp__hachimic_voice__hachimic_speak`: Queue natural speech (~5 ms return, FIFO non-overlapping, styles: `explain` / `roast` / `gentle` / `default`).\n"
        "- `mcp__hachimic_voice__hachimic_stop`: Immediately interrupt active speech and clear pending queue.\n"
        "- `mcp__hachimic_voice__hachimic_status`: Inspect active backend (`hachimic`, `openai`, `system`), voices, and latency.\n\n"
        "Repository: https://github.com/HypnoSOMNUS/hachimic-voice-mcp\n"
    )
    (bundle_dir / "README.md").write_text(detail_md, encoding="utf-8", newline="\n")
    return bundle_dir


def _find_dsh_cli() -> str | None:
    if os.name == "nt":
        return shutil.which("dsh.cmd") or shutil.which("dsh")
    return shutil.which("dsh")


def install_dsh(
    *,
    dsh_home: Path,
    bundle_dir: Path,
    python_exe: str,
    mcp_script: str,
    env_map: dict[str, str],
    repo_root: Path = _REPO_ROOT,
    write_agents_md: bool = True,
    write_skill: bool = True,
    profiles: list[str] | None = None,
) -> dict[str, Any]:
    created_bundle = generate_dsh_bundle(
        bundle_dir=bundle_dir,
        python_exe=python_exe,
        mcp_script=mcp_script,
        env_map=env_map,
        repo_root=repo_root,
    )

    agents_path: Path | None = None
    if write_agents_md:
        rule_text = _load_template(
            repo_root,
            "clients/dsh/AGENTS.md",
            "# HachiMic Voice MCP (DSH)\nUse mcp__hachimic_voice__hachimic_speak, hachimic_stop, and hachimic_status.\n",
        )
        agents_path = upsert_marked_block(dsh_home / "AGENTS.md", rule_text)

    skill_path: Path | None = None
    if write_skill:
        skill_text = _load_template(
            repo_root,
            "clients/dsh/SKILL.md",
            "---\nname: hachimic-voice\ndescription: Control hachimic_voice streaming TTS tools.\n---\n",
        )
        skill_dir = dsh_home / "skills" / DSH_SKILL_NAME
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_path = skill_dir / "SKILL.md"
        skill_path.write_text(skill_text.rstrip() + "\n", encoding="utf-8", newline="\n")

    profile_results: dict[str, str] = {}
    if profiles:
        dsh_bin = _find_dsh_cli()
        for prof in profiles:
            p = prof.strip()
            if not p:
                continue
            if p.lower() == "desktop":
                profile_results[p] = "ui_required: open DSH Desktop -> Plugins -> Add plugin -> select bundle_dir"
                continue
            if not dsh_bin:
                profile_results[p] = "skipped: dsh CLI not found on PATH"
                continue
            res = subprocess.run(
                [dsh_bin, "plugin", "--profile", p, "add", str(created_bundle)],
                capture_output=True,
                text=True,
                check=False,
            )
            profile_results[p] = "installed" if res.returncode == 0 else f"failed({res.returncode}): {(res.stderr or res.stdout).strip()[:200]}"

    return {
        "target": "dsh",
        "bundle_dir": str(created_bundle),
        "patch_file": str(created_bundle / "cordis.patch.yml"),
        "agents_md": str(agents_path) if agents_path else None,
        "skill_md": str(skill_path) if skill_path else None,
        "profiles": profile_results,
    }


def uninstall_dsh(
    *,
    dsh_home: Path,
    bundle_dir: Path | None = None,
    profiles: list[str] | None = None,
) -> dict[str, Any]:
    removed_agents = remove_marked_block(dsh_home / "AGENTS.md")
    skill_dir = dsh_home / "skills" / DSH_SKILL_NAME
    removed_skill = False
    if skill_dir.exists():
        shutil.rmtree(skill_dir)
        removed_skill = True

    profile_results: dict[str, str] = {}
    if profiles:
        dsh_bin = _find_dsh_cli()
        for prof in profiles:
            p = prof.strip()
            if not p:
                continue
            if p.lower() == "desktop":
                profile_results[p] = "ui_required: remove @local/hachimic-voice-mcp in DSH Desktop -> Plugins"
                continue
            if not dsh_bin:
                profile_results[p] = "skipped: dsh CLI not found on PATH"
                continue
            res = subprocess.run(
                [dsh_bin, "plugin", "--profile", p, "remove", DSH_BUNDLE_NAME],
                capture_output=True,
                text=True,
                check=False,
            )
            profile_results[p] = "removed" if res.returncode == 0 else f"skipped({res.returncode})"

    removed_bundle = False
    if bundle_dir and bundle_dir.exists():
        shutil.rmtree(bundle_dir)
        removed_bundle = True

    return {
        "target": "dsh",
        "removed_agents_block": removed_agents,
        "removed_skill": removed_skill,
        "removed_bundle_dir": removed_bundle,
        "profiles": profile_results,
    }


def _parse_targets(raw: str) -> list[str]:
    items = [t.strip().lower() for t in raw.split(",") if t.strip()]
    expanded: list[str] = []
    for item in items:
        if item == "all":
            for t in ("antigravity", "codex", "dsh"):
                if t not in expanded:
                    expanded.append(t)
        elif item in ("antigravity", "codex", "dsh"):
            if item not in expanded:
                expanded.append(item)
        else:
            raise ValueError(f"Unsupported target: {item!r} (expected antigravity, codex, dsh, or all)")
    return expanded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Configure hachimic-voice-mcp for OpenAI Codex (App/IDE/CLI) and DeepSeek DSH.")
    sub = parser.add_subparsers(dest="action", required=True)

    p_inst = sub.add_parser("install", help="Configure selected clients.")
    p_inst.add_argument("--targets", required=True, help="Comma-separated: codex,dsh,all")
    p_inst.add_argument("--python", required=True, help="Absolute path to Python 3 executable")
    p_inst.add_argument("--mcp-script", required=True, help="Absolute path to scripts/hachimic_mcp.py")
    p_inst.add_argument("--runtime-dir", required=True, help="Installed runtime directory")
    p_inst.add_argument("--env-json", default="{}", help="JSON object of MCP server env vars")
    p_inst.add_argument("--env-b64", default="", help="Base64-encoded UTF-8 JSON object of MCP server env vars (shell-safe)")
    p_inst.add_argument("--repo-root", default=str(_REPO_ROOT), help="Repository root containing templates")
    p_inst.add_argument("--codex-home", default="", help="Override CODEX_HOME (default ~/.codex)")
    p_inst.add_argument("--dsh-home", default="", help="Override DSH_HOME (default ~/.dsh)")
    p_inst.add_argument("--dsh-profiles", default="", help="Optional comma-separated DSH CLI profiles (e.g. web,headless)")
    p_inst.add_argument("--no-agents-md", action="store_true", help="Skip adding auto-speak rules to AGENTS.md")
    p_inst.add_argument("--no-dsh-skill", action="store_true", help="Skip installing DSH hachimic-voice skill")

    p_un = sub.add_parser("uninstall", help="Cleanly remove client configurations.")
    p_un.add_argument("--targets", required=True, help="Comma-separated: codex,dsh,all")
    p_un.add_argument("--runtime-dir", default="", help="Installed runtime directory (for removing dsh-bundle)")
    p_un.add_argument("--codex-home", default="", help="Override CODEX_HOME (default ~/.codex)")
    p_un.add_argument("--dsh-home", default="", help="Override DSH_HOME (default ~/.dsh)")
    p_un.add_argument("--dsh-profiles", default="", help="Optional comma-separated DSH CLI profiles to uninstall bundle from")

    args = parser.parse_args(argv)
    targets = _parse_targets(args.targets)
    results: list[dict[str, Any]] = []

    if args.action == "install":
        if args.env_b64:
            env_map = json.loads(base64.b64decode(args.env_b64).decode("utf-8"))
        else:
            env_map = json.loads(args.env_json)
        repo_root = Path(args.repo_root).resolve()
        runtime_dir = Path(args.runtime_dir).resolve()
        if "codex" in targets:
            results.append(
                install_codex(
                    codex_home=resolve_codex_home(args.codex_home),
                    python_exe=args.python,
                    mcp_script=args.mcp_script,
                    env_map=env_map,
                    repo_root=repo_root,
                    write_agents_md=not args.no_agents_md,
                )
            )
        if "dsh" in targets:
            profs = [p.strip() for p in args.dsh_profiles.split(",") if p.strip()]
            results.append(
                install_dsh(
                    dsh_home=resolve_dsh_home(args.dsh_home),
                    bundle_dir=runtime_dir / "dsh-bundle",
                    python_exe=args.python,
                    mcp_script=args.mcp_script,
                    env_map=env_map,
                    repo_root=repo_root,
                    write_agents_md=not args.no_agents_md,
                    write_skill=not args.no_dsh_skill,
                    profiles=profs,
                )
            )
    else:
        runtime_dir = Path(args.runtime_dir).resolve() if args.runtime_dir else None
        if "codex" in targets:
            results.append(uninstall_codex(codex_home=resolve_codex_home(args.codex_home)))
        if "dsh" in targets:
            profs = [p.strip() for p in args.dsh_profiles.split(",") if p.strip()]
            results.append(
                uninstall_dsh(
                    dsh_home=resolve_dsh_home(args.dsh_home),
                    bundle_dir=(runtime_dir / "dsh-bundle") if runtime_dir else None,
                    profiles=profs,
                )
            )

    print(json.dumps({"ok": True, "results": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
