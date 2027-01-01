FROM gcr.io/distroless/base-debian13@sha256:923cd61432dc06a56a66d41059814c462411d341c2e5aec92f3f281667a6dd69
ARG TARGETARCH
COPY --chmod=0755 linux-${TARGETARCH}/crowdci /usr/local/bin/crowdci
COPY linux-${TARGETARCH}/notices/ /usr/share/doc/crowdci/
USER 65532:65532
ENTRYPOINT ["/usr/local/bin/crowdci"]
