# The server in front of everything, and what it needs to show the documentation of the API.

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS parts
ADD --checksum=sha256:685a2b38b5d6eab2dbc096a8596db11cc7409cdb671d2e3bec8f9b017d0d566b \
  https://registry.npmjs.org/swagger-ui-dist/-/swagger-ui-dist-5.36.0.tgz /tmp/swagger.tgz
RUN mkdir /swagger && tar -xz -f /tmp/swagger.tgz -C /swagger --strip-components 1 \
  package/swagger-ui.css package/swagger-ui-bundle.js package/LICENSE
# Take away the special right to open ports below 1024, which nobody needs in a container.
RUN setcap -r /usr/bin/caddy
RUN mkdir -p /writable/data /writable/config

# Caddy needs no operating system around it, and what is not there cannot have holes.
FROM scratch
COPY --from=parts /usr/bin/caddy /usr/bin/caddy
COPY --from=parts /etc/mime.types /etc/mime.types
COPY --from=parts /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=parts --chown=10001:0 /writable /
COPY --from=parts /swagger /swagger

ENV XDG_DATA_HOME=/data XDG_CONFIG_HOME=/config
LABEL org.opencontainers.image.source=https://github.com/sashank3201/steganography
USER 10001
CMD ["/usr/bin/caddy", "run", "--config", "/etc/caddy/Caddyfile"]
