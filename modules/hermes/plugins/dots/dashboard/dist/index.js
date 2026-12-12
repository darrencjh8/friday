(function () {
  "use strict";
  // Devices tab: link a phone or PC to Friday, list linked devices, revoke a lost one.
  // Backend: ../plugin_api.py at /api/plugins/dots (the router does the real work).
  const SDK = window.__HERMES_PLUGIN_SDK__;
  if (!SDK || !window.__HERMES_PLUGINS__) return;

  const React = SDK.React;
  const h = React.createElement;
  const { useState, useEffect, useCallback } = SDK.hooks;
  const UI = SDK.components;
  const API = "/api/plugins/dots";

  function message(error) {
    return (error && (error.detail || error.message)) || String(error);
  }

  function LinkCard() {
    const [link, setLink] = useState(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");

    const create = useCallback(function () {
      setBusy(true);
      setError("");
      SDK.fetchJSON(API + "/link", { method: "POST" })
        .then(setLink)
        .catch(function (e) { setError(message(e)); })
        .finally(function () { setBusy(false); });
    }, []);

    return h(UI.Card, null,
      h(UI.CardHeader, null, h(UI.CardTitle, null, "Link a device")),
      h(UI.CardContent, null,
        h("p", null, "On this phone: tap Open in Dots. On another device: scan the code with the phone. " +
          "To link the PC, open Friday settings, Phone, and scan its code with a linked phone."),
        h(UI.Button, { onClick: create, disabled: busy }, link ? "New link" : "Link a device"),
        error ? h("p", { role: "alert" }, "Couldn't make a link: " + error) : null,
        link ? h("div", null,
          h("p", null, h("a", { href: link.link }, "Open in Dots")),
          h("img", {
            alt: "Pairing code for the Dots app",
            width: 220,
            height: 220,
            style: { background: "#fff", padding: 8, borderRadius: 8 },
            src: "data:image/svg+xml;charset=utf-8," + encodeURIComponent(link.qr_svg),
          }),
          h("p", null, "Works once, for 5 minutes. Code " + link.code + " for " + link.router + "."),
        ) : null,
      ),
    );
  }

  function DeviceList() {
    const [devices, setDevices] = useState(null);
    const [error, setError] = useState("");

    const load = useCallback(function () {
      SDK.fetchJSON(API + "/devices")
        .then(function (answer) { setDevices(answer.devices || []); setError(""); })
        .catch(function (e) { setError(message(e)); });
    }, []);
    useEffect(load, [load]);

    function revoke(device) {
      if (!window.confirm("Revoke " + device.name + "? It loses access to Friday until it is linked again.")) return;
      SDK.fetchJSON(API + "/devices/" + encodeURIComponent(device.id) + "/revoke", { method: "POST" })
        .then(load)
        .catch(function (e) { setError(message(e)); });
    }

    return h(UI.Card, null,
      h(UI.CardHeader, null, h(UI.CardTitle, null, "Linked devices")),
      h(UI.CardContent, null,
        error ? h("p", { role: "alert" }, "Couldn't reach the router: " + error) : null,
        devices === null ? h("p", null, "Loading…")
          : devices.length === 0 ? h("p", null, "No devices yet.")
          : h("ul", null, devices.map(function (d) {
            return h("li", { key: d.id },
              h("strong", null, d.name), " · " + d.kind + " · linked " + String(d.created || "").slice(0, 10) + " ",
              h(UI.Button, { onClick: function () { revoke(d); } }, "Revoke"));
          })),
        h(UI.Button, { onClick: load }, "Refresh"),
      ),
    );
  }

  function DevicesPage() {
    return h("div", { style: { display: "grid", gap: 16, maxWidth: 640 } }, h(LinkCard), h(DeviceList));
  }

  window.__HERMES_PLUGINS__.register("dots", DevicesPage);
})();
