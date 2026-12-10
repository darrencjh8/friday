QUESTIONS
q: Which unified credential value applies to the router? | a: the existing Hermes browser Webapp sign-in password, copied into the darren-prod environment secret LITELLM_MASTER_KEY on 2026-12-10 by piping the live container value straight to gh secret set (value never printed); secret list confirms the update timestamp
q: When is the dead GitHub secret deleted? | a: only after this change merges and the deploy from main succeeds, because the current deploy.sh preflight still requires the variable until this change lands
q: Do the codex-router repository references to the name also go? | a: no — its configuration docs note and its entrypoint test asserting the name never returns are guards in the repo that owns the behaviour, not deployment plumbing
q: What breaks for the owner pages when the fallback goes? | a: reminders-server.py and networth-server.py read CODEX_ROUTER_AUTH_PASSWORD first for EDIT_TOKEN, ahead of REMINDERS_EDIT_TOKEN. Removing it keeps two paths: ROUTER_KEY_SHA256 (the unified LITELLM_MASTER_KEY by hash, computed by deploy.sh only when the key is present) and REMINDERS_EDIT_TOKEN. A browser presenting only the old shared password loses edit access; the unified password works through the hash path once both deploy workflows pass the key
q: Does the manual router deploy path carry the unified key? | a: it did not — deploy-codex-router.yml never passed LITELLM_MASTER_KEY, so a manual dispatch recreated the router unkeyed. This change adds the passthrough beside the deleted line

# Plan: remove dead CODEX_ROUTER_AUTH_PASSWORD plumbing (friday#483)

## Goal

Delete every friday reference to `CODEX_ROUTER_AUTH_PASSWORD` in production
code, configuration, and documentation: the two workflow environment
passthroughs, the `deploy.sh` preflight requirement, both compose
environment entries (router colours and hermes), the two s6 re-exports, the
legacy EDIT_TOKEN fallback in the reminders and net worth servers, the
operations doc sentence, and the test pins that assert its presence. The
router never reads the variable; the manager write key is
`LITELLM_MASTER_KEY`, which the owner has just unified with the Hermes
browser Webapp sign-in password as one password-manager-managed secret. The
literal name survives only inside absence-pin assertions in tests and in
this plan file.

## Current behaviour (grounded in the code)

- `.github/workflows/deploy.yml` passes
  `CODEX_ROUTER_AUTH_PASSWORD: ${{ secrets.CODEX_ROUTER_AUTH_PASSWORD }}`
  into the deploy environment and also passes `LITELLM_MASTER_KEY`.
  `.github/workflows/deploy-codex-router.yml` passes the CODEX line but no
  `LITELLM_MASTER_KEY` at all, so a manual dispatch of that workflow
  recreates the router with an empty master key (state-file key instead)
  and no `ROUTER_KEY_SHA256` for the owner pages.
- `modules/docker-compose.yml` puts
  `CODEX_ROUTER_AUTH_PASSWORD=${CODEX_ROUTER_AUTH_PASSWORD}` in the shared
  `x-codex-router-color` environment anchor (both colours inherit it) and
  the same name in the hermes service environment.
- `modules/deploy.sh` requires it in the router preflight section with
  `check_var "CODEX_ROUTER_AUTH_PASSWORD" ""`, directly above the
  `LITELLM_MASTER_KEY` optional check. Later, when `LITELLM_MASTER_KEY` is
  set, deploy.sh exports only its SHA-256 as `ROUTER_KEY_SHA256` for the
  owner pages.
- `modules/hermes/scripts/reminders-server.py` and `networth-server.py`
  both do `EDIT_TOKEN = os.environ.get("CODEX_ROUTER_AUTH_PASSWORD") or
  os.environ.get("REMINDERS_EDIT_TOKEN", "")`, accept the token by
  constant-time compare, and separately accept the router manager key by
  `ROUTER_KEY_SHA256` hash. Both s6 run files (`reminders/run`,
  `networth/run`) re-export the CODEX variable under the comment "Older
  shared edit password, still accepted while set."
  `docs/operations.md` documents the same fallback order.
- Tests pin the plumbing in four files: `test_deploy_workflow_router.py`
  asserts the deploy.yml line is present (and reads no other workflow);
  `test_codex_router_rolling_update.py` requires the name in the colour
  environment and asserts normalisation runs before its `check_var`;
  `test_reminders_server.py` and `test_networth_server.py` pin the
  CODEX-first EDIT_TOKEN priority.
- The router itself never reads the name: in the codex-router repository
  the only occurrences are the configuration doc's "Not here" note and an
  entrypoint test asserting the name is absent from the entrypoint and
  installer.

## Change

1. `.github/workflows/deploy.yml`: delete the
   `CODEX_ROUTER_AUTH_PASSWORD` environment line.
2. `.github/workflows/deploy-codex-router.yml`: delete the CODEX line; add
   `LITELLM_MASTER_KEY: ${{ secrets.LITELLM_MASTER_KEY }}` in its place,
   mirroring deploy.yml.
