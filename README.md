# Lexis — Natural Spoken & Workplace English (`B2 → C2`)

Zero-build, offline-capable static web app ([`index.html`](index.html)) for upgrading textbook English into calm, natural native phrasing (`B2 → C1 → C2`) with **Natural vs. Flat Textbook** comparisons, local **US & UK neural audio**, automatic **5-level Leitner SRS**, optional Polish (`PL`) nuance cues, sharded IndexedDB packs (`LexisDB_v1`), and a zero-dependency Python 3.12 data pipeline.

## Highlights

- **8-Unit Progressive Curriculum (`B2–C1 → C1 → C2`, 107 Curated Expressions)**:
  - **Stage 1 (`B2–C1`) — Everyday & Diplomatic Foundations**: *Unit 1: Everyday Softeners & Reactions*, *Unit 2: Diplomatic Modern Workplace*, *Unit 3: Native Syntax & Discourse Pivots*.
  - **Stage 2 (`C1`) — Precision Framing & Current Speech**: *Unit 4: Precision Framing & Perspective*, *Unit 5: Current Spoken & Everyday Slang*.
  - **Stage 3 (`C2`) — Near-Native Mastery**: *Unit 6: C2 Executive Precision & Discourse*, *Unit 7: C2 Casual & Modern Office Idioms*, *Unit 8: Modern IRL Speech & Colloquialisms*.
- **Full-Screen Guided Lessons (`Teach → Active Recall → Contextual Dialogue`)**:
  - Unseen expressions always open with a **New Expression** spotlight card before testing, paired with automatic **5-level spaced repetition** (`12h → 1d → 3d → 7d → 21d`) and mistake re-queuing.
  - **7 Active Recall Modes**:
    1. **Precision Upgrade**: 4-option textbook → native upgrade drills with per-option explanations.
    2. **Context Cloze**: Word-bank tile selection or 1-tap typed input with typo tolerance and hints.
    3. **Sentence Builder**: Chunked native sentence assembly with ghost slots and keyboard shortcuts.
    4. **Match Pairs**: Rapid idiom ↔ meaning matching (configurable `EN + PL`, `EN only`, or `PL only`).
    5. **Audio Recall**: Listen at `1.0×` or `0.75×` slow cadence in US or UK accents before revealing text (Choose or Dictation).
    6. **Real-Life Dialogue Roleplay**: Step into multi-turn workplace and everyday conversations to pick the natural reply.
    7. **Active Sandbox**: Write your own sentence with live target-phrase detection, self-check rubric, and model audio.
- **Natural Voice Studio (`LexisVoice`)**: Instant pre-baked studio **US & UK** neural audio + **2-speaker dialogues** (`data/audio/clips/*.mp3`, cached offline in IndexedDB `audio_cache`), backed by on-device **Kokoro-82M** (86 MB WebGPU/WASM), **Piper VITS**, and ranked system voices with `0.75×` slow articulation.
- **Fluency Playbook & Compact Accordion Library**: Built-in style guides (*Softeners*, *Diplomatic Pushback*, *Clefts & Inversion*, *Spoken Slang*, *US vs. UK Nuance*) and a searchable, chip-filtered Phrasebook.
- **Sharded IndexedDB Storage (`LexisDB_v1`)**: Curated and custom packs (`data/packs/*.json`) are stored separately from your SRS mastery history so updating packs never overwrites progress.

## Running Locally

Serve the repository root with any static HTTP server:

```bash
python3 -m http.server 8080
```

## Verification & Data Pipeline

Run inline JS syntax, inline event-handler safety, JSON/pack/unit schema integrity, and unit test suites:

```bash
python3 .agents/scripts/verify_repo.py --all
```

See [`pipeline/README.md`](pipeline/README.md) for rebuilding `data/manifest.json` (`python3 pipeline/build_packs.py --rebuild-manifest-only`) or ingesting Kaikki.org (Wiktionary) and Tatoeba EN–PL datasets into sharded packs.