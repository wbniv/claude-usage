# Prebaked test image for `task test-deb-fast`.
#
# Installs all .deb dependencies once so subsequent test runs only have to
# `dpkg -i` the package itself (~10 s vs ~4 min for the full apt-install path).
#
# Rebuild trigger: packaging/control changes (Task's `sources:` field tracks it).
#
# BASE arg selects the Ubuntu version — local release checks exercise 24.04 + 26.04 so
# systemd/dependency drift between releases is caught at release time.
ARG BASE=ubuntu:24.04
FROM ${BASE}

ARG DEPS
ENV DEBIAN_FRONTEND=noninteractive

# --no-install-recommends keeps the image lean. Explicit additions:
#   libglib2.0-bin     — glib-compile-schemas (postinst hard-requires it)
#   desktop-file-utils — update-desktop-database (postinst/postrm best-effort)
# Both are present on any real GNOME desktop via transitive recommends;
# we pull them in explicitly so the test image mirrors that environment.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        ${DEPS} \
        desktop-file-utils \
        libglib2.0-bin \
 && rm -rf /var/lib/apt/lists/*
