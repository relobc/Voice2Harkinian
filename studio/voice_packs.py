"""Import contributor recordings and export standalone Player packs."""

from pathlib import Path
import shutil
import tempfile
import uuid
from zipfile import ZipFile, ZIP_DEFLATED

from audio import approved_files, validate
from project import recording_signature


def import_recording(project, key, source):
    row = project.page(key)
    signature = recording_signature(row)
    directory = project.folder / "clips"
    directory.mkdir(exist_ok=True)
    destination = directory / f"{uuid.uuid4().hex}.wav"
    try:
        shutil.copyfile(source, destination)
        duration = validate(destination)
        with project.db:
            result = project.db.execute("""INSERT INTO clips(message_id,page_offset,signature,path,duration)
                VALUES (?,?,?,?,?)""", (*key, signature, destination.relative_to(project.folder).as_posix(), duration))
        return result.lastrowid
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def write_pack(project, destination, *, speakers=None, keys=None):
    files, skipped = [], []
    for name, source, warning in approved_files(project, speakers, keys):
        if warning:
            skipped.append(warning)
        else:
            files.append((name, source))
    if not files:
        raise ValueError("The selection has no current approved WAVs to export.")
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as handle:
        staging = Path(handle.name)
    try:
        with ZipFile(staging, "w", ZIP_DEFLATED) as archive:
            for name, source in sorted(files):
                archive.write(source, name)
            archive.writestr("INSTALL.txt",
                "Voice2Harkinian pack\n\nOpen Voice2Harkinian Player and choose Install pack ZIP.\n"
                "Select this ZIP, then click Start playback. Missing pages stay silent.\n")
        staging.replace(destination)
    finally:
        staging.unlink(missing_ok=True)
    return len(files), skipped
