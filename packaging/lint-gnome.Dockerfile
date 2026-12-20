FROM ubuntu:26.04 AS shell
WORKDIR /tmp
RUN apt-get update && apt-get download gnome-shell \
    && dpkg-deb -x gnome-shell_*.deb /shell

FROM ubuntu:26.04
COPY --from=shell /shell/usr/lib/gnome-shell/libshell-*.so /usr/lib/gnome-shell/
COPY lint-gnome-api.sh /check.sh
CMD ["bash", "/check.sh"]
