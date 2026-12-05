/**
 * IBKR Flex Web Service — pull latest flex query XML.
 *
 * The IBKR Flex Web Service is a REST endpoint that returns flex query
 * results. Uses a two-step protocol: first request may return a reference
 * code requiring a second request to fetch the actual data.
 *
 * Env vars:
 *   IBKR_FLEX_TOKEN    — token from Account Management → Reports → Flex Web Service
 *   IBKR_FLEX_QUERY_ID  — flex query ID from Account Management → Reports → Flex Queries
 */

const IBKR_SEND_URL =
    "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest";
const USER_AGENT = "Node.js/24";

/**
 * The error string `pullFlexXml` returns when the integration is not configured.
 *
 * Both reporting surfaces key off this exact value to tell "this deployment
 * does not use IBKR flex" apart from "the flex call failed", so the MCP
 * renderer and the shell parser can agree. Changing the wording means changing
 * every consumer.
 */
export const NOT_CONFIGURED_ERROR = "Not configured";

/**
 * Check if the IBKR Flex response XML indicates a failure.
 * @param {string} xml - Raw XML response from IBKR
 * @returns {{isFail: boolean, errorCode?: string, errorMessage?: string}|null}
 *          null if the response isn't a FlexStatementResponse at all
 */
function checkFlexError(xml) {
    if (!xml.includes("<Status>Fail</Status>")) return null;
    const codeMatch = xml.match(/<ErrorCode>(.*?)<\/ErrorCode>/);
    const msgMatch = xml.match(/<ErrorMessage>(.*?)<\/ErrorMessage>/);
    return {
        isFail: true,
        errorCode: codeMatch ? codeMatch[1] : "unknown",
        errorMessage: msgMatch ? msgMatch[1] : "Unknown IBKR Flex error",
    };
}

/**
 * A network-level failure worth retrying: undici's bare "fetch failed"
 * (DNS, connect, TLS, reset), an AbortSignal.timeout abort, or an HTTP 429/5xx
 * thrown as "... HTTP <status> ...". HTTP 4xx and IBKR <Status>Fail</Status>
 * responses (returned, not thrown) are never retried.
 * Kept identical to the copy in onedrive.js.
 */
function isTransientFetchError(e) {
    return (
        (e instanceof TypeError && e.message === "fetch failed") ||
        e?.name === "TimeoutError" ||
        /HTTP (429|5\d\d)/.test(e?.message || "")
    );
}

/**
 * Turn an IBKR Fail response into the leg result. Error 1003 (statement not
 * available) is skipped, not failed: the Flex Query period is multi-day, so
 * the next successful run imports the missed day. It is never retried either,
 * because it is a deterministic IBKR refusal and refusals count toward the
 * 1025 lock.
 */
function flexFailure(flexError) {
    console.log(
        JSON.stringify({
            event: "ibkr_flex_error",
            errorCode: flexError.errorCode,
            errorMessage: flexError.errorMessage,
        }),
    );
    return {
        success: false,
        ...(flexError.errorCode === "1003" && { skipped: true }),
        error: `IBKR Flex error ${flexError.errorCode}: ${flexError.errorMessage}`,
    };
}

/**
 * Pull the latest IBKR flex query XML.
 *
 * Transient fetch failures are retried up to 3 attempts total (delays 30s,
 * then 60s), restarting from SendRequest because a reference code may be
 * single-use. Retrying stops once elapsed time plus the next delay would
 * exceed retryBudgetMs, so a hanging fetch cannot burn the sync's curl budget.
 * @returns {Promise<{success: boolean, xml?: string, error?: string, skipped?: boolean}>}
 */
