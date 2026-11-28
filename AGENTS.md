# Engineering instructions

- Inspect existing implementations, interfaces, tests, and working-tree changes before adding or changing functionality.
- Reuse existing abstractions and contracts; do not replace a working interface with an obsolete illustrative design.
- Implement one explicitly authorized iteration at a time. Do not expand scope or infer authorization for adjacent work.
- Prefer focused, deterministic offline tests with synthetic data. Avoid unnecessary cloud LLM/API calls; live-provider checks must be explicitly authorized and opt-in.
- Never access personal psychological data during development without explicit authorization. Do not open, import, transmit, or inspect user essays or databases unless specifically authorized.
- Never fabricate test results, measurements, reviews, or acceptance status. Distinguish implemented, planned, mocked, live-provider, hardware-verified, and clinically reviewed capabilities.
- Keep documentation synchronized with actual implementation and verification; do not mark incomplete gates complete.
- Preserve privacy, encryption, local-only STT/TTS, data minimization, user control, and safety requirements.
- Avoid speculative abstractions, unnecessary infrastructure, unrelated refactoring, and changes outside the authorized scope.
