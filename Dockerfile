FROM python:3.12-slim-bookworm AS engine
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core fonts-noto-core ca-certificates libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /studio
COPY worker/requirements.txt worker/requirements.txt
RUN pip install --no-cache-dir -r worker/requirements.txt
RUN HF_HUB_DISABLE_XET=1 python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-small', revision='536b0662742c02347bc0e980a01041f333bce120', local_dir='/models/foundry-small', allow_patterns=['*.json','vocabulary.txt','model.bin'])"
RUN python -c "from urllib.request import urlretrieve; import hashlib; p='/models/yamnet.tflite'; urlretrieve('https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite',p); assert hashlib.sha256(open(p,'rb').read()).hexdigest()=='4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf'"
COPY phase0/*.py phase0/
COPY worker/ worker/
ENV HF_HUB_OFFLINE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
USER nobody
RUN PYTHONPATH=worker python -c "from discovery import AudioEvents; from framing import face_detector; assert AudioEvents().interpreter is not None and not face_detector().empty()"
FROM engine AS standalone
USER root
COPY local/ /studio/local/
RUN install -d -o nobody -g nogroup /data
USER nobody
ENV FOUNDRY_WHISPER_MODEL=/models/foundry-small FOUNDRY_YAMNET_MODEL=/models/yamnet.tflite
VOLUME /data
CMD ["python", "-u", "local/studio.py", "--data", "/data", "--no-browser"]

FROM engine AS hosted
CMD ["python", "-u", "worker/run.py"]
