# ZimRose images.
#   default target: the package with all extras except Chromium, plus oxipng and openssl
#   --target render: the same plus Playwright's Chromium, for `zimrose inspect render`
# Use:  docker run --rm -v <folder>:/w <image> zimrose inspect info /w/in.zim

ARG PYTHON_VERSION=3.12
ARG OXIPNG_VERSION=10.2.1

FROM rust:1-slim AS oxipng
ARG OXIPNG_VERSION
RUN cargo install oxipng --version "${OXIPNG_VERSION}" --locked --root /opt/oxipng

FROM python:${PYTHON_VERSION}-slim AS base
COPY --from=oxipng /opt/oxipng/bin/oxipng /usr/local/bin/oxipng
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
RUN pip install "/src[warc]" && rm -rf /src && zimrose --version && oxipng --version && openssl version
WORKDIR /w
CMD ["zimrose", "--help"]

# The -render image: Playwright (the version range of the render extra) and its Chromium.
FROM base AS render
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 \
 && pip install "playwright>=1.45" \
 && playwright install --with-deps --only-shell chromium \
 && rm -rf /var/lib/apt/lists/* \
 && python -c "from playwright.sync_api import sync_playwright as s; p = s().start(); b = p.chromium.launch(); print('chromium', b.version); b.close(); p.stop()"

# The default image comes last, so a plain `docker build` makes it.
FROM base AS default
