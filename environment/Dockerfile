# syntax=docker/dockerfile:1
FROM rust:1.80-bookworm@sha256:d22d8938f0403ee31c118b5bf2162b883313dd7f387f859d9f2accd7c884c385

# Eclipse Temurin 11 JRE, pinned by release URL and SHA-256.
ARG JRE11_URL=https://github.com/adoptium/temurin11-binaries/releases/download/jdk-11.0.33.1%2B1/OpenJDK11U-jre_x64_linux_hotspot_11.0.33.1_1.tar.gz
ARG JRE11_SHA256=e32167b352a56497b0ac401409321c00948e0a4131d9d1f92abf0f901e7bf62d
# Optional crates.io sparse mirror used only while building the image (e.g. https://rsproxy.cn/index/).
# Leave empty to fetch from the official crates.io index. The runtime container never needs it.
ARG CRATES_MIRROR=

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl python3 postgresql-client default-mysql-client procps \
 && rm -rf /var/lib/apt/lists/* \
 && curl -fsSL -o /tmp/jre11.tar.gz "$JRE11_URL" \
 && echo "$JRE11_SHA256  /tmp/jre11.tar.gz" | sha256sum -c - \
 && mkdir -p /opt/jre11 \
 && tar -xzf /tmp/jre11.tar.gz -C /opt/jre11 --strip-components=1 \
 && rm -f /tmp/jre11.tar.gz \
 && ln -sf /opt/jre11/bin/java /usr/local/bin/java \
 && java -version

WORKDIR /app

# Step 1: workspace manifests only, so the dependency layer is cached across source edits.
COPY workspace/Cargo.toml workspace/Cargo.lock /app/rakeloom/
COPY workspace/crates/common/Cargo.toml /app/rakeloom/crates/common/Cargo.toml
COPY workspace/crates/arrivald/Cargo.toml /app/rakeloom/crates/arrivald/Cargo.toml
COPY workspace/crates/yardd/Cargo.toml /app/rakeloom/crates/yardd/Cargo.toml
COPY workspace/crates/cutoverd/Cargo.toml /app/rakeloom/crates/cutoverd/Cargo.toml
# Cargo needs a target file to parse each member manifest during vendor; real sources arrive later.
RUN mkdir -p /app/rakeloom/crates/common/src /app/rakeloom/crates/arrivald/src /app/rakeloom/crates/yardd/src /app/rakeloom/crates/cutoverd/src \
 && touch /app/rakeloom/crates/common/src/lib.rs /app/rakeloom/crates/arrivald/src/main.rs /app/rakeloom/crates/yardd/src/main.rs /app/rakeloom/crates/cutoverd/src/main.rs

# Pre-vendored crates are optional: place `cargo vendor --locked` output (plus the committed
# .keep file) in environment/vendor/ to build the image with no crates.io access at all.
COPY vendor/ /build-vendor/
RUN set -e; cd /app/rakeloom; \
    if [ "$(ls -A /build-vendor | grep -v '^\.keep$' | wc -l)" -gt 0 ]; then \
      mkdir -p /opt/rakeloom-vendor && cp -a /build-vendor/. /opt/rakeloom-vendor/ && rm -f /opt/rakeloom-vendor/.keep; \
    elif [ -n "$CRATES_MIRROR" ]; then \
      printf '[source.crates-io]\nreplace-with = "rakeloom-mirror"\n[source.rakeloom-mirror]\nregistry = "sparse+%s"\n' "$CRATES_MIRROR" > /tmp/rakeloom-mirror.toml; \
      CARGO_HOME=/tmp/rakeloom-build-cargo cargo --config /tmp/rakeloom-mirror.toml vendor --locked /opt/rakeloom-vendor > /dev/null; \
    else \
      cargo vendor --locked /opt/rakeloom-vendor > /dev/null; \
    fi; \
    rm -rf /build-vendor

# Step 2: application sources, fixtures, run scripts and the legacy fat jar.
COPY workspace/ /app/rakeloom/
COPY fixtures/ /app/fixtures/
COPY bin/ /app/bin/
COPY legacy/yard-monolith.jar /app/legacy/yard-monolith.jar

# Prebuild the workspace binaries so the container boots and rebuilds with no network.
RUN cd /app/rakeloom && cargo build --offline 2>&1 | tail -n 4

RUN useradd --create-home --uid 10001 solver \
 && mkdir -p /app/logs /app/run /logs/verifier \
 && chmod +x /app/bin/*.sh \
 && chown -R solver:solver /app /opt/rakeloom-vendor /logs

USER solver
ENV HOME=/home/solver
ENV RAKELOOM_SELF_HOST=main
WORKDIR /app
CMD ["/app/bin/entrypoint.sh"]