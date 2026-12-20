"""Interactive CLI control surface; local commands never become model messages."""
from __future__ import annotations

import json
import shlex
import signal
import sys
import threading
from contextlib import contextmanager, suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any

from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.model_command import handle_model_command, parse_model_command
from llm_loop.introspection.task_store import TaskStore
from llm_loop.runtime.cli_admission import (
    CliDeploymentAdmissionError,
    cli_mutation_lease,
    cli_state_admission,
    engine_cli_binding,
)
from llm_loop.runtime.cli_reentry import (
    load_cli_draft,
    prepare_cli_reentry,
    retire_cli_draft,
    save_cli_draft,
)
from llm_loop.terminal.approval import ApprovalBridge
from llm_loop.terminal.capabilities import (
    capability_summary,
    detect_capabilities,
    hyperlink,
)
from llm_loop.terminal.chrome import print_welcome
from llm_loop.terminal.editor import KEY_HELP, Composer, palette_text
from llm_loop.terminal.execution import run_turn
from llm_loop.terminal.markdown import render_markdown
from llm_loop.terminal.presentation import Presenter, safe_text
from llm_loop.terminal.records import (
    copy_answer,
    export_record,
    message_detail,
    stored_diff,
    transcript,
)
from llm_loop.terminal.settings import load_ui, save_ui, validate_ui
from llm_loop.terminal.status import collect_status


@contextmanager
def _preinput_signal_guard(composer: Composer):
    """Own terminal signals until the next-turn prompt has actually closed."""
    interrupted = threading.Event()
    terminated = threading.Event()
    if threading.current_thread() is not threading.main_thread():
        yield interrupted, terminated
        return

    previous_int = signal.getsignal(signal.SIGINT)
    previous_term = signal.getsignal(signal.SIGTERM)

    def on_interrupt(_signum, _frame):
        interrupted.set()
        with suppress(Exception):
            composer.request_abort_preinput()

    def on_terminate(_signum, _frame):
        terminated.set()
        with suppress(Exception):
            composer.request_abort_preinput()

    signal.signal(signal.SIGINT, on_interrupt)
    signal.signal(signal.SIGTERM, on_terminate)
    try:
        yield interrupted, terminated
    finally:
        signal.signal(signal.SIGINT, previous_int)
        signal.signal(signal.SIGTERM, previous_term)


def _queued_or_draft(queued_text: str | None, draft: str) -> str:
    """A queued refused message wins over the editor draft; only a missing queue falls back."""
    return draft if queued_text is None else queued_text


def _default_model_label(engine: Any) -> str:
    getter = getattr(engine, "_default_model_label", None)
    if callable(getter):
        try:
            return str(getter() or "")
        except Exception:  # noqa: BLE001 - display fallback only
            return ""
    return ""


def _session_model_label(engine: Any, session: Any) -> str:
    override = getattr(session, "model_override", None)
    if override:
        return str(override)
    try:
        messages = session.to_dict().get("messages", [])
    except Exception:  # noqa: BLE001 - display fallback only
        messages = []
    for message in reversed(messages):
        if (isinstance(message, dict) and message.get("role") == "assistant"
                and message.get("model_used")):
            return str(message["model_used"])
    return _default_model_label(engine)


def _welcome_model(engine: Any, sid: str) -> str:
    try:
        return _session_model_label(engine, engine.session.load(sid))
    except Exception:  # noqa: BLE001 - welcome must never block the shell
        return _default_model_label(engine)


def _session_tool_detail(engine: Any, sid: str, tool_call_id: str) -> str | None:
    """Exact persisted tool-message content for a display block; never fabricated."""
    if not tool_call_id:
        return None
    try:
        raw = engine.session.load(sid).to_dict()
    except Exception:  # noqa: BLE001 - display lookup must not break the run
        return None
    messages = raw.get("messages", []) if isinstance(raw, dict) else []
    for message in reversed(messages):
        if (isinstance(message, dict) and message.get("role") == "tool"
                and message.get("tool_call_id") == tool_call_id
                and isinstance(message.get("content"), str)):
            return message["content"] or None
    return None


