# Builds the AI model Frigate uses on a graphics card (YOLOv9 small, 320 px), the way docs.frigate.video describes it.
FROM python:3.11 AS build
RUN apt-get update && apt-get install --no-install-recommends -y cmake libgl1 && rm -rf /var/lib/apt/lists/*
WORKDIR /yolov9
ADD https://github.com/WongKinYiu/yolov9.git .
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu "torch==2.5.1+cpu" "torchvision==0.20.1+cpu" \
 && grep -viE '^(torch|torchvision|tensorboard|thop|gitpython)' requirements.txt > req.txt \
 && pip install --no-cache-dir -r req.txt gitpython thop "setuptools<81" "onnx==1.18.0" onnxruntime "onnx-simplifier==0.4.*"
ADD https://github.com/WongKinYiu/yolov9/releases/download/v0.1/yolov9-s-converted.pt yolov9-s.pt
RUN sed -i "s/ckpt = torch.load(attempt_download(w), map_location='cpu')/ckpt = torch.load(attempt_download(w), map_location='cpu', weights_only=False)/g" models/experimental.py
RUN python3 export.py --weights ./yolov9-s.pt --imgsz 320 --simplify --include onnx
FROM scratch
COPY --from=build /yolov9/yolov9-s.onnx /yolov9-s-320.onnx
