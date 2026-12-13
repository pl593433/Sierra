"""Execute a validated, ordered plan using Sierra's existing analysis tools."""
import json
from pathlib import Path
from typing import Callable

from core.background_tasks import checkpoint, progress_span

_LABELS = {
    "analyze_file": "Analyze the file",
    "research": "Research public sources",
    "compare_pdf": "Compare the PDF with public sources",
    "save_note": "Save and verify the combined note",
    "google": "Run Google operation",
}
_FAILURES = (
    "No results", "Search failed", "Tool '", "Processing failed", "File not found",
    "No file", "Path is not", "Unsupported file", "Unknown file type", "Please provide",
    "AI analysis failed", "AI image analysis failed", "AI processing failed",
    "Could not", "File appears", "Info failed",
)


def validate_plan(steps, current_file: str = "") -> list[dict]:
    if not isinstance(steps, list) or not 1 <= len(steps) <= 5:
        raise ValueError("Give a plan with one to five steps.")
    google_only = any(isinstance(step, dict) and step.get("kind") == "google" for step in steps)
    if google_only and not all(isinstance(step, dict) and step.get("kind") == "google" for step in steps):
        raise ValueError("Use a Google-only workflow for private Google data.")
    plan = []
    for index, raw in enumerate(steps):
        if not isinstance(raw, dict) or raw.get("kind") not in _LABELS:
            raise ValueError(f"Step {index + 1} is not a supported workflow operation.")
        kind = raw["kind"]
        step = {"kind": kind}
        if kind == "google":
            from core.google_services.registry import TOOLS
            name = raw.get("tool")
            if not isinstance(name, str) or name not in TOOLS:
                raise ValueError(f"Step {index + 1} needs a registered Google tool.")
            service, op = TOOLS[name]
            if op.write and index != len(steps) - 1:
                raise ValueError("A Google write must be the final step so it can be confirmed.")
            try:
                arguments = json.loads(raw.get("arguments_json") or "{}")
            except (ValueError, TypeError):
                raise ValueError(f"Step {index + 1} needs valid JSON arguments.") from None
            copy_tasks = raw.get("copy_tasks", False)
            if copy_tasks and (name != "google_sheets_create" or not plan
                               or plan[-1].get("tool") != "google_tasks_pending"):
                raise ValueError("copy_tasks requires a Tasks pending step immediately before Sheets create.")
            from core.google_services.auth import GoogleIntegrationError
            try:
                op.validate(service, arguments)
            except GoogleIntegrationError as error:
                raise ValueError(str(error)) from None
            step.update(tool=name, arguments=arguments, copy_tasks=bool(copy_tasks))
        if kind == "save_note":
            if not plan or index != len(steps) - 1:
                raise ValueError("Save note must be the last step, after gathering findings.")
        if kind in {"analyze_file", "compare_pdf"}:
            filename = str(raw.get("file_path") or current_file or "").strip()
            if not filename:
                raise ValueError(f"Step {index + 1} needs a file path or uploaded file.")
            path = Path(filename).expanduser().resolve()
            if not path.is_file() or (kind == "compare_pdf" and path.suffix.lower() != ".pdf"):
                raise ValueError(f"Step {index + 1} needs an existing {'PDF' if kind == 'compare_pdf' else 'file'}.")
            step["file_path"] = str(path)
        if kind in {"research", "compare_pdf"}:
            step["query"] = str(raw.get("query") or "").strip()
            if kind == "research" and not step["query"]:
                raise ValueError(f"Step {index + 1} needs a public research topic.")
        plan.append(step)
    return plan


def describe_plan(plan: list[dict]) -> str:
    return " → ".join(_LABELS[step["kind"]] for step in plan)


def _verified_note(result: str) -> str:
    """Verify the exported artifact is readable and matches the reported note."""
    from core.local_data import RESEARCH_DIR

    first_line, separator, claimed = result.partition("\n\n")
    if not separator or not first_line.startswith("Saved to: "):
        raise RuntimeError("The operation did not produce a saved research note.")
    path = Path(first_line.removeprefix("Saved to: "))
    if path.is_symlink() or path.resolve().parent != RESEARCH_DIR.resolve():
        raise RuntimeError("The reported note is outside Sierra's research notes folder.")
    if path.suffix != ".md" or path.read_text(encoding="utf-8") != claimed:
        raise RuntimeError("The saved note could not be verified.")
    return claimed


def execute_plan(title: str, plan: list[dict], run: Callable[[str, dict], object]):
    if plan[0]["kind"] == "google":
        return _execute_google_plan(plan, run)

    from actions.web_search import _save_research_note

    outputs = []
    total = len(plan)
    for index, step in enumerate(plan, 1):
        kind = step["kind"]
        label = _LABELS[kind]
        start, end = 5 + 90 * (index - 1) // total, 5 + 90 * index // total
        checkpoint(f"Step {index}/{total} — {label}", percent=start)
        if kind == "save_note":
            combined = "\n\n".join(outputs)
            with progress_span(start, end):
                result = _save_research_note(title, combined, {})
            _verified_note(result)
            return result

        with progress_span(start, end):
            if kind == "analyze_file":
                result = run("file_processor", {
                    "file_path": step["file_path"], "action": "analyze", "save": False,
                })
            else:
                result = run("web_search", {
                    "mode": "research", "query": step["query"],
                    "document_path": step.get("file_path", ""),
                })
        if not result or result.startswith(_FAILURES):
            raise RuntimeError(f"Step {index} stopped: {result or 'no result returned'}")
        checkpoint(f"Step {index}/{total} — Checking the result", percent=end)
        if kind != "analyze_file":
            result = _verified_note(result)
        outputs.append(f"## {label}\n\n{result}")
    return "\n\n".join(outputs)


def _execute_google_plan(plan, run):
    outputs = []
    for index, step in enumerate(plan, 1):
        checkpoint(f"Google step {index}/{len(plan)}", percent=5 + 90 * (index - 1) // len(plan))
        arguments = dict(step["arguments"])
        if step["copy_tasks"]:
            data = outputs[-1]["data"]
            tasks = list(data.get("items", []))
            next_page = data.get("nextPageToken")
            seen = set()
            while next_page:
                if next_page in seen or len(seen) >= 4:
                    return {"status": "error", "message": "Too many task pages. Narrow the task list before exporting."}
                seen.add(next_page)
                checkpoint("Reading another page of Google Tasks")
                source = plan[index - 2]
                page = run(source["tool"], {**source["arguments"], "pageToken": next_page})
                if page["status"] != "ok":
                    return page
                tasks.extend(page["data"].get("items", []))
                next_page = page["data"].get("nextPageToken")
            table = [["Title", "Notes", "Due", "Status"]]
            table.extend([[task.get(key, "") for key in ("title", "notes", "due", "status")]
                          for task in tasks])
            workbook = json.loads(arguments["body_json"])
            workbook["sheets"] = [{
                "properties": {"title": "Tasks"},
                "data": [{"rowData": [
                    {"values": [{"userEnteredValue": {"stringValue": value}} for value in row]}
                    for row in table
                ]}],
            }]
            arguments["body_json"] = json.dumps(workbook, ensure_ascii=False)
        result = run(step["tool"], arguments)
        if result["status"] != "ok":
            return result
        outputs.append(result)
    return {"status": "ok", "external_data_untrusted": True, "data": outputs}
