# 3D Creative: FastAPI + web UI + headless Blender (Eevee via EGL) + ffmpeg.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --silent
COPY web/ ./
RUN npm run build --silent

FROM python:3.12-slim-bookworm
ARG BLENDER_VERSION=5.3.0
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 \
    BLENDER_BIN=/opt/blender/blender HF_HOME=/models STUDIO_PROJECTS_DIR=/app/projects \
    STUDIO_TERMINAL=1

# Blender's runtime libraries, Mesa EGL for /dev/dri (or CPU) rendering, ffmpeg, fonts.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg curl xz-utils unzip ca-certificates fontconfig \
      libegl1 libegl-mesa0 libgl1 libgl1-mesa-dri libglx-mesa0 libgbm1 \
      libx11-6 libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libsm6 libice6 libxext6 \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL "https://download.blender.org/release/Blender${BLENDER_VERSION%.*}/blender-${BLENDER_VERSION}-linux-x64.tar.xz" \
      | tar -xJ -C /opt && mv /opt/blender-${BLENDER_VERSION}-linux-x64 /opt/blender

WORKDIR /app
COPY pyproject.toml ./
COPY studio/ studio/
COPY blender/ blender/
RUN pip install --no-cache-dir -e . \
 && curl -fsSL -o /tmp/inter.zip https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip \
 && unzip -q -j /tmp/inter.zip extras/ttf/Inter-Regular.ttf extras/ttf/Inter-Bold.ttf LICENSE.txt -d blender/fonts \
 && rm /tmp/inter.zip
COPY --from=web /web/dist web/dist

EXPOSE 8000
CMD ["studio", "serve", "--host", "0.0.0.0", "--port", "8000"]
