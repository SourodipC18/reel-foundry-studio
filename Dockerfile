FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core ca-certificates libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /studio
COPY worker/requirements.txt worker/requirements.txt
RUN pip install --no-cache-dir -r worker/requirements.txt
RUN HF_HUB_DISABLE_XET=1 python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-tiny', revision='d90ca5fe260221311c53c58e660288d3deb8d356', local_dir='/models/foundry-tiny', allow_patterns=['*.json','vocabulary.txt','model.bin'])"
COPY phase0/*.py phase0/
COPY worker/ worker/
ENV HF_HUB_OFFLINE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
USER nobody
CMD ["python","-u","worker/run.py"]
