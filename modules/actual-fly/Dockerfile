# Sync server for Actual (budgets) on Fly.io, reached only through Cloudflare.
# cloudflared runs beside it and connects out to Cloudflare (tunnel
# "friday-actual"), so actual.fridayos.fyi with its own Access app is the way
# in; the Fly app keeps no public address. Pinned: actual-api's
# @actual-app/api must not fall behind this version (actual-version-drift.yml).
FROM cloudflare/cloudflared:2026.12.0 AS cloudflared

FROM actualbudget/actual-server:26.10.0
COPY --from=cloudflared /usr/local/bin/cloudflared /usr/local/bin/cloudflared
COPY start.sh /start.sh
CMD ["/start.sh"]
