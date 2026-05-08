"""
File Organizer Agent
====================
Template: Claude API + tool use (manual agentic loop)

The agent has two tools:
  - list_directory : scan a folder and report its contents
  - move_file      : move a file to a new path

Flow:
  1. Claude calls list_directory to see what exists
  2. Claude reasons about categories and proposes a plan
  3. Plan-only mode (default): prints the proposal, done
  4. Execute mode (--execute): Claude calls move_file for each file

Usage:
  python agent.py <directory>            # propose a plan, no changes
  python agent.py <directory> --execute  # actually move files

Setup:
  pip install -r requirements.txt
  export ANTHROPIC_API_KEY=sk-ant-...
"""

import json
import os
import shutil
import sys
from pathlib import Path

import anthropic


# ── 1. Tool schemas (what Claude sees) ──────────────────────────────────────

TOOLS = [
    {
        "name": "list_directory",
        "description": (
            "List all files and subdirectories in a given directory. "
            "Returns names, types, and file sizes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to the directory to scan",
                }
            },
            "required": ["path"],
        },
    },
    {
        "name": "move_file",
        "description": (
            "Move a file from source to destination. "
            "Creates any missing parent directories automatically."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "Current path of the file",
                },
                "destination": {
                    "type": "string",
                    "description": "Target path including the filename",
                },
            },
            "required": ["source", "destination"],
        },
    },
]


# ── 2. Tool implementations (what your code does) ───────────────────────────

def list_directory(path: str) -> str:
    p = Path(path)
    if not p.exists():
        return f"Error: '{path}' does not exist."
    if not p.is_dir():
        return f"Error: '{path}' is not a directory."

    lines = [f"Contents of '{path}':"]
    for item in sorted(p.iterdir()):
        if item.is_file():
            size_kb = item.stat().st_size / 1024
            lines.append(f"  FILE  {item.name}  ({size_kb:.1f} KB)")
        elif item.is_dir():
            lines.append(f"  DIR   {item.name}/")

    if len(lines) == 1:
        return f"Directory '{path}' is empty."
    return "\n".join(lines)


def move_file(source: str, destination: str, dry_run: bool) -> str:
    src = Path(source)
    dst = Path(destination)

    if not src.exists():
        return f"Error: source '{source}' does not exist."
    if src.is_dir():
        return f"Error: '{source}' is a directory, not a file."

    if dry_run:
        return f"[DRY RUN] Would move: {source}  →  {destination}"

    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return f"Moved: {source}  →  {destination}"


# ── 3. Tool dispatcher ───────────────────────────────────────────────────────

def run_tool(name: str, inputs: dict, dry_run: bool) -> str:
    if name == "list_directory":
        return list_directory(inputs["path"])
    if name == "move_file":
        return move_file(inputs["source"], inputs["destination"], dry_run)
    return f"Error: unknown tool '{name}'."


# ── 4. The agent loop ────────────────────────────────────────────────────────

def run_agent(directory: str, execute: bool = False) -> None:
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from env
    dry_run = not execute

    system_prompt = """You are a tidy file organization assistant.

When given a directory to organize:
1. Call list_directory to see what is inside.
2. Group the files into logical categories such as:
     Images, Documents, Code, Audio, Video, Archives, Data, Misc
   (use your judgment — add or merge categories as makes sense).
3. Present your proposed folder structure clearly before acting.
4. If you have access to move files, move each file into its category subfolder
   inside the original directory (e.g. /original/Images/photo.jpg).

Keep subfolder names short, capitalized, and without spaces."""

    user_message = (
        f"Please organize the files in: {directory}\n\n"
        + (
            "Plan only — do NOT call move_file. Just show me what you would do."
            if dry_run
            else "Go ahead and move the files into organized subfolders."
        )
    )

    messages = [{"role": "user", "content": user_message}]

    print(f"\n{'=' * 60}")
    print("  File Organizer Agent")
    print(f"  Directory : {directory}")
    print(f"  Mode      : {'EXECUTE (files will move)' if execute else 'PLAN ONLY (no changes)'}")
    print(f"{'=' * 60}\n")

    # ── Agentic loop ──────────────────────────────────────────────────────
    # Claude alternates between thinking, generating text, and calling tools.
    # We keep looping until stop_reason is "end_turn" (no more tool calls).

    while True:
        response = client.messages.create(
            model="claude-opus-4-7",
            max_tokens=4096,
            thinking={"type": "adaptive"},  # let Claude reason when useful
            system=system_prompt,
            tools=TOOLS,
            messages=messages,
        )

        # Print any text Claude produced this turn
        for block in response.content:
            if block.type == "text":
                print(block.text)

        # No tool calls → Claude is done
        if response.stop_reason != "tool_use":
            break

        # Gather every tool_use block in this response
        tool_uses = [b for b in response.content if b.type == "tool_use"]

        # Add the assistant turn to history (must include tool_use blocks)
        messages.append({"role": "assistant", "content": response.content})

        # Execute each tool call and collect results
        tool_results = []
        for tool_use in tool_uses:
            print(f"\n[tool] {tool_use.name}({json.dumps(tool_use.input, indent=None)})")
            result = run_tool(tool_use.name, tool_use.input, dry_run)
            print(f"       {result}")
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": tool_use.id,
                    "content": result,
                }
            )

        # Feed results back to Claude as a user turn
        messages.append({"role": "user", "content": tool_results})

    print(f"\n{'=' * 60}")
    print("  Done.")
    print(f"{'=' * 60}\n")


# ── 5. Entry point ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python agent.py <directory> [--execute]")
        print()
        print("  python agent.py ./sample           # show plan only")
        print("  python agent.py ./sample --execute  # move files")
        sys.exit(1)

    target = sys.argv[1]
    should_execute = "--execute" in sys.argv

    if not os.getenv("ANTHROPIC_API_KEY"):
        print("Error: ANTHROPIC_API_KEY environment variable is not set.")
        sys.exit(1)

    run_agent(target, execute=should_execute)
