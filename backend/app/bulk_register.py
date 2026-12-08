"""Bulk registration from a zip file or a folder of photos.

File name convention: <Name_With_Underscores>-<EmployeeID>.<jpg|jpeg|png|webp>
e.g. Aamir_Shehzad-20023058796914.jpg -> name "Aamir Shehzad", employee code "20023058796914".
Everything before the first "-" is the name, everything after it is the ID.

Existing people are matched by employee code (a new photo is added as another face sample);
otherwise a new person is created. Each file is reported back individually.
"""
import io
import os
import re
import zipfile
from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func
from sqlalchemy.orm import Session

from .config import MAX_IMAGE_BYTES
from .db import WORK_LOCATIONS, Embedding, Person, PersonPhoto, get_db
from .pipeline import decode_image, faces
from .security import current_hr

router = APIRouter(tags=["people"])

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
MAX_FILES = int(os.getenv("BULK_MAX_FILES", "2000"))
MAX_TOTAL_BYTES = int(os.getenv("BULK_MAX_MB", "1024")) * 1024 * 1024


def parse_filename(filename: str):
    """'Aamir_Shehzad-20023058796914.jpg' -> ('Aamir Shehzad', '20023058796914'). None if not valid."""
    stem = PurePosixPath(filename.replace("\\", "/")).stem
    if "-" not in stem:
        return None
    raw_name, code = stem.split("-", 1)
    name = re.sub(r"\s+", " ", raw_name.replace("_", " ")).strip()
    code = code.strip()
    if not name or not code or len(name) > 100 or len(code) > 50:
        return None
    return name, code


def _iter_images(uploads: list[tuple[str, bytes]]):
    """Yield (filename, bytes) for every image, expanding zip files. Guards against zip bombs."""
    total = 0
    count = 0
    for fname, data in uploads:
        if fname.lower().endswith(".zip"):
            try:
                zf = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile:
                yield fname, None, "Not a valid zip file"
                continue
            with zf:
                for info in zf.infolist():
                    base = PurePosixPath(info.filename).name
                    if info.is_dir() or base.startswith(".") or "__MACOSX" in info.filename:
                        continue
                    if PurePosixPath(base).suffix.lower() not in IMAGE_EXT:
                        continue
                    count += 1
                    if count > MAX_FILES:
                        raise HTTPException(413, f"Too many files (max {MAX_FILES})")
                    if info.file_size > MAX_IMAGE_BYTES:
                        yield base, None, "Image too large"
                        continue
                    total += info.file_size
                    if total > MAX_TOTAL_BYTES:
                        raise HTTPException(413, "Upload too large")
                    yield base, zf.read(info), None
        else:
            base = PurePosixPath(fname.replace("\\", "/")).name
            if PurePosixPath(base).suffix.lower() not in IMAGE_EXT:
                yield base, None, "Not an image (jpg, jpeg, png, webp)"
                continue
            count += 1
            if count > MAX_FILES:
                raise HTTPException(413, f"Too many files (max {MAX_FILES})")
            yield base, data, None


def _register_one(db: Session, name: str, code: str, data: bytes, location: str):
    from .main import face_thumbnail  # avoid an import cycle
    img = decode_image(data)
    found = faces.detect(img)
    if not found:
        return "failed", "No face found", None
    # ID / passport scans can show a second, smaller copy of the face: use the largest one.
    face = max(found, key=lambda f: float(f[2]) * float(f[3]))
    vec = faces.embed(img, face)
    person = db.query(Person).filter(Person.employee_code == code).first()
    created = person is None
    if created:
        person = Person(name=name, employee_code=code, work_location=location)
        db.add(person)
        db.flush()
    else:
        person.work_location = location
    db.add(Embedding(person_id=person.id, vec=vec.tobytes()))
    thumb = face_thumbnail(img, face)
    if thumb is not None:
        if person.photo:
            person.photo.jpeg = thumb
        else:
            db.add(PersonPhoto(person_id=person.id, jpeg=thumb))
    db.commit()
    note = "" if len(found) == 1 else f"{len(found)} faces found, used the largest"
    return ("created" if created else "updated"), note, person.id


@router.post("/api/register/bulk")
async def register_bulk(files: list[UploadFile] = File(...), work_location: str = Form("inside"),
                        db: Session = Depends(get_db),
                        _=Depends(current_hr)):
    """Upload a zip and/or many image files named Name_Surname-EmployeeID.jpg.
    work_location ('inside' office / 'outside' site) is applied to every person in the batch."""
    location = work_location.strip().lower()
    if location not in WORK_LOCATIONS:
        raise HTTPException(400, "work_location must be 'inside' or 'outside'")
    uploads = []
    size = 0
    for f in files:
        data = await f.read()
        size += len(data)
        if size > MAX_TOTAL_BYTES:
            raise HTTPException(413, "Upload too large")
        uploads.append((f.filename or "", data))

    results = []
    for fname, data, error in _iter_images(uploads):
        row = {"file": fname, "name": None, "employee_code": None, "person_id": None}
        parsed = parse_filename(fname) if error is None else None
        if error:
            row.update(status="failed", detail=error)
        elif parsed is None:
            row.update(status="failed", detail="File name must be Name_Surname-EmployeeID.jpg")
        else:
            row["name"], row["employee_code"] = parsed
            try:
                status, detail, pid = await run_in_threadpool(_register_one, db, *parsed, data, location)
                row.update(status=status, detail=detail, person_id=pid)
            except HTTPException as exc:
                db.rollback()
                row.update(status="failed", detail=str(exc.detail))
            except Exception as exc:  # one bad file must not stop the whole batch
                db.rollback()
                row.update(status="failed", detail=f"Error: {exc.__class__.__name__}")
        results.append(row)

    summary = {k: sum(1 for r in results if r["status"] == k) for k in ("created", "updated", "failed")}
    total = db.query(func.count(Person.id)).scalar()
    return {"summary": {**summary, "files": len(results), "people_total": total}, "results": results}
