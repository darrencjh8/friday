import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));

describe("hermes extra_hosts (#486)", () => {
    it("hermes-dns-486.extra_hosts: tracker services resolve hermes on prod", () => {
        const compose = readFileSync(resolve(here, "../../docker-compose.server-lan.yml"), "utf8");
        const blocks = {};
        let current = null;
        for (const line of compose.split("\n")) {
            const header = /^ {4}([A-Za-z0-9_-]+):\s*$/.exec(line);
            if (header) {
                current = header[1];
                blocks[current] = [];
                continue;
            }
            if (current) blocks[current].push(line);
        }
        for (const svc of ["portfolio-tracker", "expense-tracker", "actual-api"]) {
            const body = (blocks[svc] || []).join("\n");
            expect(body, svc).toContain('"hermes:${LAPTOP_LAN_HOST:?LAPTOP_LAN_HOST is required}"');
        }
    });
});
