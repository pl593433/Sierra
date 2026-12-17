"""Bounded dependency execution, dynamic planning, pause/resume, and bounded replanning."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, Future, wait
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
import json
import os
import re
from threading import Event as StopSignal, RLock, Thread

from core import agent_tools, runtime_metrics
from core.agent_checkpoints import AgentJournal
from core.background_tasks import ACTIVE, TaskCancelled, TaskIncomplete, checkpoint
from core.runtime_events import CancellationToken, Event, EventKind

_STEP = re.compile(r"[a-z][a-z0-9_-]{0,23}")
_COMMAND = re.compile(r"^/agents(?:\s|$)", re.I)
_MAX_STEPS = 8
_WORKERS = 2
_DEADLINE = 125
_MAX_REPLANS = 2
_HELP = (
    "/agents research public <topic>\n"
    "/agents plan [public] <goal>\n"
    "/agents run [public] <JSON step array>\n"
    "/agents status <run ID> · /agents result <run ID>\n"
    "/agents pause <run ID> · /agents resume [public] <run ID> · /agents cancel <run ID>\n"
    "/agents list · /agents events [run ID] · /agents capabilities\n\n"
    "Step fields: id, role, argument (when required), depends_on (optional).\n"
    "Roles: " + ", ".join(agent_tools.ROLES.keys()) + "."
)


@dataclass(frozen=True, slots=True)
class Step:
    identifier: str
    role: str
    argument: str
    dependencies: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Finding:
    identifier: str
    role: str
    public: bool
    text: str


def matches(text):
    return _COMMAND.match(text.strip()) is not None


def validate_plan(raw, *, public):
    if not isinstance(raw, list) or not 1 <= len(raw) <= _MAX_STEPS:
        raise ValueError("Supply one to eight agent steps.")
    steps = {}
    operations = set()
    for item in raw:
        if (not isinstance(item, dict) or set(item) - {"id", "role", "argument", "depends_on"}
                or not isinstance(identifier := item.get("id"), str) or not _STEP.fullmatch(identifier)
                or identifier in steps):
            raise ValueError("Each agent step needs a unique lowercase ID and only supported fields.")
        role = item.get("role")
        argument = item.get("argument", "")
        depends = item.get("depends_on", [])
        if (not isinstance(role, str) or role not in agent_tools.ROLES or not isinstance(argument, str)
                or not isinstance(depends, list) or len(depends) > _MAX_STEPS
                or any(not isinstance(dep, str) or not _STEP.fullmatch(dep) for dep in depends)
                or len(set(depends)) != len(depends)):
            raise ValueError("Invalid agent role, argument or dependency list.")
        argument = argument.strip()
        if len(argument) > 300 or bool(argument) != agent_tools.ROLES[role].argument:
            raise ValueError(f"Invalid argument for the {role} role.")
        if role in {"collect", "synthesize", "verify_sources", "verifier"} and not depends:
            raise ValueError("Aggregation needs explicit dependencies.")
        key = (role, argument.casefold(), frozenset(depends))
        if key in operations:
            raise ValueError("An agent plan cannot repeat an identical operation.")
        operations.add(key)
        step = Step(identifier, role, argument, tuple(depends))
        agent_tools.authorize(step, public=public)
        steps[identifier] = step
    if any(set(step.dependencies) - steps.keys() for step in steps.values()):
        raise ValueError("An agent step references an unknown dependency.")
    try:
        order = tuple(TopologicalSorter({key: step.dependencies for key, step in steps.items()}).static_order())
    except CycleError as exc:
        raise ValueError("An agent plan cannot contain a dependency cycle.") from exc

    public_steps = set()
    for identifier in order:
        step = steps[identifier]
        has_private_input = bool(set(step.dependencies) - public_steps)
        if agent_tools.ROLES[step.role].public and has_private_input:
            raise agent_tools.AgentDenied("A public agent cannot depend on local or private results.")
        if step.role in {"verify_sources", "verifier"}:
            roles = {steps[dependency].role for dependency in step.dependencies}
            if "synthesize" not in roles or not roles.intersection(agent_tools._SOURCE_ROLES):
                raise ValueError("Source verification needs synthesis and original public evidence steps.")
        if agent_tools.ROLES[step.role].public or (
            step.role in {"collect", "verify_sources", "verifier"} and not has_private_input
        ):
            public_steps.add(identifier)
    return tuple(steps[key] for key in order), frozenset(public_steps)


def _manifest(steps):
    return [{"id": step.identifier, "role": step.role, "argument": step.argument,
             "depends_on": list(step.dependencies)} for step in steps]


def _research_plan(topic):
    return [
        {"id": "overview", "role": "wikipedia", "argument": topic},
        {"id": "reading", "role": "books", "argument": topic},
        {"id": "brief", "role": "synthesize", "depends_on": ["overview", "reading"]},
        {"id": "citations", "role": "verify_sources", "depends_on": ["overview", "reading", "brief"]},
    ]


class AgentOrchestrator:
    def __init__(self, background, actions, events, directory):
        self.background = background
        self.actions = actions
        self.events = events
        self.journal = AgentJournal(directory)
        self._control = RLock()
        self._active = None
        self._pause_flags: dict[str, StopSignal] = {}
        self._cancel_tokens: dict[str, CancellationToken] = {}
        self._allow_replan: set[str] = set()
        self._reports = OrderedDict()

    def handle(self, text):
        parts = text.strip().split(maxsplit=2)
        mode = parts[1].casefold() if len(parts) >= 2 else "help"
        tail = parts[2] if len(parts) == 3 else ""
        permission, _, body = tail.partition(" ")
        public = permission.casefold() == "public"
        body = body.strip() if public else tail
        identifier = ""
        try:
            if mode == "events":
                return self.events.report(tail)
            if mode == "help":
                return _HELP
            if mode == "capabilities":
                return self._capabilities()
            if mode == "list":
                return self._list_runs()
            if os.getenv("SIERRA_AGENT_RUNS") == "0":
                return "Agent runs are disabled."
            if os.name != "posix":
                return "Agent checkpoints currently require a POSIX desktop."
            with self._control:
                self._reap()
                if mode not in {"run", "research", "plan", "resume", "pause", "status", "result", "cancel"}:
                    return _HELP
                if mode in {"status", "result", "cancel", "pause"}:
                    return self._inspect(mode, tail)
                if self._active is not None:
                    return "An agent run is already queued or in progress."
                if mode == "resume":
                    identifier = body
                    document = self.journal.load(identifier)
                    if document["state"] == "done":
                        return "This agent run already completed."
                    if document["public"] != public:
                        return "Use the original public or local permission when resuming."
                    validate_plan(document["plan"], public=public)
                else:
                    if mode == "research":
                        if not public:
                            return "Use /agents research public <topic> to authorize public lookups and Gemini synthesis."
                        raw = _research_plan(body)
                    elif mode == "plan":
                        from core.agent_planner import decompose_with_model

                        goal = body if public else tail
                        planned = decompose_with_model(goal, public=public)
                        raw = planned.to_step_dicts()
                    else:
                        if len(body) > 12_000:
                            return "Agent plan exceeds the input size limit."
                        raw = json.loads(body)
                    steps, _ = validate_plan(raw, public=public)
                    goal_text = (body if public else tail) if mode in {"plan", "research"} else ""
                    identifier = self.journal.create(_manifest(steps), public, goal=goal_text)
                    if mode == "plan":
                        self._allow_replan.add(identifier)
                self._pause_flags[identifier] = StopSignal()
                token = CancellationToken()
                self._cancel_tokens[identifier] = token
                if hasattr(self.events, "register_cancellation"):
                    self.events.register_cancellation(identifier, token)
                self.events.publish(Event(EventKind.RUN, identifier, "queued", provenance="agent_orchestration"))
                job, message = self.background.enqueue(
                    "agent_run", f"Agent run {identifier}", lambda: self._run(identifier, public),
                    lane="agent-orchestration", timeout=_DEADLINE, intent=identifier, correlation=identifier,
                )
                if job is not None:
                    self._active = (identifier, job)
                else:
                    self.events.publish(Event(EventKind.RUN, identifier, "not-admitted", provenance="agent_orchestration"))
                return f"{message}\nRun ID {identifier}"
        except agent_tools.AgentDenied as exc:
            self.events.publish(Event(EventKind.PERMISSION, identifier or "agent-command", "denied", provenance="agent_orchestration"))
            return str(exc)
        except json.JSONDecodeError:
            return "Use valid JSON for the agent plan or checkpoint."
        except FileNotFoundError:
            return "No saved agent run has that ID."
        except (ValueError, OSError, RecursionError) as exc:
            return str(exc) if isinstance(exc, ValueError) else "Agent checkpoint storage is unavailable."

    def _list_runs(self):
        root = self.journal.root
        if not root.is_dir():
            return "No saved agent runs yet."
        rows = []
        for path in sorted(root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:10]:
            try:
                data = self.journal.load(path.stem)
                rows.append(f"{path.stem} · {data['state']} · {'public' if data['public'] else 'local'} · {len(data['plan'])} steps")
            except (OSError, ValueError):
                continue
        return "\n".join(rows) or "No saved agent runs yet."

    def _capabilities(self):
        rows = ["Read-only agent roles"]
        for name, role in agent_tools.ROLES.items():
            built_in = name in {
                "memory", "knowledge", "development", "developer", "data_analyst",
                "mac_automation", "security_reviewer", "planner", "quant",
                "synthesize", "collect", "verify_sources", "verifier",
            }
            ready = built_in or self.actions.has(role.tool)
            scope = "explicit public permission" if role.public else "local"
            rows.append(f"{name} ({role.category}) · {'available' if ready else 'tool unavailable'} · {scope}")
        return "\n".join(rows)

    def _reap(self):
        if self._active is None:
            return
        identifier, job = self._active
        status = self.background.task_state(job)
        if status not in ACTIVE:
            self._active = None
            if status == "cancelled":
                self._cancel_queued(identifier)

    def _cancel_queued(self, identifier):
        with self.journal.lease(identifier):
            data = self.journal.load(identifier)
            if data["state"] in ("queued", "running"):
                data["state"] = "cancelled"
                self.journal.save(identifier, data)
                self.events.publish(Event(EventKind.RUN, identifier, "cancelled", provenance="agent_orchestration"))

    def _inspect(self, operation, identifier):
        data = self.journal.load(identifier)
        if operation == "pause":
            if self._active is None or self._active[0] != identifier:
                return "This run has no active worker to pause."
            flag = self._pause_flags.get(identifier)
            if flag is not None:
                flag.set()
            return f"Pause requested for agent run {identifier}. It will pause after current step(s)."
        if operation == "cancel":
            if self._active is None or self._active[0] != identifier:
                return "This run has no active worker. Use status or explicitly resume it."
            if token := self._cancel_tokens.get(identifier):
                token.cancel("User cancelled run")
            message = self.background.command("cancel", self._active[1])
            self._reap()
            return message
        if operation == "result":
            return self._reports.get(identifier) or self._format(identifier, data)
        live = self.background.task_state(self._active[1]) if self._active and self._active[0] == identifier else None
        lines = [f"Agent run {identifier} · {live or data['state']}"]
        for step, entry in data["steps"].items():
            if isinstance(entry, dict):
                lines.append(f"{step} · {entry.get('state', 'unknown')}")
        return "\n".join(lines)

    def _format(self, identifier, data):
        steps, public_ids = validate_plan(data["plan"], public=data["public"])
        findings = self._restore(data, steps, public_ids)
        if not findings:
            return "No public results are available in this checkpoint. Private results stay session-local."
        return self._report(identifier, steps, findings, data)

    @staticmethod
    def _restore(data, steps, public_ids):
        findings = {}
        for step in steps:
            item = data["steps"].get(step.identifier)
            if (step.identifier in public_ids and set(step.dependencies) <= findings.keys()
                    and isinstance(item, dict) and item.get("state") == "done"
                    and isinstance(text := item.get("public_text"), str) and 0 < len(text) <= agent_tools.MAX_OUTPUT):
                findings[step.identifier] = Finding(step.identifier, step.role, True, agent_tools.scrub(text))
        return findings

    def _record(self, identifier, data, step, state, finding=None, *, reason=""):
        entry = {"state": state, "role": finding.role if finding is not None else step.role}
        if reason:
            entry["reason"] = reason
        if finding is not None and finding.public:
            entry["public_text"] = finding.text
        data["steps"][step.identifier] = entry
        self.journal.save(identifier, data)
        self.events.publish(Event(EventKind.STEP, identifier, state, step.identifier, provenance="agent_orchestration"))

    def _work(self, identifier, step, scope, public, is_public, stopped, task_context):
        for attempt in range(2):
            if stopped.is_set():
                raise TaskCancelled()
            try:
                self.events.publish(Event(EventKind.STEP, identifier, "running", step.identifier, provenance="agent_orchestration"))
                self.events.publish(Event(EventKind.AGENT, identifier, "working", step.role, provenance="agent_orchestration"))
                text = agent_tools.execute(step, scope, public=public, actions=self.actions, context=task_context)
            except agent_tools.AgentDenied:
                self.events.publish(Event(EventKind.PERMISSION, identifier, "denied", step.identifier, provenance="agent_orchestration"))
                raise
            except (agent_tools.RetryableAgentError, TimeoutError, ConnectionError):
                if attempt or not agent_tools.ROLES[step.role].public:
                    raise
                self.events.publish(Event(EventKind.STEP, identifier, "retrying", step.identifier, provenance="agent_orchestration"))
                if stopped.wait(0.3):
                    raise TaskCancelled() from None
            else:
                if stopped.is_set():
                    raise TaskCancelled()
                return Finding(step.identifier, step.role, is_public, text)

    def _run(self, identifier, public):
        with self.journal.lease(identifier):
            data = self.journal.load(identifier)
            if data["state"] == "done" or data["public"] != public:
                raise TaskIncomplete("The run cannot be claimed with this authorization.")
            steps, public_ids = validate_plan(data["plan"], public=public)
            findings = self._restore(data, steps, public_ids)
            data["steps"] = {key: {"state": "done", "public_text": item.text} for key, item in findings.items()}
            data["state"] = "running"
            self.journal.save(identifier, data)
            self.events.publish(Event(EventKind.RUN, identifier, "running", provenance="agent_orchestration"))
            task_context = agent_tools.SharedTaskContext(run_id=identifier, public=public)
            for fid, fitem in findings.items():
                task_context.put(fid, fitem.text, agent_tools.TaintSet())
            paused_run = False
            try:
                paused_run = self._execute_graph(identifier, data, steps, findings, public_ids, task_context)
                if paused_run:
                    data["state"] = "paused"
                else:
                    _ok, verified_state = self._verify_run_completion(steps, findings, data)
                    data["state"] = verified_state
            except TaskCancelled:
                data["state"] = "cancelled"
                raise
            except Exception:
                data["state"] = "failed"
                raise
            finally:
                self.journal.save(identifier, data)
                self.events.publish(Event(EventKind.RUN, identifier, data["state"], provenance="agent_orchestration"))
                with self._control:
                    self._reports[identifier] = self._report(identifier, steps, findings, data)
                    self._reports.move_to_end(identifier)
                    if len(self._reports) > 4:
                        self._reports.popitem(last=False)
            if paused_run:
                raise TaskIncomplete(f"Agent run {identifier} is paused. Use /agents resume {'public ' if public else ''}{identifier}.")
            if data["state"] != "done":
                raise TaskIncomplete(self._reports[identifier])
            return self._reports[identifier]

    def _start_worker(self, identifier, step, scope, public, is_public, stopped, task_context):
        future = Future()

        def run():
            if not future.set_running_or_notify_cancel():
                return
            try:
                result = self._work(identifier, step, scope, public, is_public, stopped, task_context)
            except BaseException as exc:
                future.set_exception(exc)
            else:
                future.set_result(result)

        Thread(target=run, name=f"SierraAgent-{step.role}", daemon=True).start()
        return future

    def _execute_graph(self, identifier, data, steps, findings, public_ids, task_context):
        from core.agent_planner import alternative_step

        stopped = StopSignal()
        pause_flag = self._pause_flags.get(identifier)
        cancel_token = self._cancel_tokens.get(identifier)
        if cancel_token is not None:
            cancel_token.on_cancel(lambda _r: stopped.set())
        pending = [step for step in steps if step.identifier not in findings]
        finished = set(findings)
        running = {}
        replans = 0
        tried_roles: dict[str, set[str]] = {step.identifier: {step.role} for step in steps}

        try:
            while pending or running:
                if pause_flag is not None and pause_flag.is_set() and not running:
                    return True
                percent = round(len(finished) / len(steps) * 92) + 3
                checkpoint("Coordinating agent steps", percent=percent)
                self.events.publish(Event(EventKind.PROGRESS, identifier, "working", percent=percent, provenance="agent_orchestration"))
                if pause_flag is None or not pause_flag.is_set():
                    for step in tuple(pending):
                        prerequisites = set(step.dependencies)
                        if not prerequisites <= finished or len(running) >= _WORKERS:
                            continue
                        pending.remove(step)
                        if prerequisites - findings.keys():
                            missing = prerequisites - findings.keys()
                            missing_states = {
                                (data["steps"].get(mid) or {}).get("state")
                                for mid in missing
                            }
                            if step.role == "collect" and missing_states == {"unresolved"} and (prerequisites & findings.keys()):
                                scope = tuple(findings[key] for key in step.dependencies if key in findings)
                            else:
                                finished.add(step.identifier)
                                self._record(identifier, data, step, "blocked")
                                continue
                        else:
                            scope = tuple(findings[key] for key in step.dependencies)
                        runtime_metrics.record(runtime_metrics.Metric.AGENT_SCHEDULE)
                        future = self._start_worker(
                            identifier, step, scope, data["public"],
                            step.identifier in public_ids, stopped, task_context,
                        )
                        running[future] = step
                if not running:
                    if pause_flag is not None and pause_flag.is_set():
                        return True
                    if pending and not any(set(step.dependencies) <= finished for step in pending):
                        raise RuntimeError("Agent dependency graph cannot advance.")
                    continue
                completed, _ = wait(running, timeout=0.10, return_when=FIRST_COMPLETED)
                checkpoint("Collecting agent results", percent=percent)
                for future in completed:
                    step = running.pop(future)
                    try:
                        finding = future.result()
                    except agent_tools.ObjectiveUnresolvedError as exc:
                        finished.add(step.identifier)
                        self._record(identifier, data, step, "unresolved", reason=str(exc))
                    except agent_tools.CitationError as exc:
                        finished.add(step.identifier)
                        self._record(identifier, data, step, "failed", reason=str(exc))
                    except agent_tools.AgentDenied:
                        finished.add(step.identifier)
                        self._record(identifier, data, step, "failed", reason="The step's permission check denied execution.")
                    except Exception:
                        alt = None
                        if (identifier in self._allow_replan and replans < _MAX_REPLANS
                                and (pause_flag is None or not pause_flag.is_set())):
                            alt = alternative_step(step, public=data["public"], already_tried=tried_roles.get(step.identifier, set()))
                        if alt is not None:
                            replans += 1
                            tried_roles.setdefault(step.identifier, set()).add(alt.role)
                            self.events.publish(Event(
                                EventKind.AGENT, identifier, "replanning", alt.role,
                                provenance="agent_orchestration", detail=f"{step.role}->{alt.role}",
                            ))
                            pending.insert(0, alt)
                        else:
                            finished.add(step.identifier)
                            self._record(identifier, data, step, "failed")
                    else:
                        finished.add(step.identifier)
                        findings[step.identifier] = finding
                        self._record(identifier, data, step, "done", finding)
            checkpoint("Assembling agent results", final=True, percent=97)
            return False
        finally:
            stopped.set()
            for future in running:
                future.cancel()
            wait(running)

    @staticmethod
    def _verify_run_completion(steps, findings, data) -> tuple[bool, str]:
        step_entries = data.get("steps", {})
        all_done = len(findings) == len(steps) and all(
            isinstance(step_entries.get(s.identifier), dict) and step_entries[s.identifier].get("state") == "done"
            for s in steps
        )
        goal = str(data.get("goal") or "").strip()
        if goal:
            from core.agent_planner import _extract_constraints

            constraints = _extract_constraints(goal)
            used_roles = {findings[s.identifier].role if s.identifier in findings else s.role for s in steps}
            if constraints["exclude_memory"] and "memory" in used_roles:
                return False, "failed"
            if constraints["clock"] and not constraints["system"]:
                clock_steps = [s.identifier for s in steps if s.role == "clock"]
                if not clock_steps or not any(cid in findings for cid in clock_steps):
                    return False, "incomplete" if findings else "failed"
        if all_done:
            return True, "done"
        has_unresolved = any(
            isinstance(step_entries.get(s.identifier), dict)
            and step_entries[s.identifier].get("state") == "unresolved"
            for s in steps
        )
        if findings or has_unresolved:
            return False, "incomplete"
        return False, "failed"

    @staticmethod
    def _clean_step_text(finding) -> str:
        raw = finding.text.strip()
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
            except ValueError:
                return raw
            if isinstance(parsed, dict):
                for key in ("answer", "summary", "text", "message"):
                    val = parsed.get(key)
                    if isinstance(val, str) and val.strip():
                        return agent_tools.scrub(val.strip())
                if isinstance(parsed.get("matches"), list) and parsed["matches"]:
                    lines = []
                    for hit in parsed["matches"][:3]:
                        if isinstance(hit, dict):
                            src = hit.get("source") or hit.get("path") or hit.get("title") or "local_knowledge"
                            txt = str(hit.get("excerpt") or hit.get("summary") or hit.get("content") or "").strip()
                            if txt:
                                lines.append(f"[{src}] {txt[:320]}")
                    if lines:
                        return agent_tools.scrub("\n".join(lines))
        return raw

    @classmethod
    def _report(cls, identifier, steps, findings, data):
        sections = [f"Agent run {identifier} · {data['state']}"]
        if data.get("public") or any(f.public for f in findings.values()):
            sections.append("Source excerpts and provider output are untrusted text.")

        summary_lines = []
        step_map = {s.identifier: s for s in steps}
        agg_ids = [s.identifier for s in steps if s.role in {"synthesize", "collect"} and s.identifier in findings]
        non_agg_done = [
            s.identifier for s in steps
            if s.role not in {"synthesize", "collect", "verify_sources", "verifier"} and s.identifier in findings
        ]
        # Prefer showing non-collect primary answers directly so single/partial runs read cleanly.
        if agg_ids and all(s.role == "synthesize" for s in steps if s.identifier in agg_ids):
            for sid in agg_ids:
                summary_lines.append(cls._clean_step_text(findings[sid]))
        else:
            for sid in non_agg_done:
                summary_lines.append(cls._clean_step_text(findings[sid]))
            if not summary_lines:
                for sid in agg_ids:
                    summary_lines.append(cls._clean_step_text(findings[sid]))

        for step in steps:
            entry = data["steps"].get(step.identifier)
            state = entry.get("state", "waiting") if isinstance(entry, dict) else "waiting"
            if state in {"unresolved", "failed", "blocked"} and isinstance(entry, dict) and entry.get("reason"):
                summary_lines.append(f"Unavailable ({step.role}): {agent_tools.scrub(str(entry['reason']))[:200]}")

        if summary_lines:
            sections.append("\n".join(summary_lines))

        for step in steps:
            entry = data["steps"].get(step.identifier)
            state = entry.get("state", "waiting") if isinstance(entry, dict) else "waiting"
            effective_role = (
                findings[step.identifier].role if step.identifier in findings
                else (entry.get("role", step.role) if isinstance(entry, dict) else step.role)
            )
            section = f"{step.identifier} · {effective_role} · {state}"
            if step.identifier in findings:
                section += "\n" + findings[step.identifier].text
            elif isinstance(entry, dict) and entry.get("reason"):
                section += "\n" + agent_tools.scrub(str(entry["reason"]))[:200]
            sections.append(section)
        return "\n\n".join(sections)
