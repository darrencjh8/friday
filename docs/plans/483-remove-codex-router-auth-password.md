QUESTIONS
q: Which unified credential value applies to the router? | a: the existing Hermes browser Webapp sign-in password, copied into the darren-prod environment secret LITELLM_MASTER_KEY on 2026-12-10 by piping the live container value straight to gh secret set (value never printed); secret list confirms the update timestamp
q: When is the dead GitHub secret deleted? | a: only after this change merges and the deploy from main succeeds, because the current deploy.sh preflight still requires the variable until this change lands
q: Do the codex-router repository references to the name also go? | a: no — its configuration docs note and its entrypoint test asserting the name never returns are guards in the repo that owns the behaviour, not deployment plumbing
q: Can dropping the variable break any client? | assumption: no — a repo-wide search shows no code reads it; the manager authenticates with the bearer LITELLM_MASTER_KEY (codex-router docs/configuration.md, "Not here" section)

# Plan: remove dead CODEX_ROUTER_AUTH_PASSWORD plumbing (friday#483)

## Goal

Delete every friday reference to `CODEX_ROUTER_AUTH_PASSWORD`: the two
workflow environment passthroughs, the `deploy.sh` preflight requirement, the
router container environment entry, and the test pins that assert its
presence. The router never reads the variable; the manager write key is
`LITELLM_MASTER_KEY`, which the owner has just unified with the Hermes
browser Webapp sign-in password as one password-manager-managed secret.

## Current behaviour (grounded in the code)

- `.github/workflows/deploy.yml` passes
  `CODEX_ROUTER_AUTH_PASSWORD: ${{ secrets.CODEX_ROUTER_AUTH_PASSWORD }}`
  into the deploy environment, and
  `.github/workflows/deploy-codex-router.yml` does the same.
- `modules/docker-compose.yml` puts
  `CODEX_ROUTER_AUTH_PASSWORD=${CODEX_ROUTER_AUTH_PASSWORD}` in the shared
  `x-codex-router-color` environment anchor, so both colour containers
  receive it.
- `modules/deploy.sh` requires it in the router preflight section with
  `check_var "CODEX_ROUTER_AUTH_PASSWORD" ""`, directly above the
  `LITELLM_MASTER_KEY` optional check whose comment already describes the
  real manager key.
- Tests pin the dead plumbing in three places:
  `modules/tests/test_deploy_workflow_router.py` asserts the workflow line
  is present ("Credentials remain in secrets");
  `modules/tests/test_codex_router_rolling_update.py` lists the name among
  the colour environment keys it requires, and asserts the component
  normalisation loop runs before the `check_var` for it.
- The router itself never reads the name: in the codex-router repository the
  only occurrences are the configuration doc's "Not here" note and an
  entrypoint test asserting the name is absent from the entrypoint and
  installer.

## Change

1. `.github/workflows/deploy.yml`: delete the
   `CODEX_ROUTER_AUTH_PASSWORD` environment line.
2. `.github/workflows/deploy-codex-router.yml`: delete the same line.
3. `modules/docker-compose.yml`: delete the
   `CODEX_ROUTER_AUTH_PASSWORD=${CODEX_ROUTER_AUTH_PASSWORD}` entry from the
   `x-codex-router-color` anchor. Both colours inherit the anchor, so one
   deletion covers both.
4. `modules/deploy.sh`: delete the `check_var "CODEX_ROUTER_AUTH_PASSWORD"`
   line. The `LITELLM_MASTER_KEY` optional check and its comment stay.
5. `modules/tests/test_deploy_workflow_router.py`: replace the presence
   assertion with an absence assertion over the workflow text, keeping the
   neighbouring credential assertions.
6. `modules/tests/test_codex_router_rolling_update.py`: drop the name from
   the required colour-environment key list; in
   `test_colour_normalisation_runs_before_the_router_preflight` drop the
   ordering assertion against the deleted `check_var` (the
   `MODEL_API_KEY` ordering assertion stays) and trim the comment so it no
   longer describes an empty auth password.

No other file changes. `LITELLM_MASTER_KEY` handling, the Hermes Webapp
basic-auth pair, and the codex-router repository are untouched.

## Tests

RED first, against base with the updated test files overlaid:

- `modules.tests.test_deploy_workflow_router.DeployWorkflowRouterTests`
  (the test holding the "Credentials remain in secrets" assertions) must
  fail at base because the workflow still contains the line.
- `modules.tests.test_codex_router_rolling_update.CodexRouterRollingUpdateTests.test_colors_share_one_image_and_keep_the_router_env`
  must fail at base because the colour environment still carries the key.
- `test_colour_normalisation_runs_before_the_router_preflight` passes at
  base and at HEAD (its remaining assertions are unchanged); it is not part
  of the RED claim.

Commands (interpreter from the primary checkout venv, absolute path so the
throwaway mutation worktree can run them):

- Mutation (RED at base, green at HEAD):
  `/home/darren/workspace/friday/.venv/bin/python -m unittest modules.tests.test_deploy_workflow_router modules.tests.test_codex_router_rolling_update`
- Full relevant suite at HEAD: `/home/darren/workspace/friday/.venv/bin/python -m unittest discover -s modules/tests -p 'test_*.py'`
  (the same discovery CI runs), plus a repo-wide search showing zero
  remaining occurrences of the name in this repository.

## Rollout

1. This change merges through the normal PR flow; the push-to-main deploy
   then runs without the variable in the workflow environment, the compose
   environment, or the preflight.
2. After that deploy succeeds, delete the
   `darren-prod` environment secret `CODEX_ROUTER_AUTH_PASSWORD` with
   `gh secret delete`. Deleting it earlier would fail the current
   preflight on any intervening deploy.
3. Verify the unified credential on the live stack without printing it:
   compare a hash of the Hermes container's
   `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` with a hash of the running router
   colour's `LITELLM_MASTER_KEY` in one shell pipeline that prints only
   equal/not-equal, and confirm the 9119 serve entry stays absent
   (`tailscale serve status` on the server node; the `off` command already
   returned "handler does not exist" on 2026-12-10, so the entry is gone).

## Risks

- A deploy that starts before this change merges still requires the secret;
  the secret therefore stays until step 2 of Rollout. No window exists
  where merged code needs a deleted secret.
- Home-network clients presenting the old master key as a bearer token on
  :4100 will be refused after the unified secret deploys. That is the
  intended effect of the unification the owner requested; loopback, Docker,
  tailnet, and trusted-IP callers never needed the key.
