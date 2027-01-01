# SPDX-License-Identifier: Apache-2.0
FROM ubuntu:24.04 AS base

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 python3-cryptography ipmitool openssh-client openssl tini tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --create-home --shell /usr/sbin/nologin fan \
 && install -d -o fan -g fan -m 700 /data

COPY LICENSE NOTICE /app/
COPY rackbreeze /app/rackbreeze

WORKDIR /app
USER fan
VOLUME /data
EXPOSE 8443
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
HEALTHCHECK --interval=60s --timeout=5s CMD ["python3", "-c", "import socket; socket.create_connection(('127.0.0.1', 8443), 3)"]
ENTRYPOINT ["tini", "--", "python3", "-m", "rackbreeze", "--serve", "--data", "/data"]

# With the op command of 1Password, for passwords that come from there. Build it with --target with-1password
FROM base AS with-1password
COPY --from=1password/op:2 /usr/local/bin/op /usr/local/bin/op

# The default, without op
FROM base
