"""PPE check, all from pretrained detectors except the blue shirt.

- Persons (with silhouette masks): YOLOv8s-seg (COCO).
- Helmet and safety jacket (hi-vis vest): YOLO11m trained on hat/nohat/vest/novest
  (wesjos/Yolo-hard-hat-safety-vest, Hugging Face).
- Safety shoes (and a second helmet opinion): YOLOv8m PPE model (keremberke, Hugging Face).
- Blue uniform shirt: no pretrained class exists, so colour is checked on the person's own
  pixels (silhouette), excluding skin and the area covered by a vest.

Every detection is assigned to exactly one person, so people standing close together
do not share each other's helmets or vests.
"""
import os
import threading

import cv2
import numpy as np
from ultralytics import YOLO

from .models_dl import get_model

CONF = 0.35
MAX_IMGSZ = 1280
# Footwear is judged more leniently than the other PPE: any closed work shoe, boot or sneaker
# should count. The model is unsure about shoes it was not trained on, so it only needs a weak
# "shoes" detection, as long as it is not clearly saying "no shoes" instead.
SHOES_CONF = float(os.getenv("SHOES_CONF", "0.15"))
NO_SHOES_MARGIN = float(os.getenv("NO_SHOES_MARGIN", "0.8"))
SHOE_CLASSES = ("shoes", "no_shoes")
OTHER_MIN_CONF = 0.25     # every other class keeps the original detection threshold


def shoes_ok(shoes: float, no_shoes: float) -> bool:
    """shoes / no_shoes are the best detection scores inside the person's feet area."""
    return shoes >= SHOES_CONF and shoes >= no_shoes * NO_SHOES_MARGIN


