FROM ghcr.io/astral-sh/uv:0.13.4@sha256:9f130421e930bfbdc563c00740466603f8723158e90297d07957c2294640262b AS uv
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git socat \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 guixu
COPY --from=uv /uv /usr/local/bin/uv

USER guixu
WORKDIR /home/guixu/app
ENV UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 PYTHONDONTWRITEBYTECODE=1 \
    PATH="/home/guixu/app/.venv/bin:${PATH}"

# Keep the pinned EELS checkout, including .git, for the runtime revision checks.
# Normalize Windows line endings only in the image.
COPY --chown=guixu:guixu scripts/setup_eels.sh scripts/
RUN sed -i 's/\r$//' scripts/setup_eels.sh && sh scripts/setup_eels.sh
# Each transition starts a new Python process. Cache imports before the filesystem
# becomes read-only, including EELS's two editable packages.
RUN .guixu/eels/.venv/bin/python -I -m compileall -q -j 2 \
    .guixu/eels/.venv/lib .guixu/eels/src .guixu/eels/packages/testing/src

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src/guixu/ src/guixu/
RUN uv sync --locked --no-dev
COPY fixtures/mainnet/ fixtures/mainnet/

# Keep guixu.web on loopback. Forward raw TCP without rewriting Host or Origin.
# Publish only as 127.0.0.1:8765:8080 on the host.
EXPOSE 8080
CMD ["sh", "-c", "socat TCP4-LISTEN:8080,reuseaddr,fork TCP4:127.0.0.1:8765 & exec python -m guixu.web"]
