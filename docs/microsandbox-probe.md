# Microsandbox fixed isolation probe

The opt-in MCP tool `magnitude_microsandbox_probe` runs a fixed fixture, not user-supplied commands. It uses the separately provisioned Microsandbox 0.8.4 / microsandbox-core 0.8.4 runtime and the pinned Alpine fixture image. Configure `MAGNITUDE_MICROSANDBOX_ROOT` to an operator-owned directory containing the pinned `venv`, `requirements.lock`, `fixture-image.txt`, and prepared `runtime/cache` and `runtime/run` directories.

Missing configuration or a mismatched pin/cache is rejected. Runtime presence in the inventory is not live health. The probe does not discover or load an inference model. Two fresh microVMs are created serially using a deny-all network policy. The fixture checks Linux, absence of the injected host-only marker, ability to write a marker in guest one, and absence of that marker in guest two.

On Windows/WHP the guest can expose an Ethernet interface and default route even under `Network.none()`. Therefore the probe reports the requested deny-all policy separately from empirical network enforcement, which remains unverified. It does not certify network isolation or all host-environment separation.

The probe has bounded worker execution and no host-command fallback. It never sets `sandbox_active` or authorizes SDK shell execution. Cleanup after forced worker termination and full isolation enforcement need separate verification.

Live validation on 2026-12-11: the MCP tool completed on the pinned Windows runtime with two guest checks, model discovery was not called, and `sandbox_active` stayed false.
