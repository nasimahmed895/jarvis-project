# Master Plan

> Owned by: project-analyst. Last updated 2026-11-30 (after cycle 1 + business-manager requirement).

## Goals
1. Reliable, autonomous personal AI assistant (voice, memory, web, computer control) on Mac M1 8GB.
2. Multi-provider AI (Claude / OpenAI / Gemini) with manual/auto/rotation/fallback/cross-verify, shared context. (Library done cycle 1; wiring pending.)
3. Three unified modes — Personal, Autonomous Workspace, Autonomous Business Manager — on ONE brain. Design: `BUSINESS_MANAGER_DESIGN.md`.
4. Android (Flutter) client of the Mac backend over LAN / Tailscale.
5. Continuous, measurable, evidence-based improvement.

## Non-goals
- Separate web dashboard (initial cycles); second AI brain; cloud autonomy loops without budget/approval; live-money connectors before sandbox tests + owner approval.

## Acceptance criteria (global)
Tests green (currently 909 passed / 4 skipped); no unverified claims in reports; every approval-class action fail-closed; no secrets in git; original project never modified without owner approval.

## Constraints
8GB RAM, moderate budget, no new heavy deps, bounded retries, human approval between cycles.

## Risks
See CYCLE1_REPORT.md §M and BUSINESS_MANAGER_DESIGN.md §5.

## Open questions
Owner answers needed: see BUSINESS_MANAGER_DESIGN.md §6, trust-mode policy, test deletion intent, temporary Gemini key.
