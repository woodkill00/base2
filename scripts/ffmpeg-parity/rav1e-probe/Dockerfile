FROM --platform=linux/amd64 alpine:3.24.4@sha256:0f49f331d9212aff11b932863be4eb01cdf962969aa86dab7d1ee21ac6f5f52b AS probe
RUN apk add --no-cache build-base cargo cargo-c rust nasm yasm pkgconf linux-headers curl ca-certificates gnupg xz python3
WORKDIR /work
COPY check-cargo-lock.py /work/check-cargo-lock.py
COPY probe.sh /work/probe.sh
ARG CRT_FEATURE=+crt-static
RUN sh /work/probe.sh
FROM scratch
COPY --from=probe /work/result.json /
