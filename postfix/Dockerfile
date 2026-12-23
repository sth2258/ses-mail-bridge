FROM debian:bookworm-slim
LABEL org.opencontainers.image.title="sl-postfix" \
      org.opencontainers.image.description="Postfix configured from environment variables for a self-hosted SimpleLogin" \
      org.opencontainers.image.licenses="MIT"
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postfix ca-certificates libsasl2-modules \
 && rm -rf /var/lib/apt/lists/* \
 && postconf -F '*/*/chroot = n'
COPY entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh
EXPOSE 25 10025
VOLUME /var/spool/postfix
# Postfix's master process must start as root; it drops privileges for its workers.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD postfix status || exit 1
ENTRYPOINT ["/entrypoint.sh"]
