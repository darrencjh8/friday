/**
 * OneDrive sync via Microsoft Graph API with OAuth2 refresh tokens.
 * Ported 1:1 from src/onedrive_download.py and src/onedrive_upload.py
 */

import { createHash } from "crypto";
import { readFileSync, writeFileSync, existsSync, renameSync } from "fs";

const TOKEN_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/token";
const REDIRECT_URI =
    "https://login.microsoftonline.com/common/oauth2/nativeclient";

/**
 * Get an access token using the refresh token from disk.
 * Retries transient failures up to 3 attempts total (default 2s, then 4s);
 * an HTTP 4xx such as Token HTTP 400 fails after one call so the re-login
 * signal is not delayed. The sync legs pass their own delays and clock.
 */
async function getAccessToken({
    retryDelays = [2000, 4000],
    retryBudgetMs = Infinity,
    started = Date.now(),
} = {}) {
    const refreshTokenPath =
        process.env.ONEDRIVE_REFRESH_TOKEN_PATH ||
        "/app/config/onedrive/refresh_token";
    const clientId = process.env.ONEDRIVE_CLIENT_ID;

    if (!existsSync(refreshTokenPath)) {
        throw new Error(
            `OneDrive refresh token not found at ${refreshTokenPath}`,
        );
    }
    const refreshToken = readFileSync(refreshTokenPath, "utf8").trim();

    const body = new URLSearchParams({
        client_id: clientId,
        refresh_token: refreshToken,
        grant_type: "refresh_token",
        redirect_uri: REDIRECT_URI,
    });

    return withRetry(async () => {
        const resp = await fetch(TOKEN_URL, {
            method: "POST",
            headers: {
                "Content-Type": "application/x-www-form-urlencoded",
            },
            body: body.toString(),
            signal: AbortSignal.timeout(15000),
        });
        if (!resp.ok) {
            // The OAuth error and its AADSTS code say why (expired, revoked,
            // consent removed); the free-text description is left out.
            const err = await resp.json().catch(() => ({}));
            const code = (err.error_description || "").match(/AADSTS\d+/);
            throw new Error(
                `Token HTTP ${resp.status}${err.error ? `: ${err.error}` : ""}${code ? ` ${code[0]}` : ""}`,
            );
        }
        const data = await resp.json();
        // Microsoft rotates refresh tokens: keep the newest one, written
        // atomically so a crash mid-write cannot leave a broken grant.
        if (data.refresh_token && data.refresh_token !== refreshToken) {
            writeFileSync(`${refreshTokenPath}.tmp`, data.refresh_token, {
                mode: 0o600,
            });
            renameSync(`${refreshTokenPath}.tmp`, refreshTokenPath);
        }
        return data.access_token;
    }, { retryDelays, retryBudgetMs, started });
}

/**
 * Run fn, retrying transient fetch failures after each delay in retryDelays.
 * Stops when elapsed time since `started` plus the next delay would exceed
 * retryBudgetMs; the token and Graph loops of one leg share one clock.
 */
async function withRetry(fn, { retryDelays, retryBudgetMs, started }) {
    for (let attempt = 0; ; attempt++) {
        try {
            return await fn();
        } catch (e) {
            const delay = retryDelays[attempt];
            if (
                delay === undefined ||
                !isTransientFetchError(e) ||
                Date.now() - started + delay > retryBudgetMs
            ) {
                throw e;
            }
            await sleep(delay);
        }
    }
}

/**
 * A network-level failure worth retrying: undici's bare "fetch failed"
 * (DNS, connect, TLS, reset), an AbortSignal.timeout abort, or an HTTP 429/5xx
 * thrown as "... HTTP <status> ...". HTTP 4xx is never retried.
 * Kept identical to the copy in ibkr_flex.js.
 */
function isTransientFetchError(e) {
    return (
        (e instanceof TypeError && e.message === "fetch failed") ||
        e?.name === "TimeoutError" ||
        /HTTP (429|5\d\d)/.test(e?.message || "")
    );
}

/** e.message plus Node's hidden cause (e.g. read ECONNRESET) when present. */
function describeError(e) {
    return e.cause?.message ? `${e.message} (${e.cause.message})` : e.message;
}

const sha256 = (content) => createHash("sha256").update(content).digest("hex");

/**
 * Hash of the OneDrive version the local file was last in step with. It is a
 * file next to the Portfolio file, so it survives a container restart.
 */
const baseFile = (localPath) => `${localPath}.base`;

