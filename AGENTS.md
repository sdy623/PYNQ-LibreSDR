# PYNQ-LibreSDR contributor instructions

Read README.md, release.json, and the documentation for the component being
changed before editing. English (en-US) is primary; keep README.zh-CN.md in
sync with user-facing behavior.

## Evidence and hardware boundaries

- Separate source inspection, host tests, image validation, and board results.
  Use VERIFIED, USER-REPORTED, HYPOTHESIS, and PENDING where status matters.
- Preserve pinned dependencies, approved hardware inputs, existing output
  directories, and user data. Use a new build run for changed inputs.
- Do not write SD cards, flash QSPI, change live radio state, or run a new
  hardware image without the user's explicit authorization for that action.
- Never enable TX as part of a receive test. Keep the DDS-zero startup policy
  and the distinction between a driver profile and physical chip identity.
- Do not replace the FPGA while Linux IIO owns its devices. PYNQ's software
  environment is optional; the static ADI hardware is not a hot-swap overlay.
- Keep board parameters and their evidence together. Do not import another
  board's PS7, DDR, pin mapping, XSA, bitstream, or boot binaries.

## Implementation

- Development uses gpt-6-astra: medium for bounded modules, high for integration,
  xhigh for complex algorithms, and max for boot/release or board-risk changes.
- Give one owner each shared write area. Do not reset, clean, or overwrite an
  existing dirty checkout. Update dependencies explicitly in reviewable work.
- Keep old command entry points usable under their documented contract.
- Test the changed success and failure paths. Report actual board tests only
  when the named candidate was tested on the board.
- Never commit credentials, private disk identifiers, host-specific caches,
  proprietary tool installations, or generated whole-card images.
- Release artifacts must retain corresponding source and license provenance;
  see NOTICE and bootkit/REFERENCES.md.
