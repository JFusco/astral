# Python engine work

Use the [repository rules](../AGENTS.md) and
[engine agreement](../docs/ENGINE-BOUNDARIES.md) for every change.
Run repository commands from the Git root.

## Where to add code

Use `backend/engines/<domain>/<behavior>.py` for new engine logic.
Choose the domain that owns the decision. For example, Telemetry measures
usage. Accounting prices it. Reporting displays the resulting statement.

- Keep new engine `__init__.py` files empty. Import modules by their
  `backend` paths. Never add an engine directory to `sys.path`.
- Avoid work at import time. Start workers and open provider connections
  only through explicitly authorized entry points.
- Pass explicit inputs and versioned results across domains. Import the
  public contract or function a caller needs. Do not reach into another
  domain's private state or use a registry to hide a dependency cycle.
- Keep provider access, persistence and scheduling outside pure decisions.
  A calculation must not import a running service to get its inputs.
- Keep separate behaviors in separate modules when their dependencies,
  callers or reasons to change differ. Extract shared code only for a
  demonstrated common contract with a named owner.
- Keep protected code and its import resolution stable. Never introduce
  a same-name directory alongside an existing protected Python module.

## How to verify a change

Keep backend tests discoverable in `tests/test_*.py`. Exercise the public
decision, refusal and recovery behavior with controlled clocks and invented
records. For moves, compare the collected test identities and verify old
protected module paths and new public imports in fresh interpreters.
Apply the root verification and review process. A passing synthetic fixture
does not establish broker behavior, authority or performance.