/** Fetch the Portfolio file as it is in OneDrive now, and where to replace it. */
async function downloadRemote(token) {
    // Step 1: find the shared folder (it may be a shortcut)
    const itemResp = await fetch(
        "https://graph.microsoft.com/v1.0/me/drive/root:/Portfolio",
        {
            headers: { Authorization: `Bearer ${token}` },
            signal: AbortSignal.timeout(10000),
        },
    );
    if (!itemResp.ok)
        throw new Error(
            `Could not resolve the OneDrive folder: HTTP ${itemResp.status}`,
        );
    const item = await itemResp.json();
    const remote = item.remoteItem;

    let downloadUrl;
    let eTag;
    let uploadUrl =
        "https://graph.microsoft.com/v1.0/me/drive/root:/Portfolio/Portfolio.portfolio:/content";
    if (remote) {
        // Shared folder from another drive
        const driveId = remote.parentReference.driveId;
        const folderId = remote.id;
        uploadUrl = `https://graph.microsoft.com/v1.0/drives/${driveId}/items/${folderId}:/Portfolio.portfolio:/content`;
        const childrenUrl = `https://graph.microsoft.com/v1.0/drives/${driveId}/items/${folderId}/children?select=name,eTag,@microsoft.graph.downloadUrl`;
        const childrenResp = await fetch(childrenUrl, {
            headers: { Authorization: `Bearer ${token}` },
            signal: AbortSignal.timeout(30000),
        });
        if (!childrenResp.ok)
            throw new Error(
                `List shared folder failed: HTTP ${childrenResp.status}`,
            );
        const children = await childrenResp.json();

        for (const child of children.value || []) {
            if (child.name === "Portfolio.portfolio") {
                downloadUrl = child["@microsoft.graph.downloadUrl"];
                eTag = child.eTag;
                break;
            }
        }
    } else {
        // Direct file in user's drive
        downloadUrl = item["@microsoft.graph.downloadUrl"];
        eTag = item.eTag;
    }

    if (!downloadUrl) {
        throw new Error("Portfolio.portfolio not found in shared folder");
    }

    // Step 2: Download via pre-signed URL (no auth needed)
    const dlResp = await fetch(downloadUrl, {
        signal: AbortSignal.timeout(60000),
    });
    if (!dlResp.ok)
        throw new Error(`Download failed: HTTP ${dlResp.status}`);

    return { content: Buffer.from(await dlResp.arrayBuffer()), eTag, uploadUrl };
}

/**
 * Download latest Portfolio.portfolio from OneDrive.
 * Transient failures are retried (default 30s, then 60s, 90s per leg).
 * @param {string} [localPath] - Local destination path
 * @returns {Promise<{success: boolean, data?: string, path?: string, error?: string}>}
 */
export async function pullFromOneDrive(
    localPath,
    { retryDelays = [30000, 60000], retryBudgetMs = 90000 } = {},
) {
    const retry = { retryDelays, retryBudgetMs, started: Date.now() };
    const ppXmlPath =
        localPath ||
        process.env.PP_XML_PATH ||
        "/data/onedrive/Portfolio/Portfolio.portfolio";

    try {
        const token = await getAccessToken(retry);

        const { content } = await withRetry(() => downloadRemote(token), retry);

        // Ensure parent directory exists
        const { dirname } = await import("path");
        const { mkdirSync, existsSync: fsExists } = await import("fs");
        const dir = dirname(ppXmlPath);
        if (!fsExists(dir)) mkdirSync(dir, { recursive: true });

        // Atomic replace: readers never see a partial file.
        const tmpPath = `${ppXmlPath}.tmp`;
        writeFileSync(tmpPath, content);
        renameSync(tmpPath, ppXmlPath);
        writeFileSync(baseFile(ppXmlPath), sha256(content));
        return { success: true, path: ppXmlPath };
    } catch (e) {
        return { success: false, error: describeError(e) };
    }
}

/**
 * Upload the portfolio file to OneDrive, but only over the version it was
 * downloaded from. If the OneDrive file changed since (saved in Portfolio
 * Performance during a sync), nothing is uploaded: the local version is kept
 * as a .conflict-<time> copy and the result has conflict: true.
 * Transient failures are retried (default 30s, then 60s, 90s per leg). Every
 * attempt compares again, so an upload whose reply was lost counts as done.
 * @param {string} localPath - Local file path to upload
 * @returns {Promise<{success: boolean, path?: string, error?: string, conflict?: boolean}>}
 */
