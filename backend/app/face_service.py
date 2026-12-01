"""Face detection (YuNet) + recognition (SFace), pretrained, via OpenCV.

Registered embeddings are cached as one numpy matrix per process and refreshed when
the table changes, so matching many faces against thousands of samples is one matmul.
"""
import threading

import cv2
import numpy as np
from sqlalchemy import func
from sqlalchemy.orm import Session

from .db import Embedding, Person
from .models_dl import get_model

COSINE_THRESHOLD = 0.363  # recommended by the SFace authors


class FaceService:
    def __init__(self):
        self.lock = threading.Lock()
        self.detector = cv2.FaceDetectorYN.create(
            get_model("face_detection_yunet_2023mar.onnx"), "", (320, 320), 0.6, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create(
            get_model("face_recognition_sface_2021dec.onnx"), "")
        self._ver = None
        self._M = np.zeros((0, 128), np.float32)
        self._pids = np.zeros(0, np.int64)
        self._starts = np.zeros(0, np.int64)
        self._people = []  # unique person ids, same order as _starts
        self._names = {}
        self._cache_lock = threading.Lock()

    def detect(self, img):
        h, w = img.shape[:2]
        with self.lock:
            self.detector.setInputSize((w, h))
            _, faces = self.detector.detect(img)
        return [] if faces is None else list(faces)

    def embed(self, img, face):
        with self.lock:
            aligned = self.recognizer.alignCrop(img, face)
            return self.recognizer.feature(aligned).flatten().astype(np.float32)

    def _refresh(self, db: Session):
        ver = tuple(db.query(func.count(Embedding.id), func.max(Embedding.id),
                             func.sum(Embedding.id)).one())
        if ver == self._ver:
            return
        rows = db.query(Embedding.person_id, Embedding.vec).order_by(Embedding.person_id).all()
        if rows:
            M = np.stack([np.frombuffer(v, np.float32) for _, v in rows])
            M = M / (np.linalg.norm(M, axis=1, keepdims=True) + 1e-9)
            pids = np.array([p for p, _ in rows], np.int64)
            uniq, starts = np.unique(pids, return_index=True)
        else:
            M, pids = np.zeros((0, 128), np.float32), np.zeros(0, np.int64)
            uniq, starts = np.zeros(0, np.int64), np.zeros(0, np.int64)
        self._names = {p.id: p.name for p in db.query(Person.id, Person.name)}
        self._M, self._pids, self._people, self._starts, self._ver = M, pids, list(uniq), starts, ver

    def identify_many(self, db: Session, vecs):
        """One-to-one matching: a registered person can be assigned to only one face
        in the image (the best scoring one). Returns [(person_id|None, name|None, score)]."""
        n = len(vecs)
        if n == 0:
            return []
        with self._cache_lock:
            self._refresh(db)
            M, starts, people, names = self._M, self._starts, self._people, self._names
        if len(people) == 0:
            return [(None, None, -1.0)] * n
        V = np.stack(vecs)
        V = V / (np.linalg.norm(V, axis=1, keepdims=True) + 1e-9)
        S = V @ M.T                                   # faces x samples
        best = np.maximum.reduceat(S, starts, axis=1)  # faces x people
        out = [(None, None, float(best[i].max())) for i in range(n)]
        pairs = sorted(((best[i, j], i, j) for i in range(n) for j in range(best.shape[1])
                        if best[i, j] >= COSINE_THRESHOLD), reverse=True)
        used_f, used_p = set(), set()
        for score, i, j in pairs:
            if i in used_f or j in used_p:
                continue
            pid = int(people[j])
            out[i] = (pid, names.get(pid), float(score))
            used_f.add(i)
            used_p.add(j)
        return out

