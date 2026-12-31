FROM ubuntu:24.04 AS compiler
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends build-essential ca-certificates clang curl git libatomic1 libdigest-sha-perl
COPY ops/compiler.sh /tmp/compiler.sh
ENV PATH="/opt/blood:${PATH}"
RUN sh /tmp/compiler.sh /opt/blood && blood version

FROM compiler AS build
WORKDIR /build
COPY package.blood package.lock workspace.blood ./
COPY core core
COPY wasm wasm
COPY app app
RUN blood check && blood test && blood build --release && ./bloodstream demo

FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libatomic1 && rm -rf /var/lib/apt/lists/*
COPY --from=build /build/bloodstream /usr/local/bin/bloodstream
COPY LICENSE THIRD_PARTY_NOTICES /usr/share/doc/bloodstream/
USER 65532:65532
EXPOSE 8765
ENTRYPOINT ["/usr/local/bin/bloodstream"]
CMD ["stream-mock","--serve","--bind-all"]