3. `modules/docker-compose.yml`: delete the CODEX entry from the
   `x-codex-router-color` anchor and from the hermes service environment.
4. `modules/deploy.sh`: delete the `check_var "CODEX_ROUTER_AUTH_PASSWORD"`
   line. The `LITELLM_MASTER_KEY` optional check, its comment, and the
   `ROUTER_KEY_SHA256` computation stay.
5. `modules/hermes/scripts/reminders-server.py` and `networth-server.py`:
   `EDIT_TOKEN` becomes `os.environ.get("REMINDERS_EDIT_TOKEN", "")` only.
   Trim the docstring/comment wording that describes the older shared
   password; the `ROUTER_KEY_SHA256` path and `edit_key_ok` logic otherwise
   stay.
6. `modules/hermes/webui/s6-rc.d/reminders/run` and `networth/run`: delete
   the CODEX export line and its comment.
7. `docs/operations.md`: replace the "older shared passwords" sentence with
   the remaining fallback order (router key by hash, else
   `REMINDERS_EDIT_TOKEN` while set).
8. Tests:
   - `test_deploy_workflow_router.py`: replace the presence assertion with
     absence assertions over deploy.yml, and read
     deploy-codex-router.yml to assert the CODEX line is absent and the
     `LITELLM_MASTER_KEY` passthrough is present in both workflows.
   - `test_codex_router_rolling_update.py`: drop the name from the required
     colour-environment key list; add absence assertions (no
     colour or hermes environment entry, name absent from deploy.sh) so a
     reintroduced line fails; drop the ordering assertion against the
     deleted `check_var` (the `MODEL_API_KEY` one stays) and trim that
     test's comment.
   - `test_reminders_server.py` (`test_router_key_wins_then_reminders_token`)
     and `test_networth_server.py` (`test_edit_token_is_the_router_key`):
     keep the legacy variable set in the environment and assert
     `EDIT_TOKEN` still resolves to the reminders token, proving the
     fallback is gone; keep the hash-path tests unchanged.

No other file changes. `LITELLM_MASTER_KEY` handling besides step 2, the
Hermes Webapp basic-auth pair, and the codex-router repository are
untouched.

## Tests

RED first, against base with the updated test files overlaid:

- `modules.tests.test_deploy_workflow_router.DeployWorkflowRouterTests`:
  absence assertions fail at base for both workflow lines, and the
  `LITELLM_MASTER_KEY` presence assertion fails at base for
  deploy-codex-router.yml.
- `modules.tests.test_codex_router_rolling_update.CodexRouterRollingUpdateTests.test_colors_share_one_image_and_keep_the_router_env`
  extended with absence assertions: fails at base while either compose
  entry or the deploy.sh check exists.
- `test_reminders_server` and `test_networth_server` EDIT_TOKEN tests:
  with the legacy variable set, base resolves EDIT_TOKEN to it (priority
  order) and fails; HEAD resolves to the reminders token.
- `test_colour_normalisation_runs_before_the_router_preflight` passes at
  base and at HEAD (remaining assertions unchanged); not part of the RED
  claim.

Commands (interpreter from the primary checkout venv, absolute path so the
throwaway mutation worktree can run them):

- Mutation (RED at base, green at HEAD):
  `/home/darren/workspace/friday/.venv/bin/python -m unittest modules.tests.test_deploy_workflow_router modules.tests.test_codex_router_rolling_update modules.tests.test_reminders_server modules.tests.test_networth_server`
- Full relevant suite at HEAD: `/home/darren/workspace/friday/.venv/bin/python -m unittest discover -s modules/tests -p 'test_*.py'`
  (the same discovery CI runs), plus a search for the name over
  `.github`, `modules`, and `docs/operations.md` showing hits only in
  `modules/tests` absence pins.

## Rollout

1. This change merges through the normal PR flow; the push-to-main deploy
   then runs without the variable in either workflow environment, either
   compose environment, or the preflight, and with the unified key reaching
   the router and the page hash on both deploy paths.
2. After that deploy succeeds, delete the dead secret:
   `gh secret delete CODEX_ROUTER_AUTH_PASSWORD --env darren-prod`
   (repository `darrencjh8/friday`). Deleting it earlier would fail the
   current preflight on any intervening deploy.
3. Verify the unified credential on the live stack without printing it:
   compare a hash of the Hermes container's
   `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` with a hash of the running router
   colour's `LITELLM_MASTER_KEY` in one shell pipeline that prints only
   equal/not-equal.

## Risks

- Page clients presenting only the old shared password as the edit key lose
  edit access; the unified password works via `ROUTER_KEY_SHA256`, and
  `REMINDERS_EDIT_TOKEN` still works where set. A browser-saved old token
  must be replaced.
- Home-network clients presenting the old master key as a bearer token on
  :4100 will be refused after the unified secret deploys. That is the
  intended effect of the unification the owner requested; loopback, Docker,
  tailnet, and trusted-IP callers never needed the key.
- A deploy that starts before this change merges still requires the
  secret; it therefore stays until step 2 of Rollout. No window exists
  where merged code needs a deleted secret.