def _turn_presenter(engine: Any, sid: str, composer: Composer) -> Presenter:
    """Build the per-turn text presenter with this session's display block log."""
    return Presenter(
        plain=composer.ui.plain, width=composer.ui.width,
        phase_hook=composer.note_run_phase,
        blocks=composer.blocks_for(sid),
        detail_source=lambda call_id: _session_tool_detail(engine, sid, call_id),
    )


def _bind_engine(engine: Any, composer: Composer) -> None:
    """Attach read-only session/status sources without changing session state."""
    composer.record_source = lambda session_id: engine.session.load(session_id).to_dict()
    composer.status_source = lambda: collect_status(engine, composer.workspace)


def status_text(engine: Any, session: Any, composer: Composer) -> str:
    try:
        raw = session.to_dict()
        count = len(raw.get("messages", [])) if isinstance(raw, dict) else 0
    except Exception:  # noqa: BLE001 - explicit command reports what is known
        count = 0
    facts = collect_status(engine, composer.workspace)
    caps = detect_capabilities(isatty=sys.stdout.isatty())
    try:
        workspace_ref = hyperlink(str(composer.workspace), composer.workspace.as_uri(), caps)
    except ValueError:
        workspace_ref = str(composer.workspace)
    lines = [
        "LFL CLI status",
        f"  session    {session.session_id}",
        f"  model      {_session_model_label(engine, session) or 'unreported'}",
        f"  workspace  {workspace_ref}",
        f"  git        {facts['branch'] or 'not a git worktree'}",
        f"  context    {facts['context']}",
        f"  permission {facts['perm']}",
        f"  terminal   {capability_summary(caps)}",
        f"  theme      {composer.ui.theme}",
        f"  input      {'multiline' if composer.ui.multiline else 'single-line'}",
        f"  messages   {count}",
    ]
    return "\n".join(lines)


