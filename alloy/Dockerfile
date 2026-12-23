FROM grafana/alloy:v1.23.0
# Docker initializes the named volume with this directory's ownership.
USER root
RUN mkdir -p /var/lib/alloy/data && chown -R 10001:10001 /var/lib/alloy
USER 10001:10001
