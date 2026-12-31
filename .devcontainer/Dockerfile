FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ANSIBLE_CONFIG=/workspace/ansible/ansible.cfg \
    TZ=Etc/UTC
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates make openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash eosuser
COPY constraints.txt requirements.txt requirements.yml /opt/eos/
RUN pip install --no-cache-dir -r /opt/eos/requirements.txt \
    && ansible-galaxy collection install -r /opt/eos/requirements.yml -p /usr/share/ansible/collections
WORKDIR /workspace
USER eosuser
CMD ["make", "help"]

FROM runtime AS development
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git libatomic1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-dev.txt /opt/eos/
RUN pip install --no-cache-dir -r /opt/eos/requirements-dev.txt && pip check
USER eosuser
