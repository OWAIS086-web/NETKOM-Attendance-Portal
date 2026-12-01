"""Downloads pretrained model files on first start."""
import urllib.request
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
MODELS_DIR.mkdir(exist_ok=True)

URLS = {
    "face_detection_yunet_2023mar.onnx":
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx":
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
    "safety_yolo11m.pt":
        "https://huggingface.co/wesjos/Yolo-hard-hat-safety-vest/resolve/main/yolo11m_safety.pt",
    "ppe_yolov8m.pt":
        "https://huggingface.co/keremberke/yolov8m-protective-equipment-detection/resolve/main/best.pt",
}


def get_model(name: str) -> str:
    path = MODELS_DIR / name
    if not path.exists() or path.stat().st_size == 0:
        print(f"Downloading {name} ...")
        tmp = path.with_suffix(path.suffix + ".part")
        urllib.request.urlretrieve(URLS[name], tmp)
        tmp.replace(path)
    return str(path)

