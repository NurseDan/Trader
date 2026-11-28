# Configuration

`simulation.toml` matches the actual flat configuration loader in
`dobar_quant.config.load_config`. Missing fields use validated defaults; unknown
fields, float-valued money, live execution, automatic paper arming, endpoint
overrides and external execution flags are rejected.

The CLI and local web service deliberately expose a fixed offline simulation.
Their supported options are shown by `python -m dobar_quant --help`. The flat
profile is for explicit trusted Python composition, not a browser-editable file.
Changing policy on an existing state directory is rejected; use a new isolated
state directory for a different experiment.

The earlier nested profile examples are retained under
`docs/implementation/design_profiles/` as design history. They are not accepted
by the runtime loader.

`codex.config.fragment.toml` remains an opt-in development-role template. Confirm
its schema against the Codex client installed on the Mac before merging it into
project configuration. It is not automatically applied, does not alter global
settings, and does not confer broker permissions. Role assignments and actual
integration evidence are in `planning/`.
