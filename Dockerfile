FROM python:3.13-slim-bookworm
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends git curl ca-certificates && rm -rf /var/lib/apt/lists/*
RUN set -eu; case "$TARGETARCH" in amd64) hash=2f92b904ecf35b607e44dc5c39229173af69c54f1183e8d709f1773540cdcf3b;; arm64) hash=4ce9446a68edc13202b76c84a47d66fb3dad2787b6464c9522a108faf9c1c608;; *) exit 1;; esac; \
    curl -fsSL --retry 3 "https://github.com/gastownhall/beads/releases/download/v1.3.0/beads_1.3.0_linux_${TARGETARCH}.tar.gz" -o /tmp/bd.tgz && \
    echo "$hash  /tmp/bd.tgz" | sha256sum -c - && tar xzf /tmp/bd.tgz -C /tmp && install "$(find /tmp -type f -name bd | head -1)" /usr/local/bin/bd && rm -rf /tmp/beads* /tmp/bd.tgz && bd version
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
ARG CHARTER_UID=1000
ARG CHARTER_GID=1000
RUN (getent group "$CHARTER_GID" || groupadd -g "$CHARTER_GID" charter) && \
    useradd -m -u "$CHARTER_UID" -g "$CHARTER_GID" charter && mkdir /data && chown charter /data
COPY app.py auth.py beads.py engagements.py errors.py ids.py importer.py meetings.py notes.py storage.py urls.py workspace.py workspaces.py wsgi.py ./
COPY seed seed
COPY web web
COPY templates templates
COPY static static
ENV CHARTER_DATA=/data
USER charter
EXPOSE 8080
CMD ["gunicorn","--no-control-socket","--bind","0.0.0.0:8080","--workers","1","--threads","4","--timeout","120","wsgi:app"]
