"""Package the original, unapproved two-revision fixture for a fresh checkout."""

import json
import shutil
import sqlite3
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.workflow import Workspace


def package():
    workspace = Workspace(ROOT)
    state = workspace.state()
    if not (
        state.get("is_test_card")
        and state["architecture"] == "three"
        and state["mode"] == "rules"
        and state["status"] == "awaiting_approval"
        and [r["id"] for r in state["revisions"]] == [0, 1, 2]
        and not state["requests"]
    ):
        raise ValueError("仅打包原始、待人工确认的三 Agent 离线演示")
    output = ROOT / "delivery"
    output.mkdir(exist_ok=True)
    rev = state["revisions"][-1]
    folder = (ROOT / rev["files"]["review"]).parent
    source_folder = ROOT / state["folder"]
    for name in (
        "A.mp4",
        "B.mp4",
        "body.mp4",
        "timeline.json",
        "changes.json",
        "sources.json",
    ):
        shutil.copy2(folder / name, output / name)
    shutil.copytree(folder / "evidence", output / "evidence", dirs_exist_ok=True)
    review = (folder / "review.json").read_text(encoding="utf8")
    review = review.replace(folder.relative_to(ROOT).as_posix() + "/", "")
    (output / "review.json").write_text(review, encoding="utf8")
    for name in ("manifest", "events"):
        shutil.copy2(source_folder / f"{name}.json", output / f"{name}.json")
    (output / "proposal.json").write_text(
        json.dumps(state["revisions"][0]["timeline"], ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf8",
    )
    # Keep only the packaged project. A caller may have other private campaigns in their local SQLite.
    import tempfile

    with tempfile.TemporaryDirectory() as scratch:
        compact = Path(scratch) / "workspace.sqlite3"
        with sqlite3.connect(compact) as db:
            db.executescript(
                "CREATE TABLE projects(id TEXT PRIMARY KEY,data TEXT NOT NULL); CREATE TABLE active(slot INTEGER PRIMARY KEY CHECK(slot=1),project TEXT);"
            )
            db.execute(
                "INSERT INTO projects VALUES (?, ?)",
                (state["project_id"], json.dumps(state, ensure_ascii=False)),
            )
            db.execute("INSERT INTO active VALUES (1, ?)", (state["project_id"],))
        with zipfile.ZipFile(
            output / "workspace.zip", "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            archive.write(compact, "workspace/workspace.sqlite3")
            for path in sorted(source_folder.rglob("*")):
                if path.is_file():
                    archive.write(
                        path, "workspace/" + str(path.relative_to(workspace.run_dir))
                    )
    print("已打包两条 MP4、共用主体、时间线、审片证据与可回放工作区。")


if __name__ == "__main__":
    package()
