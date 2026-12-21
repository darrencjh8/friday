FROM nousresearch/hermes-agent:stable@sha256:9e2becbb852d515be0261ae813bffbfc5bd0389446e90e7518f93b4d58be90a0
# gh and ntn live in the persisted /opt/data volume, installed by the
# "Ensure Hermes container tooling" step in .github/workflows/deploy.yml, so
# rebuilding this image does not reinstall them.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libcoap3-bin \
    openssh-client \
    poppler-utils \
    qpdf \
    sysstat \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*
# Own Google Tasks CLI (stdlib only, no third-party binary).
COPY scripts/gtasks.py /usr/local/bin/gtasks
RUN chmod 0755 /usr/local/bin/gtasks
# PDF text with OCR for scanned pages (#266).
COPY scripts/pdftext.py /usr/local/bin/pdftext
RUN chmod 0755 /usr/local/bin/pdftext
# Smart home: `home` over every system's own CLI, IKEA TRÅDFRI (libcoap3-bin's
# coap-client-gnutls does the DTLS), Tuya (tinytuya), Xiaomi (miio over
# cryptography) and Broadlink RM infrared (python-broadlink; the script is broadlink_rm.py so it does not shadow the
# library, the command is still `broadlink`). They share their own venv,
# like codex-router's, since the Hermes venv is sealed; `home` loads the others as
# modules from /opt/home-cli, so all of them run on that venv's Python.
COPY requirements-home.txt /tmp/requirements-home.txt
COPY scripts/home.py scripts/ikea.py scripts/tuya.py scripts/broadlink_rm.py scripts/xiaomi.py scripts/xiaomi_cloud.py /opt/home-cli/
RUN uv_bin="$(python3 -c 'from pm import uv_launcher; print(uv_launcher("uv"))')" \
    && "$uv_bin" venv /opt/home-venv --python /usr/bin/python3 \
    && "$uv_bin" pip install --no-cache --python /opt/home-venv/bin/python --requirement /tmp/requirements-home.txt \
    && rm /tmp/requirements-home.txt \
    && for cli in home ikea tuya xiaomi broadlink:broadlink_rm; do \
        printf '#!/bin/sh\nexec /opt/home-venv/bin/python /opt/home-cli/%s.py "$@"\n' "${cli#*:}" > "/usr/local/bin/${cli%%:*}"; \
        chmod 0755 "/usr/local/bin/${cli%%:*}"; \
    done
# Wake-on-LAN to the PC, unicast to its saved IP (container broadcasts never reach the LAN).
COPY scripts/wol.py /usr/local/bin/wol
RUN chmod 0755 /usr/local/bin/wol
# `module-docker`: docker for the module containers, which reach the server's
# Docker over SSH (openssh-client above) when Hermes runs on the laptop.
COPY scripts/module-docker.sh /usr/local/bin/module-docker
RUN chmod 0755 /usr/local/bin/module-docker
# `opencode-host`: hands coding tasks to the host's `opencode serve` over its API.
COPY scripts/opencode_host.py /usr/local/bin/opencode-host
RUN chmod 0755 /usr/local/bin/opencode-host
# Speech to text: Parakeet on the laptop, the server's Whisper as backup (config.yaml stt).
COPY scripts/stt-transcribe.sh /usr/local/bin/stt-transcribe
RUN chmod 0755 /usr/local/bin/stt-transcribe
# `google` (the one Google login), `gmail` (read-only) and `gcal` (read, add events) import gtasks.py
# from the seeded scripts directory, so they are wrappers rather than copies. `tracker` keeps the
# trackers; look-ahead.py and proactive-tick.py import it from there too.
RUN for cli in google:google_login gmail:gmail gcal:gcal tracker:tracker; do \
        printf '#!/bin/sh\nexec python3 /opt/data/scripts/%s.py "$@"\n' "${cli#*:}" > "/usr/local/bin/${cli%%:*}"; \
        chmod 0755 "/usr/local/bin/${cli%%:*}"; \
    done