export async function pullFlexXml({
    retryDelays = [30000, 60000],
    retryBudgetMs = 90000,
} = {}) {
    const token = process.env.IBKR_FLEX_TOKEN;
    const queryId = process.env.IBKR_FLEX_QUERY_ID;

    if (!token || !queryId) {
        console.log(
            JSON.stringify({
                event: "ibkr_flex_skipped",
                reason: "IBKR_FLEX_TOKEN or IBKR_FLEX_QUERY_ID not set",
            }),
        );
        // `skipped` separates configuration absence from a remote failure.
        // Without it every consumer sees success:false and reports a failing
        // leg on every run, which trains the operator to ignore the line that
        // #627 exists to make trustworthy. See NOT_CONFIGURED_ERROR.
        return {
            success: false,
            skipped: true,
            error: NOT_CONFIGURED_ERROR,
        };
    }

    const started = Date.now();
    for (let attempt = 0; ; attempt++) {
        try {
            return await requestFlexOnce(token, queryId);
        } catch (e) {
            const delay = retryDelays[attempt];
            if (
                delay !== undefined &&
                isTransientFetchError(e) &&
                Date.now() - started + delay <= retryBudgetMs
            ) {
                await sleep(delay);
                continue;
            }
            // Node's "fetch failed" hides the reason in e.cause (e.g.
            // getaddrinfo ENOTFOUND); keep it so the log names the hop.
            const error = e.cause?.message
                ? `${e.message} (${e.cause.message})`
                : e.message;
            console.log(JSON.stringify({ event: "ibkr_flex_error", error }));
            return { success: false, error };
        }
    }
}

/** One SendRequest (+ GetStatement) round trip; throws on transport errors. */
async function requestFlexOnce(token, queryId) {
    // Step 1: Request the flex statement
    const params = new URLSearchParams({ t: token, q: queryId, v: "3" });
    const resp = await fetch(`${IBKR_SEND_URL}?${params}`, {
        headers: { "User-Agent": USER_AGENT },
        signal: AbortSignal.timeout(30000),
    });

    if (!resp.ok) {
        throw new Error(`IBKR Flex Web Service returned HTTP ${resp.status}`);
    }

    const text = await resp.text();

    // Check if the response indicates a failure (e.g. token expired)
    const flexError = checkFlexError(text);
    if (flexError) return flexFailure(flexError);

    // Step 2: Fetch the statement using the reference code
    // Response: <FlexStatementResponse><Status>Success</Status><ReferenceCode>1234567890</ReferenceCode><url>...</url></FlexStatementResponse>
    if (text.includes("<ReferenceCode>")) {
        const refMatch = text.match(/<ReferenceCode>(.*?)<\/ReferenceCode>/);
        const urlMatch = text.match(/<Url>(.*?)<\/Url>/);
        if (!refMatch) {
            throw new Error("ReferenceCode found but could not extract value");
        }

        // Use the URL from the response (can be gdcdyn, ndcdyn, etc.)
        const getUrl = urlMatch
            ? urlMatch[1]
            : "https://gdcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement";

        const refParams = new URLSearchParams({
            t: token,
            q: refMatch[1],
            v: "3",
        });
        const refResp = await fetch(`${getUrl}?${refParams}`, {
            headers: { "User-Agent": USER_AGENT },
            signal: AbortSignal.timeout(30000),
        });

        if (!refResp.ok) {
            throw new Error(
                `IBKR Flex reference request failed: HTTP ${refResp.status}`,
            );
        }

        const refText = await refResp.text();

        // Check the second response for failures too
        const refFlexError = checkFlexError(refText);
        if (refFlexError) return flexFailure(refFlexError);

        return { success: true, xml: refText };
    }

    // Step 1 response may contain the data directly (Status=Success with inline data)
    return { success: true, xml: text };
}

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

// Allow running directly: node src/ibkr_flex.js [output-path]
if (process.argv[1]?.endsWith("ibkr_flex.js")) {
    const { writeFileSync } = await import("fs");
    const result = await pullFlexXml();
    if (result.success) {
        const outPath = process.argv[2] || "/tmp/ibkr-flex.xml";
        writeFileSync(outPath, result.xml);
        console.log(`Written ${result.xml.length} bytes to ${outPath}`);
    } else {
        console.error("Failed:", result.error);
        process.exit(1);
    }
}
