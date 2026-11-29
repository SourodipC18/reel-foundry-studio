FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /studio
COPY phase0/*.py phase0/
COPY worker/ worker/
USER nobody
CMD ["python","-u","worker/run.py"]
