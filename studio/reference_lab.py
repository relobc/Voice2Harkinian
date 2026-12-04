"""Temporary comparison workspace for experimental, non-approvable auditions."""

from pathlib import Path
from secrets import randbits
from uuid import uuid4
import tkinter as tk
from tkinter import ttk

from audio import BASE, SMALL_BASE
from character_assets import wav_duration


def open_reference_lab(app):
    window = tk.Toplevel(app)
    window.title("Reference-only voice comparison (experimental)")
    window.transient(app)
    panel = ttk.Frame(window, padding=12)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="Both generators speak the same test line. Reference-only generation requires no transcript.",
              wraplength=590).pack(anchor="w")
    ttk.Label(panel, text="Test speech").pack(anchor="w", pady=(8, 0))
    speech = app.text_box(panel, 3)
    speech.pack(fill="x")
    app.content(speech, app.audition_text.get("1.0", "end-1c").strip())
    ttk.Label(panel, text="Description for the design comparison").pack(anchor="w", pady=(8, 0))
    description = app.text_box(panel, 4)
    description.pack(fill="x")
    app.content(description, app.profile_fields["description"].get("1.0", "end-1c").strip())

    row = ttk.Frame(panel)
    row.pack(fill="x", pady=6)
    ttk.Label(row, text="Reference WAV").pack(side="left")
    source = tk.StringVar(window)
    ttk.Entry(row, textvariable=source, width=43).pack(side="left", fill="x", expand=True, padx=6)
    app.button(row, "Choose WAV", lambda: app.choose_path(source, "wav")).pack(side="left")
    model = tk.StringVar(window, app.voice_model.get())
    ttk.Combobox(panel, state="readonly", values=("1.7B Base", "0.6B Base"),
                 textvariable=model, width=12).pack(anchor="w")

    versions = app.table(panel, ("Version", "Test speech"), (135, 455), height=5)
    outputs = {}
    references = {}
    status = ttk.Label(panel, text="Ready", wraplength=590)
    status.pack(anchor="w", pady=4)

    def generate(use_reference):
        text = speech.get("1.0", "end-1c").strip()
        direction = description.get("1.0", "end-1c").strip()
        if not text:
            raise ValueError("Enter the speech you want both models to say.")
        reference = None
        if use_reference:
            reference = Path(source.get().strip()).expanduser().resolve()
            if reference.suffix.lower() != ".wav" or not reference.is_file():
                raise ValueError("Choose a local PCM WAV first.")
            wav_duration(reference)
        elif not direction:
            raise ValueError("Enter a voice design description.")
        label = "Reference only" if use_reference else "Voice design"
        choice = model.get()
        seed = randbits(32) if use_reference else None

        def ready(path, error):
            if error:
                status.configure(text=f"{label} failed: {error}")
                return
            item = versions.insert("", "end", values=(label, text))
            outputs[item] = path
            if reference is not None:
                references[item] = (reference, choice, seed)
            versions.selection_set(item)
            status.configure(text=f"{label} audition ready.")

        def receive(path, error):
            app.results.put(("comparison", window, ready, path, error))

        app.worker.audition(text, direction, app.project.setting("device", "auto"), receive,
                            comparison=True, reference=reference,
                            model_id=SMALL_BASE if choice == "0.6B Base" else BASE, seed=seed)
        status.configure(text=f"{label} queued. It starts after any current job.")

    def play():
        picked = versions.selection()
        if not picked:
            raise ValueError("Select an audition first.")
        app.play_file(outputs[picked[0]])

    def prepare_profile():
        picked = versions.selection()
        if not picked or picked[0] not in references:
            raise ValueError("Select a reference-only audition first.")
        reference, choice, seed = references[picked[0]]
        name = app.voice_name.get().strip() or "New voice"
        app.voice_name.set(f"{name} - Reference only {uuid4().hex[:8]}")
        app.reference.set(str(reference))
        app.reference_only.set(True)
        app.reference_seed.set(str(seed))
        app.voice_model.set(choice)
        app.speed.set("1.0")
        app.content(app.profile_fields["transcript"], "")
        app.voice_approval.set(False)
        app.status.set("Profile prepared with the original WAV. Approve, save, then assign it.")
        window.destroy()

    row = ttk.Frame(panel)
    row.pack(fill="x")
    for label, action in (("Generate reference-only", lambda: generate(True)),
                          ("Generate voice design", lambda: generate(False)), ("Play selected", play),
                          ("Prepare new profile", prepare_profile)):
        app.button(row, label, action).pack(side="left", padx=(0, 5))