export async function pushToOneDrive(
    localPath,
    { retryDelays = [30000, 60000], retryBudgetMs = 90000 } = {},
) {
    const retry = { retryDelays, retryBudgetMs, started: Date.now() };
    if (!localPath) {
        localPath =
            process.env.PP_XML_PATH ||
            "/data/onedrive/Portfolio/Portfolio.portfolio";
    }

    try {
        const token = await getAccessToken(retry);

        if (!existsSync(localPath)) {
            throw new Error(`Local file not found: ${localPath}`);
        }
        const content = readFileSync(localPath);
        const localHash = sha256(content);
        const base = existsSync(baseFile(localPath))
            ? readFileSync(baseFile(localPath), "utf8")
            : null;

        // Resolves to null when OneDrive answers 412: the item changed between
        // the download and the upload, so the caller has to compare again.
        const compareAndUpload = async () => {
            const remote = await downloadRemote(token);
            const remoteHash = sha256(remote.content);
            if (remoteHash === localHash) return { success: true };
            if (remoteHash !== base) return { success: false, conflict: true };

            const headers = {
                Authorization: `Bearer ${token}`,
                "Content-Type": "text/plain",
            };
            if (remote.eTag) headers["If-Match"] = remote.eTag;
            const resp = await fetch(
                `${remote.uploadUrl}?@microsoft.graph.conflictBehavior=replace`,
                {
                    method: "PUT",
                    headers,
                    body: content,
                    signal: AbortSignal.timeout(30000),
                },
            );
            if (resp.status === 412) return null;
            if (!resp.ok) {
                const errText = await resp.text();
                throw new Error(
                    `Upload failed: HTTP ${resp.status}: ${errText.slice(0, 200)}`,
                );
            }
            return { success: true };
        };

        const result = await withRetry(
            async () => (await compareAndUpload()) ?? (await compareAndUpload()),
            retry,
        );
        if (!result) {
            throw new Error("Upload failed: HTTP 412: OneDrive says the file keeps changing");
        }
        if (result.conflict) {
            const copy = `${localPath}.conflict-${new Date().toISOString().replace(/[:.]/g, "-")}`;
            writeFileSync(copy, content);
            return {
                ...result,
                error:
                    "Portfolio file changed in OneDrive since the last download, nothing uploaded; " +
                    `the tracker's version is kept in ${copy}. The next pull takes the OneDrive version: ` +
                    "a sync imports IBKR trades again, but anything entered by hand must be entered again",
            };
        }
        writeFileSync(baseFile(localPath), localHash);
        return { success: true, path: "Portfolio.portfolio" };
    } catch (e) {
        return { success: false, error: describeError(e) };
    }
}

/**
 * Upload one backup file into the folder the user shares with this account
 * (ONEDRIVE_BACKUP_FOLDER, default "Flyio"), replacing a file of the same
 * name. A shared folder lives on his drive, not this account's, so it is found
 * by search (sharedWithMe does not list every share) and written by drive id.
 * A single PUT is fine up to 250 MB; the bytes are never written to disk here.
 * @param {string} name - file name, no slashes
 * @param {Uint8Array} bytes
 */
export async function uploadBackup(name, bytes) {
    // name may hold subfolders ("2026-11/x.zip"); Graph creates any that are missing.
    const parts = name.split("/");
    if (parts.some((p) => !p || p === "." || p === ".." || /[\\:]/.test(p))) {
        throw new Error(`Unsafe backup name: ${name}`);
    }
    const folder = process.env.ONEDRIVE_BACKUP_FOLDER || "Flyio";
    const token = await getAccessToken();
    const headers = { Authorization: `Bearer ${token}` };
    const search = await fetch(
        `https://graph.microsoft.com/v1.0/me/drive/search(q='${encodeURIComponent(folder)}')`,
        { headers, signal: AbortSignal.timeout(15000) },
    );
    if (!search.ok) throw new Error(`OneDrive search for ${folder} failed: HTTP ${search.status}`);
    const match = ((await search.json()).value || []).find(
        (i) => i.name === folder && (i.remoteItem?.folder || i.folder),
    );
    if (!match) throw new Error(`OneDrive folder "${folder}" not found; share it with this account`);
    const ref = match.remoteItem || match;
    const resp = await fetch(
        `https://graph.microsoft.com/v1.0/drives/${ref.parentReference.driveId}/items/${ref.id}:/${parts.map(encodeURIComponent).join("/")}:/content?@microsoft.graph.conflictBehavior=replace`,
        {
            method: "PUT",
            headers: { ...headers, "Content-Type": "application/octet-stream" },
            body: bytes,
            signal: AbortSignal.timeout(120000),
        },
    );
    if (!resp.ok) {
        throw new Error(`OneDrive upload ${name} failed: HTTP ${resp.status}: ${(await resp.text()).slice(0, 200)}`);
    }
    return (await resp.json()).name || name;
}

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}
