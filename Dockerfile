# ── Stage 1: Node.js binary source ────────────────────────────────────────────
# Frontend is built and served by Vercel. This stage only supplies the Node.js
# runtime binaries needed by the Python backend at runtime.
FROM node:20-slim AS frontend

# ── Stage 2: Multi-runtime backend (Python 3.11 + Node.js 20 LTS) ─────────────
FROM python:3.11-slim AS backend
WORKDIR /app

# Copy Node.js binaries from the pinned node:20-slim image used in stage 1.
# This avoids the supply-chain risk of curl | bash (NodeSource setup script).
COPY --from=frontend /usr/local/bin/node /usr/local/bin/node
COPY --from=frontend /usr/local/lib/node_modules /usr/local/lib/node_modules
# npm/npx in the node image are *symlinks* into node_modules/npm/bin. COPY
# dereferences a symlink source, so copying /usr/local/bin/npm produced a
# plain copy of npm-cli.js that resolved its own modules from /usr/local/bin
# and crashed in node:internal/modules/cjs/loader (Settings → System showed
# that error for npm, and npx was missing). Recreate the links instead, and
# fail the build if either doesn't run.
RUN ln -sf ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && node --version && npm --version && npx --version

# Install system deps in a single layer:
#   - gcc / libpq-dev: needed to build asyncpg (C extension)
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        gcc libpq-dev ffmpeg fonts-dejavu-core espeak-ng libcairo2 \
    && pip install --upgrade pip --quiet \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies (own layer — cached unless requirements change)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y --auto-remove gcc libpq-dev 2>/dev/null || true

# Flow Video: MiDaS v2.1 small depth model (MIT licence), checksum-verified.
ENV FLOW_MODEL_DIR=/app/models
RUN mkdir -p /app/models && python -c "import hashlib,urllib.request; \
u='https://github.com/isl-org/MiDaS/releases/download/v2_1/model-small.onnx'; \
d=urllib.request.urlopen(u, timeout=120).read(); \
assert hashlib.sha256(d).hexdigest()=='2d8c6cb8f415229daf1eb041024208e2608c9f98e17c81cc7c6ecb449c56fd58', 'MiDaS checksum mismatch'; \
open('/app/models/midas_small.onnx','wb').write(d)"
# Flow Video: Real-ESRGAN general x4v3 weights (BSD-3-Clause), checksum-verified.
RUN python -c "import hashlib,urllib.request; \
u='https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth'; \
d=urllib.request.urlopen(u, timeout=120).read(); \
assert hashlib.sha256(d).hexdigest()=='8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292', 'Real-ESRGAN checksum mismatch'; \
open('/app/models/realesr-general-x4v3.pth','wb').write(d)"

# Flow Video: clear Arabic voice (ClArTTS dataset, CC BY 4.0), checksum-verified.
ENV FLOW_VOICE_MODEL=/app/models/ar_JO-clartts-medium.ort
RUN python -c "import hashlib,urllib.request; \
b='https://huggingface.co/rhasspy/piper-voices/resolve/6f75de497640247e030d7607ac2a5fe335b6f8e9/ar/ar_JO/clartts/medium/ar_JO-clartts-medium.onnx'; \
f={'.json':'45a33261eefcb92547bda8a2dd3b3071dc3be1b55a9bdaed266a0dd2deb189bd','':'51b34b7b88800a6c76ec6e7ea9a6f968b7c8a76803ca7cf4410b0fc801bc8a09'}; \
g=lambda s: urllib.request.urlopen(b+s, timeout=300).read(); \
d={s:g(s) for s in f}; \
assert all(hashlib.sha256(d[s]).hexdigest()==h for s,h in f.items()), 'Arabic voice checksum mismatch'; \
[open('/app/models/ar_JO-clartts-medium.onnx'+s,'wb').write(v) for s,v in d.items()]"
# The .ort form is read from disk instead of copied into memory (the server is small).
RUN cd /app/models && python -m onnxruntime.tools.convert_onnx_models_to_ort ar_JO-clartts-medium.onnx --optimization_style Fixed \
    && mv ar_JO-clartts-medium.onnx.json ar_JO-clartts-medium.ort.json \
    && rm -f ar_JO-clartts-medium.onnx *.required_operators.config

# Copy application code
COPY main.py .
COPY app_main.py .
COPY app ./app
COPY .agents/skills ./.agents/skills
COPY migrations ./migrations

# The Arabic voice must really speak in this image, or the build fails.
RUN echo "مرحبا بكم" | python -I app/cinema/neural_voice.py "$FLOW_VOICE_MODEL" /tmp/voice.wav \
    && test "$(stat -c%s /tmp/voice.wav)" -gt 20000 && rm /tmp/voice.wav

# ── Build-time assertion: fail immediately if migrations package is missing ────
# This turns a silent runtime ModuleNotFoundError into a hard build failure so
# Render never promotes a broken image to production.
RUN python -c "import migrations; print('migrations package:', migrations.__file__)" \
 && python -c "from migrations.versions.app_builder_schema import upgrade; print('MIGRATIONS IMPORT OK')" \
 && python -c "from migrations.versions.app_builder_async_schema import upgrade; print('MIGRATIONS ASYNC IMPORT OK')" \
 && test -f /app/migrations/__init__.py \
 && test -f /app/migrations/versions/__init__.py \
 && test -f /app/migrations/versions/app_builder_schema.py \
 && test -f /app/migrations/versions/app_builder_async_schema.py

# Create runtime directories and a non-root user for security.
# Running as root in production is a security risk — if the app is compromised,
# the attacker has root inside the container.
RUN mkdir -p workspaces dist_packages \
    && groupadd -r flow \
    && useradd -r -g flow -u 1001 --no-create-home flow \
    && chown -R flow:flow /app

USER flow

EXPOSE 8000

# Docker-level health check (belt-and-suspenders alongside Render's /health check).
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:${PORT:-8000}/health')" \
    || exit 1

# Use uvicorn directly (better signal handling than python main.py). `exec`
# replaces the shell, so no second process keeps the server's environment.
CMD ["sh", "-c", "exec uvicorn app_main:app --host 0.0.0.0 --port ${PORT:-8000}"]
