"""Install original voice descriptions as unapproved Studio profiles."""

import csv
import json
from pathlib import Path


def suggested_description(name, context):
    """Use reviewed dialogue context as a draft direction for a new speaker label."""
    sample = " ".join(context.split())[:260]
    return (f"Original voice for {name}. Speak clear, natural English at a conversational pace. "
            f"Use the following dialogue to understand the character's manner: {sample} "
            "Keep the vocal identity steady across moods, with clear consonants and natural pauses.")


def install(project, include_new=False):
    with Path(__file__).with_name("voice_cast.csv").open(encoding="utf-8-sig", newline="") as stream:
        cast = {row["character"]: row["description"] for row in csv.DictReader(stream)}
    profiles = {row[0] for row in project.db.execute("SELECT name FROM profiles")}
    candidates = []
    for name, profile in project.db.execute("""SELECT name,profile FROM characters
            WHERE name NOT IN (SELECT alias FROM aliases)"""):
        if profile or name in profiles:
            continue
        if name in cast:
            candidates.append((name, cast[name]))
        elif include_new:
            row = project.db.execute("""SELECT text FROM dialogue WHERE speaker=? AND classification='spoken'
                AND (reviewed=1 OR confidence='exact_text') AND length(text)>0
                ORDER BY length(text) DESC LIMIT 1""", (name,)).fetchone()
            if row:
                candidates.append((name, suggested_description(name, row[0])))
    if candidates:
        with project.edit():
            project.db.executemany(
                "INSERT INTO profiles VALUES (?,?)",
                [(name, json.dumps({"description": description, "approved": False}))
                 for name, description in candidates],
            )
            project.db.executemany(
                "UPDATE characters SET profile=? WHERE name=?",
                [(name, name) for name, _ in candidates],
            )
    return len(candidates)
