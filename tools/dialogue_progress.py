"""Report live Studio and optional voice pack coverage without changing project files."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studio"))
from audio import validate, version_path
from project import Project, eligible, expected_filename


def valid_audio(path):
    try:
        validate(path)
        return True
    except (OSError, ValueError, EOFError, wave.Error):
        return False


def summarize(project, pack=None):
    clips = defaultdict(list)
    for clip in project.db.execute("SELECT * FROM clips ORDER BY id DESC"):
        clips[(clip["message_id"], clip["page_offset"])].append(clip)
    totals = Counter()
    by_character = defaultdict(Counter)
    for row in project.db.execute("SELECT * FROM dialogue"):
        totals["pages"] += 1
        if row["classification"] == "non_spoken":
            totals["non_spoken"] += 1
            continue
        if not eligible(row):
            totals["needs_review"] += 1
            continue
        key = (row["message_id"], row["page_offset"])
        totals["eligible"] += 1
        character = by_character[row["speaker"]]
        character["eligible"] += 1
        versions = clips.get(key, ())
        signature = None
        if versions:
            try:
                signature = project.voice_payload(key)[0]
            except (OSError, ValueError):
                pass
        current = set()
        stale = False
        for clip in versions:
            try:
                path = version_path(project, clip["path"])
            except (ValueError, TypeError):
                continue
            if valid_audio(path):
                if clip["signature"] == signature:
                    current.add("approved" if clip["approved"] else "awaiting_approval")
                else:
                    stale = True
        status = ("approved" if "approved" in current else "awaiting_approval" if current else
                  "outdated" if stale else "missing")
        totals[status] += 1
        character[status] += 1
        if pack is not None:
            filename = expected_filename(*key)
            if row["filename"] == filename and valid_audio(pack / filename):
                totals["pack_playable"] += 1
                character["pack_playable"] += 1

    def report(counts):
        keys = ("eligible", "approved", "awaiting_approval", "outdated", "missing")
        if pack is not None:
            keys += ("pack_playable",)
        return {**{key: counts[key] for key in keys},
                "approved_percent": round(100 * counts["approved"] / counts["eligible"], 2)
                if counts["eligible"] else 0.0}

    return {"overall": {**{key: totals[key] for key in ("pages", "needs_review", "non_spoken")},
                        **report(totals)},
            "characters": {name: report(counts) for name, counts in sorted(by_character.items())}}


def main():
    default = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share")))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=default / "Voice 2 Harkinian Studio" / "studio.sqlite")
    parser.add_argument("--pack", type=Path, help="Optional folder containing exported WAVs")
    parser.add_argument("--json", action="store_true", help="Print machine-readable progress to stdout")
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("Studio database missing. Pass --database with the path to an existing studio.sqlite.")
    if args.pack is not None and not args.pack.is_dir():
        parser.error("--pack must point to a folder containing WAV files.")
    try:
        project = Project.open_read_only(args.database)
        with closing(project.db):
            # Keep all counts and clip/profile reads in one consistent SQLite snapshot.
            project.db.execute("BEGIN")
            result = summarize(project, args.pack)
    except sqlite3.Error as error:
        parser.exit(1, f"Could not read Studio progress: {error}\n")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        overall = result["overall"]
        print(f"{overall['approved']}/{overall['eligible']} eligible pages approved "
              f"({overall['approved_percent']}%).")
        print(f"{overall['awaiting_approval']} awaiting approval, {overall['outdated']} outdated, "
              f"{overall['missing']} missing, {overall['needs_review']} need review.")
        if args.pack is not None:
            print(f"Pack WAV coverage: {overall['pack_playable']}/{overall['eligible']} eligible pages.")
        for name, counts in result["characters"].items():
            print(f"{name}: {counts['approved']}/{counts['eligible']} approved")


if __name__ == "__main__":
    main()
