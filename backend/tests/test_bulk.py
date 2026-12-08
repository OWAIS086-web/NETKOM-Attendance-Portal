import io
import zipfile

import pytest
from fastapi import HTTPException

from app import bulk_register as B


@pytest.mark.parametrize("fname, expected", [
    ("Aamir_Shehzad-20023058796914.jpg", ("Aamir Shehzad", "20023058796914")),
    ("Hubesh_Laxman_Gavali-NK002101.jpeg", ("Hubesh Laxman Gavali", "NK002101")),
    ("Qazi_Mubeen_Ahmed-NK-0042.JPG", ("Qazi Mubeen Ahmed", "NK-0042")),
    ("folder/sub/AL_REEM_ALI-123.png", ("AL REEM ALI", "123")),
    ("folder\\win\\Yasir_Munawar-OT1.jpg", ("Yasir Munawar", "OT1")),
    ("NoIdHere.jpg", None),
    ("-123.jpg", None),
    ("Name-.jpg", None),
])
def test_parse_filename(fname, expected):
    assert B.parse_filename(fname) == expected


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries:
            z.writestr(name, data)
    return buf.getvalue()


def test_zip_is_expanded_and_junk_skipped():
    z = _zip([("people/A_B-1.jpg", b"x"), ("__MACOSX/people/._A_B-1.jpg", b"x"),
              ("people/.DS_Store", b"x"), ("people/readme.txt", b"x"), ("people/", b"")])
    out = list(B._iter_images([("all.zip", z), ("C_D-2.png", b"y"), ("notes.pdf", b"z")]))
    assert [(n, e) for n, _, e in out] == [("A_B-1.jpg", None), ("C_D-2.png", None),
                                           ("notes.pdf", "Not an image (jpg, jpeg, png, webp)")]


def test_bad_zip_reported():
    out = list(B._iter_images([("broken.zip", b"not a zip")]))
    assert out[0][2] == "Not a valid zip file"


def test_too_many_files(monkeypatch):
    monkeypatch.setattr(B, "MAX_FILES", 2)
    with pytest.raises(HTTPException):
        list(B._iter_images([(f"A-{i}.jpg", b"x") for i in range(3)]))