def interactive_session(engine: Any, sid: str) -> int:
    try:
        ui = load_ui()
    except (OSError, ValueError, TypeError) as exc:
        print(f"[display settings] {safe_text(exc)}; using defaults.", file=sys.stderr)
        ui = validate_ui({})
    ui.plain = ui.plain or getattr(engine, "_cli_plain", False) or not sys.stdout.isatty()
    if getattr(engine, "_cli_theme", None):
        ui.theme = engine._cli_theme
    composer = Composer(ui, Path(getattr(engine, "_cli_workspace", Path.cwd())))
    _bind_engine(engine, composer)
    binding = engine_cli_binding(engine)
    resume_path = getattr(engine, "_cli_resume_draft_path", None)
    recovered_sid = sid
    if binding is not None and isinstance(resume_path, str) and resume_path:
        try:
            composer.draft, composer.stashed = load_cli_draft(binding.data_dir, resume_path, sid)
        except (OSError, ValueError, TypeError) as exc:
            print(safe_text(f"[draft recovery] {type(exc).__name__}: {exc}"), file=sys.stderr)
            return 75
        print("[draft restored] Edit or explicitly submit; the previous Run is not replayed.")
    approval = getattr(engine, "_cli_approval_bridge", None)
    if approval is None:
        approval = ApprovalBridge()
        engine.registry.set_approval_callback(approval)
    print_welcome(ui, session_id=sid, model=_welcome_model(engine, sid), workspace=composer.workspace)
    detector = getattr(engine, "loop_signal_detector", None)
    if detector is not None:
        detector.popup_pending_review = True
    queued_text: str | None = None
    def retire_recovered() -> None:
        nonlocal resume_path
        if binding is None or not isinstance(resume_path, str) or sid != recovered_sid:
            return
        try:
            retire_cli_draft(binding.data_dir, resume_path, recovered_sid)
            resume_path = None
        except (OSError, ValueError, TypeError) as exc:
            print(safe_text(f"[draft cleanup deferred] {type(exc).__name__}: {exc}"), file=sys.stderr)

    def request_reentry(text: str) -> bool:
        try:
            # A refused message, current editor draft and stashed draft may all
            # be different. Keep the third slot separately, never silently drop it.
            if binding is not None and composer.draft and composer.stashed and composer.draft not in (text, composer.stashed):
                extra = save_cli_draft(binding.data_dir, sid, composer.draft, "")
                print(f"[additional draft retained] {extra}", file=sys.stderr)
            saved = prepare_cli_reentry(engine, sid, text, composer.stashed or (composer.draft if composer.draft != text else ""))
            if saved:
                retire_recovered()
            return saved
        except (OSError, ValueError, TypeError) as exc:
            composer.draft = text
            print(safe_text(f"[draft retained in this shell] {type(exc).__name__}: {exc}"), file=sys.stderr)
            return False

    try:
        while True:
            try:
                with cli_state_admission(binding):
                    pass
            except CliDeploymentAdmissionError:
                if request_reentry(_queued_or_draft(queued_text, composer.draft)):
                    return 75
                # Save failure: remain in composer, never auto-submit a queued draft.
                queued_text = None
            else:
                try:
                    with cli_mutation_lease(binding):
                        _pending_review(engine, detector)
                except CliDeploymentAdmissionError:
                    if request_reentry(_queued_or_draft(queued_text, composer.draft)):
                        return 75
                    queued_text = None
            session = engine.session.load(sid)
            if queued_text is None:
                try:
                    text = composer.read(sid, session.model_override or _default_model_label(engine))
                except EOFError:
                    return 0
                except KeyboardInterrupt:
                    print("Use Ctrl+D on an empty composer or /exit.")
                    continue
            else:
                # A queued draft is promoted to a user message only after run_turn settled.
                text, queued_text = queued_text, None
            if not text.strip():
                continue
            control = text.strip()
            if control.lower() in {"exit", "quit", "退出", "/exit"}:
                return 0
            if control.lower() in {"/new", "/clear"}:
                try:
                    with cli_state_admission(binding):
                        sid = engine.session.create(model_override=session.model_override)
                except CliDeploymentAdmissionError:
                    if request_reentry(text):
                        return 75
                    continue
                print(f"[new session] {sid}; previous history retained")
                continue
            if control.startswith("/resume "):
                target = control.removeprefix("/resume ").strip()
                if engine.session.exists(target):
                    sid = target
                else:
                    print("[session not found] No replacement session was created.")
                continue
            if _local_command(engine, session, control, composer):
                continue
            context = getattr(engine, "correction_ctx", None)
            if context is not None:
                is_model, model_arg = parse_model_command(text)
                try:
                    with cli_state_admission(binding if is_model and model_arg else None):
                        reply = handle_model_command(text, context, session, engine.session, audit=None)
                except CliDeploymentAdmissionError:
                    if request_reentry(text):
                        return 75
                    continue
                if reply is not None:
                    print(safe_text(reply.reply))
                    continue
            if text.startswith("/"):
                print("[unknown command] Use /palette; use a regular message for model input.")
                continue
            preinput = composer if composer.supports_preinput else None
            view = _turn_presenter(engine, sid, composer)
            view.activity_hook = lambda sid=sid: composer.note_stream_update(sid)
            if preinput is None:
                # Keep the legacy call shape for plain/non-TTY sessions and injected adapters.
                run_exit = run_turn(engine, sid, text, view, approval, interactive=True)
            else:
                with _preinput_signal_guard(composer) as (draft_interrupted, draft_terminated):
                    # model is display-only: it labels the next-turn draft toolbar
                    # (forwarded to preinput.start_preinput only; never selects a model).
                    run_exit = run_turn(
                        engine, sid, text, view, approval,
                        interactive=True, preinput=preinput, model=session.model_override or _default_model_label(engine),
                    )
                    if run_exit == 143:
                        return run_exit
                    if run_exit == 75:
                        if not composer.abort_preinput():
                            if request_reentry(text):
                                print(f"[upgrade deferred] Draft retained: {engine._cli_reentry.draft_path}", file=sys.stderr)
                                engine._cli_reentry = None
                            print("[upgrade deferred] Draft input has not closed; no automatic reentry.", file=sys.stderr)
                            return 75
                        if request_reentry(text):
                            return 75
                        continue
                    composer.mark_preinput_run_settled()
                    draft_eof = False
                    try:
                        queued_text = composer.finish_preinput()
                    except EOFError:
                        queued_text, draft_eof = None, True
                    except Exception as exc:  # noqa: BLE001 - current run is already settled
                        print(
                            f"[next-turn draft] {type(exc).__name__}: {safe_text(exc)}; "
                            "the current run remains settled.",
                            file=sys.stderr,
                        )
                        queued_text = None
                    if draft_terminated.is_set():
                        return 143
                    if draft_interrupted.is_set():
                        queued_text = None
                    if draft_eof:
                        return 0
                    if queued_text is not None and not queued_text.strip():
                        queued_text = None
            if run_exit == 143:
                return run_exit
            if run_exit == 75:
                if request_reentry(text):
                    return 75
                continue
            if run_exit == 0 and not composer.draft and not composer.stashed:
                retire_recovered()
    finally:
        approval.close()


