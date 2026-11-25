# Social post and blog outline (bonus prizes)

Both must be published during the submission period (before Dec 4, 2026, 2:00 PM PT), and their URLs go in the Devpost form. Judges favor original thoughts over AI-written text, so rewrite these in your own voice.

## Social Blitz post (X / LinkedIn)

The post must **start** with the hashtag.

> #KiroweenHackathon26 My favorite thing about Kiro: steering files that actually change behavior. I wrote one rule, "never fabricate file paths or call relationships", and Kiro turned it into a parser that refuses to guess, AI citations filtered against the real graph, and a pre-push hook that blocks leaked keys. It changed how I build: spec first, rules as hooks, and the agent fixes its own failing tests on the next prompt. Built LegacyLens, a codebase archaeologist for legacy repos: https://legacylens-eight.vercel.app

Attach a 20-second screen capture of clicking `auth.py` and the blast radius lighting up.

## Blog post outline (Dev.to / Medium / Hashnode)

Title: "Building a codebase archaeologist with Kiro for Kiroween 2026"

1. **The problem** (with a screenshot of a tangled legacy repo).
2. **Spec first:** how Kiro's review of the spec found 10 ambiguities before any code was written.
3. **One steering rule that shaped everything:** "never fabricate", and the four places it shows up in the code.
4. **Hooks as guardrails:** the surface-failing-checks loop, and the release gate catching the hidden `frontend/lib/`.
5. **Property-based tests:** seven invariants, and the mutation check that proved they work.
6. **The Frankenstein seam:** matching a TypeScript `fetch` to a FastAPI route.
7. **What surprised me about Kiro** (your own story).
8. Links: the live app, the repo and the video.

The post must say it was written for the **Kiroween 2026 hackathon**.
