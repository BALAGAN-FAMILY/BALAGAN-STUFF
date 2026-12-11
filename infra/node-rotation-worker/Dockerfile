FROM python:3.12-slim-bookworm
ARG TARGETARCH=amd64
ARG TERRAFORM_VERSION=1.12.2
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip openssh-client \
    && rm -rf /var/lib/apt/lists/*
# Pin both supported architectures against the official release SHA256SUMS.
RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) expected=1eaed12ca41fcfe094da3d76a7e9aa0639ad3409c43be0103ee9f5a1ff4b7437 ;; \
      arm64) expected=f8a0347dc5e68e6d60a9fa2db361762e7943ed084a773f28a981d988ceb6fdc9 ;; \
      *) exit 1 ;; esac; \
    test "$TERRAFORM_VERSION" = 1.12.2; \
    curl --fail --silent --show-error --location "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_${TARGETARCH}.zip" -o /tmp/terraform.zip; \
    echo "$expected  /tmp/terraform.zip" | sha256sum -c -; \
    unzip /tmp/terraform.zip terraform -d /usr/local/bin; rm /tmp/terraform.zip
COPY core/control-plane /app/core/control-plane
COPY infra/node-rotation-worker/requirements.txt /app/rotation-requirements.txt
RUN pip install --no-cache-dir ./core/control-plane -r /app/rotation-requirements.txt
COPY infra/terraform/cloudcore /app/infra/terraform/cloudcore
COPY nodes/ansible/rotation /app/nodes/ansible/rotation
COPY infra/node-rotation-worker /app/infra/node-rotation-worker
COPY tests/e2e/rotation_worker_rehearsal.py /app/tests/e2e/rotation_worker_rehearsal.py
COPY tests/e2e/rotation_disk_clone_rehearsal.py /app/tests/e2e/rotation_disk_clone_rehearsal.py
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# SSH has remote root privileges. No Docker socket or local privileged mode needed.
ENTRYPOINT ["python", "-m", "control_plane.rotation_runtime"]