def _pending_review(engine: Any, detector: Any) -> None:
    if detector is None:
        return
    try:
        store = getattr(getattr(engine, "correction_ctx", None), "evolution_store", None)
        detector.check_pending_review(store)
    except Exception as exc:  # noqa: BLE001 - preserve existing explicit maintenance feedback
        print(safe_text(f"[pending review unavailable] {type(exc).__name__}: {exc}"), file=sys.stderr)


def _local_command(engine: Any, session: Any, text: str, composer: Composer) -> bool:
    if not text.startswith("/"):
        return False
    try:
        parts = shlex.split(text)
        name, args = parts[0], parts[1:]
        return _dispatch_local(engine, session, name, args, composer)
    except (ValueError, OSError, IndexError) as exc:
        print(safe_text(f"[command error] {type(exc).__name__}: {exc}"), file=sys.stderr)
        return True


def _dispatch_local(engine: Any, session: Any, name: str, args: list[str], composer: Composer) -> bool:
    if name == "/help":
        print(palette_text())
    elif name == "/status":
        print(safe_text(status_text(engine, session, composer)))
    elif name in {"/palette", "/commands"}:
        selected = composer.select_command()
        if selected and not composer.draft:
            composer.draft = selected + " "
            print(f"Selected {selected}; edit and explicitly submit to run the local action.")
        elif selected:
            print(f"Selected {selected}; preserved your existing draft. "
                  f"Use {selected} after sending or stashing it.")
        else:
            # Plain/SSH/dumb terminals retain full keyboard-discoverable text fallback.
            print(palette_text())
    elif name == "/keys":
        print(KEY_HELP)
        print("User overrides: " + json.dumps(composer.ui.keybindings, ensure_ascii=False))
    elif name == "/keymap":
        from llm_loop.terminal.settings import keymap_report
        print(keymap_report(composer.ui))
    elif name == "/input":
        if args not in (["single"], ["multiline"]):
            raise ValueError("/input single|multiline")
        composer.ui.multiline = args == ["multiline"]
        print(f"Input mode: {args[0]}")
    elif name == "/theme":
        theme = composer.saved_theme if args == ["cancel"] else args[0]
        composer.ui = validate_ui(asdict(composer.ui) | {"theme": theme})
        print(f"Theme preview: {composer.ui.theme}; /settings save persists it.")
    elif name == "/settings":
        if args == ["save"]:
            save_ui(composer.ui)
            composer.saved_theme = composer.ui.theme
            print("Saved user display preferences.")
        elif args == ["reset"]:
            composer.ui = validate_ui({})
            composer.sessions.clear()
            print("Display defaults restored for this shell; /settings save persists them.")
        elif args[:1] == ["bind"] and len(args) >= 2:
            bindings = composer.ui.keybindings | {args[1]: args[2:]}
            composer.ui = validate_ui(asdict(composer.ui) | {"keybindings": bindings})
            composer.sessions.clear()
            print("Binding preview applied; /settings save persists it."
                  if args[2:] else "Action disabled in this shell; /settings save persists it.")
        elif len(args) == 2 and args[0] == "unbind":
            bindings = composer.ui.keybindings | {args[1]: []}
            composer.ui = validate_ui(asdict(composer.ui) | {"keybindings": bindings})
            composer.sessions.clear()
            print("Action disabled in this shell; /settings save persists it.")
        elif args == ["keymap-reset"]:
            composer.ui = validate_ui(asdict(composer.ui) | {"keybindings": {}})
            composer.sessions.clear()
            print("Default keybindings restored; /settings save persists them.")
        else:
            print(json.dumps(asdict(composer.ui), ensure_ascii=False, indent=2))
    elif name in {"/transcript", "/raw", "/details", "/diff", "/copy", "/export"}:
        _record_command(session.to_dict(), name, args)
    elif name == "/expand":
        composer.expand_blocks(session.session_id, args)
    elif name in {"/browse", "/fullscreen"}:
        # Existing CLI tests can dispatch with a fake session and no Engine.
        # The real interactive shell always attaches a read-only session source.
        if composer.record_source is None:
            composer.record_source = lambda _sid: session.to_dict()
        print(safe_text(composer.show_records(
            session.session_id, args if name == "/browse" else ["full"
        ])))
    elif name == "/sessions":
        for row in engine.session.list_sessions():
            print(safe_text(f"{row.session_id}  {row.title}  {row.message_count} messages"))
    elif name == "/tasks":
        print(safe_text(json.dumps(task_snapshot(engine, session.session_id), ensure_ascii=False, indent=2)))
    elif name == "/draft":
        composer.swap_draft()
        print("Draft restored/stashed locally.")
    elif name == "/history":
        history = composer.history.get(session.session_id)
        print(safe_text("\n".join(history.get_strings()) if history else "No input history in this shell."))
    elif name == "/editor":
        composer.external_edit()
    elif name == "/render":
        answer = next((message.content for message in reversed(session.messages)
                       if message.role == "assistant"), "")
        render_markdown(answer, composer.ui.width, composer.ui.plain)
    elif name == "/redraw":
        pass  # prompt_toolkit redraws the next composer; transcript remains terminal-owned
    elif name == "/stop":
        print("No CLI-owned run is active at the composer. During a run use Ctrl+C.")
    else:
        return False
    return True


