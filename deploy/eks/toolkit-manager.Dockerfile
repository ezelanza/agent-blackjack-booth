# Ubuntu 24.04 workstation for running Toolkit Manager against the EKS cluster from a Mac.
# Toolkit Manager supports Ubuntu and RHEL only; this gives it one, with the AWS CLI
# that the EKS kubeconfig calls for tokens.
#   docker build -f deploy/eks/toolkit-manager.Dockerfile -t toolkit-manager deploy/eks
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git sudo unzip openssh-client python3 python3-venv python3-dev jq less vim \
 && rm -rf /var/lib/apt/lists/*
# uname -m is aarch64 on Apple Silicon and x86_64 on Intel; the AWS CLI ships both.
RUN curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-$(uname -m).zip" -o /tmp/aws.zip \
 && unzip -q /tmp/aws.zip -d /tmp && /tmp/aws/install && rm -rf /tmp/aws /tmp/aws.zip
# Toolkit Manager expects a non-root user with sudo.
RUN useradd -m -s /bin/bash -u 1001 tm && echo "tm ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/tm
USER tm
WORKDIR /work
