ARG BUILD_FROM
FROM $BUILD_FROM
# SANE + sane-airscan (eSCL/WSD – most network scanners from the last ~10 years) + HPLIP (HP)
RUN apt-get update \
 && apt-get install -y --no-install-recommends sane-utils sane-airscan libsane-hpaio hplip dbus \
      python3 python3-img2pdf python3-pil tzdata smbclient curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
# HP proprietary scan plugin (needed by some older HP MFPs). Optional – build continues without it.
RUN set -e; V=$(dpkg-query -W -f='${Version}' hplip | sed 's/[+-].*//'); ARCH=$(uname -m); \
    if curl -fsSL -o /tmp/p.run "https://www.openprinting.org/download/printdriver/auxfiles/HP/plugins/hplip-$V-plugin.run"; then \
      sh /tmp/p.run --noexec --target /tmp/p >/dev/null && mkdir -p /usr/share/hplip/scan/plugins /var/lib/hp && \
      SO=$(ls /tmp/p/bb_soapht-${ARCH}.so 2>/dev/null || ls /tmp/p/bb_soapht-arm64.so 2>/dev/null || true); \
      if [ -n "$SO" ]; then cp "$SO" /usr/share/hplip/scan/plugins/ && ln -sf "$(basename $SO)" /usr/share/hplip/scan/plugins/bb_soapht.so; fi; \
      printf '[plugin]\ninstalled = 1\neula = 1\nversion = %s\n' "$V" > /var/lib/hp/hplip.state; \
    else echo "HP plugin not downloaded – skipping"; fi; \
    rm -rf /tmp/p /tmp/p.run; \
    grep -q '^hpaio' /etc/sane.d/dll.conf || echo hpaio >> /etc/sane.d/dll.conf; \
    grep -q '^airscan' /etc/sane.d/dll.conf || echo airscan >> /etc/sane.d/dll.conf
COPY run.sh server.py /
RUN chmod +x /run.sh
CMD ["/run.sh"]
