FROM debian:bookworm-slim

ARG SDK_VERSION=v0.50
ARG HTTP_PROXY=
ARG HTTPS_PROXY=

ENV DEBIAN_FRONTEND=noninteractive \
    HTTP_PROXY=${HTTP_PROXY} \
    HTTPS_PROXY=${HTTPS_PROXY}

RUN apt-get update -qq && \
    apt-get install -y -qq --no-install-recommends \
        clang-16 lld-16 llvm-16 make ca-certificates curl unzip && \
    rm -rf /var/lib/apt/lists/*

RUN curl -sSL -o /tmp/sdk.zip \
        "https://github.com/ps5-payload-dev/sdk/releases/download/${SDK_VERSION}/ps5-payload-sdk.zip" && \
    mkdir -p /opt && \
    unzip -q /tmp/sdk.zip -d /opt && \
    rm /tmp/sdk.zip && \
    test -f /opt/ps5-payload-sdk/toolchain/prospero.mk

ENV PS5_PAYLOAD_SDK=/opt/ps5-payload-sdk

WORKDIR /src
