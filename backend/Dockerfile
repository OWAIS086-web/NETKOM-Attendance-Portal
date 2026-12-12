FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgl1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r requirements.txt
COPY app ./app
# Bake pretrained models into the image so containers start fast and work offline.
RUN python -c "from app.models_dl import URLS, get_model; [get_model(n) for n in URLS]; from ultralytics import YOLO; YOLO('yolov8s-seg.pt'); YOLO('yolov8n-pose.pt')"
ENV DATA_DIR=/data
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WORKERS:-2}"]
