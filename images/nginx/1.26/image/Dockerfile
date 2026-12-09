# SafeContainers - Nginx 1.26
#
# Builds Nginx from the nginx.org source tarball (SHA256-verified). The path layout
# and module list follow the nginx.org Debian package; --with-cc-opt and
# --with-ld-opt set the compiler/linker hardening flags. Differences from the
# official image are listed in ../BUILD.md.
#
# Build:
#   docker build --build-arg VERSION=1.26.3 -t localhost/safecontainers/nginx:1.26.3-hardened .
#
# Run:
#   docker run -p 127.0.0.1::80 localhost/safecontainers/nginx:1.26.3-hardened

ARG VERSION=1.26.3
# SHA256 of nginx-${VERSION}.tar.gz from nginx.org, verified during the build
# (supply-chain pin). Building another VERSION requires passing its SHA256.
ARG SHA256=69ee2b237744036e61d24b836668aad3040dda461fe6f570f1787eab570c75aa

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    ca-certificates \
    libpcre2-dev \
    zlib1g-dev \
    libssl-dev \
    libgeoip-dev \
    libcap2-bin \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG SHA256

WORKDIR /build

RUN curl -fsSL -o nginx.tar.gz "https://nginx.org/download/nginx-${VERSION}.tar.gz" \
    && echo "${SHA256}  nginx.tar.gz" | sha256sum -c - \
    && tar -xzf nginx.tar.gz \
    && rm nginx.tar.gz

WORKDIR /build/nginx-${VERSION}

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            patch -p1 < "$patch" || exit 1; \
        done; \
    fi

# Configure Nginx (module list follows the nginx.org Debian package; see ../BUILD.md)
RUN ./configure \
    --prefix=/etc/nginx \
    --sbin-path=/usr/sbin/nginx \
    --modules-path=/usr/lib/nginx/modules \
    --conf-path=/etc/nginx/nginx.conf \
    --error-log-path=/var/log/nginx/error.log \
    --http-log-path=/var/log/nginx/access.log \
    --pid-path=/var/run/nginx.pid \
    --lock-path=/var/run/nginx.lock \
    --http-client-body-temp-path=/var/cache/nginx/client_temp \
    --http-proxy-temp-path=/var/cache/nginx/proxy_temp \
    --http-fastcgi-temp-path=/var/cache/nginx/fastcgi_temp \
    --http-uwsgi-temp-path=/var/cache/nginx/uwsgi_temp \
    --http-scgi-temp-path=/var/cache/nginx/scgi_temp \
    --user=nginx \
    --group=nginx \
    --with-http_ssl_module \
    --with-http_v2_module \
    --with-http_realip_module \
    --with-http_addition_module \
    --with-http_sub_module \
    --with-http_gunzip_module \
    --with-http_gzip_static_module \
    --with-http_random_index_module \
    --with-http_secure_link_module \
    --with-http_slice_module \
    --with-http_stub_status_module \
    --with-http_auth_request_module \
    --with-http_dav_module \
    --with-http_flv_module \
    --with-http_mp4_module \
    --with-mail \
    --with-mail_ssl_module \
    --with-stream \
    --with-stream_ssl_module \
    --with-stream_ssl_preread_module \
    --with-stream_realip_module \
    --with-pcre \
    --with-cc-opt="-O2 -fstack-protector-strong -D_FORTIFY_SOURCE=2 -fPIE -Wformat -Werror=format-security" \
    --with-ld-opt="-pie -Wl,-z,relro,-z,now"

RUN make -j$(nproc) && make DESTDIR=/install install

# The image runs as uid 10001. The file capability lets that user bind ports
# below 1024 (80/443) where the runtime does not already allow it; BuildKit's
# COPY --from keeps the security.capability xattr (checked in the runtime stage).
RUN setcap cap_net_bind_service=+ep /install/usr/sbin/nginx \
    && getcap /install/usr/sbin/nginx | grep -q cap_net_bind_service

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="nginx"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="Nginx ${VERSION} built from source on minimal base"

# Runtime packages: only the shared libraries the nginx binary links against
# (see "Runtime packages" in ../BUILD.md). No HTTP client is installed: the
# HEALTHCHECK below uses bash's /dev/tcp.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libssl3 \
    libpcre2-8-0 \
    zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 nginx \
    && useradd -r -u 10001 -g nginx -d /var/cache/nginx -s /sbin/nologin nginx \
    && mkdir -p /var/cache/nginx /var/log/nginx /var/run \
    && chown -R nginx:nginx /var/cache/nginx /var/log/nginx \
    && chgrp nginx /run \
    && chmod 775 /run

COPY --from=builder /install/etc/nginx/ /etc/nginx/
COPY --from=builder /install/usr/sbin/nginx /usr/sbin/nginx

# The capability must have survived the COPY (getcap is borrowed from the
# builder for this check only; it is not shipped).
# Linkage gate: the binary must exist, ldd must succeed on it and no shared
# library may be reported "not found", so a missing binary or a failing ldd
# fails the build.
RUN --mount=type=bind,from=builder,source=/sbin/getcap,target=/tmp/getcap \
    /tmp/getcap /usr/sbin/nginx | grep -q cap_net_bind_service \
    && test -x /usr/sbin/nginx \
    && libs="$(ldd /usr/sbin/nginx)" \
    && case "$libs" in *"not found"*) false ;; esac

# Forward logs to docker log collector
RUN ln -sf /dev/stdout /var/log/nginx/access.log \
    && ln -sf /dev/stderr /var/log/nginx/error.log

EXPOSE 80 443

# Healthy when GET / on port 80 answers with a 2xx or 3xx status.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/80 && printf 'GET / HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n' >&3 && read -t 2 -u 3 _ code _ && case \"$code\" in 2??|3??) exit 0;; *) exit 1;; esac"]

STOPSIGNAL SIGQUIT

# Master and workers run as nginx (uid 10001); nothing runs as root.
USER 10001:10001

ENTRYPOINT ["nginx"]
CMD ["-g", "daemon off;"]