def imgsz_for(img):
    """Never upscale: small images at 640, large ones up to 1280 for small/distant people."""
    side = max(img.shape[:2])
    return int(min(MAX_IMGSZ, max(640, -(-side // 32) * 32)))
# class -> (name, vertical band of the person box where it must be)
BANDS = {"hat": (0, 0.35), "nohat": (0, 0.35), "helmet": (0, 0.35), "no_helmet": (0, 0.35),
         "vest": (0.1, 0.7), "novest": (0.1, 0.7), "shoes": (0.7, 1.0), "no_shoes": (0.7, 1.0)}


class PPEService:
    def __init__(self):
        self.lock = threading.Lock()  # ultralytics models are not thread-safe
        self.person_model = YOLO("yolov8s-seg.pt")  # auto-downloaded by ultralytics
        self.safety_model = YOLO(get_model("safety_yolo11m.pt"))
        self.ppe_model = YOLO(get_model("ppe_yolov8m.pt"))

    def persons(self, img):
        """Returns [(box, mask)]; mask is a full-image uint8 person silhouette."""
        with self.lock:
            res = self.person_model.predict(img, classes=[0], conf=0.35, imgsz=imgsz_for(img), verbose=False)[0]
        out = []
        for i, b in enumerate(res.boxes.xyxy.cpu().numpy()):
            mask = np.zeros(img.shape[:2], np.uint8)
            if res.masks is not None:
                cv2.fillPoly(mask, [res.masks.xy[i].astype(np.int32)], 1)
            else:
                x1, y1, x2, y2 = [int(v) for v in b]
                mask[y1:y2, x1:x2] = 1
            out.append((list(map(float, b)), mask))
        return out

    def _dets(self, model, img, multi_scale=False, conf=0.25):
        """Detections at the image's own size; with multi_scale also at 640 px.
        The hat/vest model gives different answers at different sizes (e.g. a white helmet
        at night: 'hat' at 640, 'nohat' at 1280), so both opinions are collected and
        conflicts are settled later by the head-colour check."""
        sizes = {imgsz_for(img)} | ({640} if multi_scale else set())
        out = []
        for sz in sorted(sizes):
            with self.lock:
                res = model.predict(img, conf=conf, imgsz=sz, verbose=False)[0]
            out += [(res.names[int(c)], float(s), list(map(float, b)))
                    for b, c, s in zip(res.boxes.xyxy.cpu().numpy(),
                                       res.boxes.cls.cpu().numpy(),
                                       res.boxes.conf.cpu().numpy())]
        return out

    @staticmethod
    def blue_shirt(img, box, mask, vest_boxes):
        x1, y1, x2, y2 = [int(v) for v in box]
        h, w = y2 - y1, x2 - x1
        band = np.zeros_like(mask)
        band[y1 + int(h * 0.15): y1 + int(h * 0.55), x1:x2] = 1
        region = (mask & band).astype(bool)
        for vb in vest_boxes:
            vx1, vy1, vx2, vy2 = [int(v) for v in vb]
            region[vy1:vy2, vx1:vx2] = False
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        blue = (H >= 85) & (H <= 130) & (S >= 80) & (V >= 60)  # includes cyan/teal
        skin = (H <= 22) & (S >= 30) & (S <= 170) & (V >= 70)
        valid = region & ~skin
        n = int(valid.sum())
        if n < 0.02 * w * h:
            return False
        nb = int((blue & valid).sum())
        return nb >= 0.01 * w * h and nb / n >= 0.30

    @staticmethod
    def looks_like_helmet(img, box):
        """Hard hats are bright solid colours (orange, yellow, red, blue...) or white; hair is
        dark and skin is mid-saturation orange. Checks the upper half of the head box."""
        if box is None:
            return False
        x1, y1, x2, y2 = [int(v) for v in box]
        crop = img[max(0, y1): y1 + max(1, (y2 - y1) // 2), max(0, x1): x2]
        if crop.size == 0:
            return False
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        coloured = (S >= 170) & (V >= 120)
        coloured |= (H > 22) & (S >= 100) & (V >= 120)   # yellow / green / blue shells
        white = (S <= 45) & (V >= 170)
        return float((coloured | white).mean()) >= 0.40

    def analyze(self, img, people):
        """people: [(box, mask)] -> [{'helmet','safety_shoes','safety_jacket','blue_shirt'}]"""
        if not people:
            return []
        safety = self._dets(self.safety_model, img, multi_scale=True)
        # Ask the model for weak shoe detections too, but keep the old threshold for all other classes.
        ppe = [d for d in self._dets(self.ppe_model, img, conf=min(SHOES_CONF, OTHER_MIN_CONF))
               if d[0] in SHOE_CLASSES or d[1] >= OTHER_MIN_CONF]
        owned = [dict() for _ in people]       # person -> class -> best conf
        vests = [[] for _ in people]
        head_box = [(None, 0.0) for _ in people]
        for n, s, b in safety + ppe:
            band = BANDS.get(n)
            if band is None:
                continue
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            best, best_d = None, 1e9
            for i, (box, _) in enumerate(people):
                bw, bh = box[2] - box[0], box[3] - box[1]
                if (box[0] <= cx <= box[2]
                        and box[1] + bh * band[0] <= cy <= box[1] + bh * band[1]):
                    d = abs(cx - (box[0] + box[2]) / 2) / max(bw, 1)
                    if d < best_d:
                        best, best_d = i, d
            if best is None:
                continue
            owned[best][n] = max(owned[best].get(n, 0.0), s)
            if n in ("hat", "helmet", "nohat", "no_helmet") and s > head_box[best][1]:
                head_box[best] = (b, s)
            if n == "vest" and s >= CONF:
                vests[best].append(b)
        results = []
        for i, (box, mask) in enumerate(people):
            o = owned[i]
            g = lambda *names: max((o.get(n, 0.0) for n in names), default=0.0)
            hat, nohat = g("hat", "helmet"), g("nohat", "no_helmet")
            vest, novest = g("vest"), g("novest")
            shoes, noshoes = g("shoes"), g("no_shoes")
            helmet = hat >= CONF and hat > nohat
            if hat >= CONF and abs(hat - nohat) < 0.15:   # model unsure: check the head colour
                helmet = self.looks_like_helmet(img, head_box[i][0])
            results.append({
                "helmet": bool(helmet),
                "safety_shoes": bool(shoes_ok(shoes, noshoes)),
                "safety_jacket": bool(vest >= CONF and vest > novest),
                "blue_shirt": bool(self.blue_shirt(img, box, mask, vests[i])),
            })
        return results