# The dev-loop checkout is refreshed at runtime, but its Python imports must be
# available in the image before gateway startup. Keep this manifest local to the
# Hermes image so the build does not depend on a runtime-mounted checkout.
# They get their own venv: the Hermes venv is sealed (no pip, never written),
# and these pins would downgrade its core packages (mcp 2.0.0 -> 1.30.0,
# uvicorn 0.41.0 -> 0.35.0, rich 14 -> 13). Run codex-router's tests with
# `codex-router-python scripts/run_tests.py`; it is a wrapper, not a symlink,
# because a symlinked venv interpreter does not find the venv's packages.
COPY requirements-codex-router.txt /tmp/requirements-codex-router.txt
# v0.23.0 still omits PyYAML from the sealed agent venv; the config merge in
# 50-seed-defaults imports yaml. Keep it isolated and expose it only there.
RUN uv_bin="$(python3 -c 'from pm import uv_launcher; print(uv_launcher("uv"))')" \
    && "$uv_bin" venv /opt/codex-router-venv --python /usr/bin/python3 \
    && "$uv_bin" pip install --no-cache --python /opt/codex-router-venv/bin/python \
        --requirement /tmp/requirements-codex-router.txt \
    && "$uv_bin" pip install --target /opt/hermes-webui-deps --python /usr/bin/python3 PyYAML==6.0.3 \
    && rm /tmp/requirements-codex-router.txt \
    && printf '#!/bin/sh\nexec /opt/codex-router-venv/bin/python "$@"\n' > /usr/local/bin/codex-router-python \
    && chmod 755 /usr/local/bin/codex-router-python
# Webhook sessions are one-shot, but a restart mid-run (and builds before upstream
# added the close hook) leaves them open, and prune only deletes ended rows. Add
# webhook to the automatic stale-open sweep. Fails the build on upstream drift.
COPY patches/patch-stale-open-webhook.py /tmp/patch-stale-open-webhook.py
RUN python3 /tmp/patch-stale-open-webhook.py /opt/hermes/persistence/housekeeping/maintenance.py \
    && rm /tmp/patch-stale-open-webhook.py
# Auto-prune only bounds sessions by age. Also cap the session count and state.db size
# (sessions.max_sessions / sessions.max_db_mb). Fails the build on upstream drift.
COPY patches/patch-session-caps.py /tmp/patch-session-caps.py
RUN python3 /tmp/patch-session-caps.py /opt/hermes/session_retention.py \
    && rm /tmp/patch-session-caps.py
# Slack: upstream's block fallback misses msg_blocks_too_long (rich_blocks > 50 blocks) and has none
# for cannot_reply_to_message (gone thread parent), so those replies were dropped. Retry once as plain
# text / without thread_ts. Fails the build on upstream drift.
COPY patches/patch-slack-send-fallback.py /tmp/patch-slack-send-fallback.py
RUN python3 /tmp/patch-slack-send-fallback.py /opt/hermes/plugins/platforms/slack/adapter.py \
    && rm /tmp/patch-slack-send-fallback.py
# Telegram replies to rich tables need the cached original, not the incomplete rich echo.
COPY patches/patch-telegram-reply-context.py /tmp/patch-telegram-reply-context.py
RUN python3 /tmp/patch-telegram-reply-context.py /opt/hermes/plugins/platforms/telegram/adapter.py /opt/hermes/gateway/rich_sent_store.py \
    && rm /tmp/patch-telegram-reply-context.py
# A failed MCP OAuth refresh logs only its status; also log the provider's redacted error reason
# (e.g. invalid_grant) so a dead grant can be told from a blocked request. Fails the build on upstream drift.
COPY patches/patch-mcp-refresh-error-reason.py /tmp/patch-mcp-refresh-error-reason.py
RUN python3 /tmp/patch-mcp-refresh-error-reason.py /opt/hermes/tools/mcp/auth/coordinator.py \
    && rm /tmp/patch-mcp-refresh-error-reason.py
# A restart during a cron run pauses the job, and stays paused when the shutdown cuts off the
# journal write that records why. Lift that pause after recovery. Fails the build on upstream drift.
COPY patches/patch-cron-lift-restart-pause.py /tmp/patch-cron-lift-restart-pause.py
RUN python3 /tmp/patch-cron-lift-restart-pause.py /opt/hermes/cron/scheduler_authority.py \
    && rm /tmp/patch-cron-lift-restart-pause.py