def _record_command(raw: dict, name: str, args: list[str]) -> None:
    if name == "/raw":
        print(safe_text(json.dumps(raw, ensure_ascii=False, indent=2)))
    elif name == "/transcript":
        print(safe_text(transcript(raw)))
    elif name in {"/details", "/diff"}:
        # A diff is stored content, never a reconstructed/guessed patch.
        index = int(args[0]) if args else None
        print(safe_text(stored_diff(raw, index) if name == "/diff" else message_detail(raw, index)))
    elif name == "/copy":
        copy_answer(raw)
    elif name == "/export":
        if len(args) != 2 or args[0] not in {"json", "markdown"}:
            raise ValueError("/export json|markdown NEW_FILE")
        export_record(raw, Path(args[1]).expanduser(), args[0])
        print("Exported exact stored content to a new file.")


def task_snapshot(engine: Any, sid: str) -> dict:
    audit = getattr(getattr(engine, "settings", None), "audit_dir", None)
    report = {"session_id": sid, "goal": None, "tasks": [], "children": None}
    if audit is not None and Path(audit).is_dir():
        goal = GoalStore(audit).get(prefer_session_id=sid, strict_session=True)
        report["goal"] = goal
        if goal is not None and (Path(audit) / "tasks").is_dir():
            goal_id = goal.get("id") if isinstance(goal, dict) else None
            if isinstance(goal_id, str) and goal_id.strip():
                report["tasks"] = [
                    asdict(task) for task in TaskStore(audit).list_for_goal(goal_id)
                ]
            else:
                report["tasks_error"] = "Goal record has no valid id"
    runner = getattr(engine, "subagent_runner", None)
    if runner is not None:
        ok, detail, view = runner.topology_lease_view(parent_id=sid)
        report["children"] = view if ok else {"unavailable": detail}
    return report
