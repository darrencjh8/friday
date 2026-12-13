#!/bin/bash
# Run the sync server and the tunnel together. If either stops, stop the
# machine so Fly restarts both. cloudflared reads TUNNEL_TOKEN (a Fly secret);
# without it only the sync server starts.
node --max-old-space-size=180 app.js &
if [ -n "${TUNNEL_TOKEN:-}" ]; then
    cloudflared tunnel --no-autoupdate run &
fi
wait -n
exit 1
