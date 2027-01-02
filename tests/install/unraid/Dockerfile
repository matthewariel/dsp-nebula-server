# A pretend Unraid for tests: a Docker of its own, and the part of Unraid's web page that turns a form into a container.
# box.py builds and drives it. There is nothing about one project in this folder.
#
# Unraid's code is GPL-2.0 (https://github.com/unraid/webgui). It is fetched here while building and is not in our repository.
FROM registry:2 AS registry

FROM docker:29-dind
RUN apk add --no-cache pigz bash curl iproute2 python3 grep sed coreutils php84 php84-curl php84-dom php84-simplexml php84-mbstring \
      php84-openssl php84-session php84-posix php84-ctype php84-sockets \
 && ln -sf /usr/bin/php84 /usr/bin/php \
 && printf 'short_open_tag=On\ndisplay_errors=stderr\nerror_reporting=E_ERROR|E_PARSE\n' > /etc/php84/conf.d/99-unraid.ini \
 && { getent group docker || addgroup -S docker; } && adduser -D -u 1000 owner && addgroup owner docker
COPY --from=registry /bin/registry /usr/local/bin/registry
COPY --from=registry /etc/docker/registry/config.yml /etc/docker/registry/config.yml

ARG UNRAID
ARG SHA256
RUN curl -fsSL -o /tmp/webgui.tar.gz "https://codeload.github.com/unraid/webgui/tar.gz/refs/tags/${UNRAID}" \
 && echo "${SHA256}  /tmp/webgui.tar.gz" | sha256sum -c - \
 && mkdir -p /tmp/webgui /usr/local /var/local/emhttp /boot/config/plugins/dockerMan/templates-user /mnt/user/appdata /pretend \
 && tar -xzf /tmp/webgui.tar.gz -C /tmp/webgui --strip-components=1 \
 && mv /tmp/webgui/emhttp /usr/local/emhttp \
 && rm -rf /tmp/webgui /tmp/webgui.tar.gz /usr/local/emhttp/state \
 && ln -s /var/local/emhttp /usr/local/emhttp/state \
 && chmod +x /usr/local/emhttp/plugins/dynamix.docker.manager/scripts/* \
 && printf 'NAME="Tower"\ntimeZone="America/New_York"\nversion="%s"\n' "${UNRAID}" > /var/local/emhttp/var.ini \
 && printf 'DOCKER_ENABLED="yes"\n' > /boot/config/docker.cfg

COPY apply.php messages.py start.sh docker /opt/pretend/
# Unraid's scripts call /usr/bin/docker. This one writes down what they ask for, and passes it on.
RUN chmod +x /opt/pretend/start.sh /opt/pretend/docker && ln -sf /opt/pretend/docker /usr/bin/docker
ENTRYPOINT ["/opt/pretend/start.sh"]