COPY config.yaml SOUL.md.template /opt/hermes-defaults/
COPY skills/ /opt/hermes-defaults/skills/
COPY scripts/ /opt/hermes-defaults/scripts/
COPY profiles/ /opt/hermes-defaults/profiles/
# Mnemosyne lives on the volume, not the image, and Hermes rebuilds its environment after plugin
# updates; the bundled plugin applies this patch on every gateway start.
COPY patches/patch-mnemosyne-cron-readonly.py /opt/hermes-defaults/patches/
COPY patches/patch-mnemosyne-degrade-savepoint.py /opt/hermes-defaults/patches/
COPY plugins/mnemosyne-cron-readonly/ /opt/hermes/plugins/mnemosyne-cron-readonly/
COPY plugins/log-issue-triage/ /opt/hermes/plugins/log-issue-triage/
COPY plugins/learning-commands/ /opt/hermes/plugins/learning-commands/
COPY plugins/checkout-gate/ /opt/hermes/plugins/checkout-gate/
# One-tap resend for a request a restart interrupted (friday-os#119).
COPY plugins/interrupted-resend/ /opt/hermes/plugins/interrupted-resend/
# /replay_<id>_<tx|stmt|pf> for email-intake review requests (#783).
COPY plugins/intake-commands/ /opt/hermes/plugins/intake-commands/
# Read-only financial email intake, shadow mode (#783).
COPY plugins/email-intake/ /opt/hermes/plugins/platforms/email_intake/
# Dots phone app gateway, dormant until DOTS_BIND is set; devices are admitted by their client certificate at the edge.
COPY plugins/dots/ /opt/hermes/plugins/platforms/dots/
# Precompile the source tree's bytecode at build time (upstream #136618): the
# image sets PYTHONDONTWRITEBYTECODE=1 and the tree is read-only at runtime, so
# every fresh agent process otherwise recompiles every import (~13s measured).
# Venv interpreter pins the bytecode format to the runtime. No behavior change.
RUN /opt/hermes/.venv/bin/python -m compileall -q -j 0 -x '/uv-cache/' /opt/hermes
RUN chmod +x /opt/hermes-defaults/scripts/*.sh
COPY 50-seed-defaults /etc/cont-init.d/50-seed-defaults
RUN chmod +x /etc/cont-init.d/50-seed-defaults
# Reminders dashboard (read-only stdlib page over the reminder snapshot).
COPY webui/s6-rc.d/reminders /etc/s6-overlay/s6-rc.d/reminders
RUN chmod +x /etc/s6-overlay/s6-rc.d/reminders/run \
    && touch /etc/s6-overlay/s6-rc.d/user/contents.d/reminders
# Net worth dashboard (read-only stdlib page over Actual + Portfolio Performance).
COPY webui/networth/ /opt/hermes-defaults/networth-web/
COPY webui/s6-rc.d/networth /etc/s6-overlay/s6-rc.d/networth
RUN chmod +x /etc/s6-overlay/s6-rc.d/networth/run \
    && touch /etc/s6-overlay/s6-rc.d/user/contents.d/networth
# Host metrics history (sysstat): sa1 sampler every ~2 min, 28-day retention.
COPY webui/s6-rc.d/sysstat /etc/s6-overlay/s6-rc.d/sysstat
RUN chmod +x /etc/s6-overlay/s6-rc.d/sysstat/run \
    && touch /etc/s6-overlay/s6-rc.d/user/contents.d/sysstat
# Debian's /etc/profile replaces PATH before it sources /etc/profile.d, so a
# login shell (`bash -lc`, `sh -lc`) loses the image PATH entry for the
# persisted volume directory and cannot see gh or ntn. Put it back for them.
RUN printf 'PATH="$PATH:/opt/data/.local/bin"\n' > /etc/profile.d/90-hermes-local-bin.sh
# The upstream image dropped /opt/data/.local/bin from its own PATH (stable
# digest d4d5a7c), so non-login shells and Hermes itself lost gh and ntn too.
# Own the entry here instead of relying on the base image.
ENV PATH="$PATH:/opt/data/.local/bin"
