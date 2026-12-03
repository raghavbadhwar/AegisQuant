# C28 browser filing recovery

Base commit `29406983a97c6fc02c4e19a5f8b47358bbbc0bf4`.

- Builder owns `apps/terminal/src/filingDesk.tsx`. New drafts save the operation
  identity and recovery mode before sending the request. Retrying after response
  loss uses the original request and older drafts retain legacy mode.
- Independent acceptance owns `apps/terminal/tests/filing-recovery.spec.ts`.
  Exercise response loss after server commit, reload, final receipt lookup,
  legacy mode and explicit restart after a conflict. Seal and run on the base.
- A separate reviewer checks the exact patch for command identity, stale
  responses, receipt integrity and user intent. Review any changed bytes again.
- Integrate only the reviewed source and sealed acceptance. Release with the
  production terminal build, Chromium journeys and the repository quality,
  paper determinism and reconciliation checks. Verify exact push and PR CI.

The current automated web verifier accepts paths under `apps/desk`. This ticket
uses the factory role exchange with the terminal's own build and browser checks.
