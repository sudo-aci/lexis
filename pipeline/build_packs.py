#!/usr/bin/env python3
"""Validate, deduplicate, and shard Lexis phrase datasets into data/packs/*.json + data/manifest.json.

Examples:
  # Shard a large JSONL file into 250-item category packs and update data/manifest.json:
  python3 pipeline/build_packs.py \\
    --input enriched.jsonl \\
    --pack-prefix kaikki-b2c1 \\
    --pack-name "Wiktionary Core (B2–C1)" \\
    --description "High-frequency idioms and phrasal verbs from Wiktionary + Tatoeba." \\
    --source "Wiktionary / Kaikki.org (CC BY-SA)" \\
    --shard-size 250

  # Rebuild data/manifest.json cleanly from all existing files in data/packs/:
  python3 pipeline/build_packs.py --rebuild-manifest-only
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.schema import dedupe_items, normalize_cefr, normalize_item, validate_item


CURATED_UNIT_ORDER: list[str] = [
    "starter-everyday",
    "starter-workplace",
    "starter-syntax",
    "expansion-precision-c1",
    "mastery-current-native-slang",
    "expansion-mastery-c2",
    "mastery-c2-slang-casual",
    "mastery-modern-slang-c2",
]

CURATED_UNIT_SPECS: dict[str, dict[str, Any]] = {
    "starter-everyday": {
        "cefr": "B2-C1",
        "category": "Everyday",
        "name": "Unit 1 · Everyday Softeners & Reactions",
        "description": "High-frequency conversational softeners, natural agreement cues, and low-pressure plans.",
        "styleBrief": "Native speakers rarely state blunt opinions or rigid plans with friends. Phrases like 'for what it's worth' and 'let's play it by ear' keep everyday English warm, low-ego, and collaborative.",
        "cadenceFocus": "Link unstressed function words smoothly ('for what it's worth' -> /fə wɒt ɪts wɜːθ/) and drop pitch gently at the end of softeners.",
        "lessonTitles": [
            "Warm Softeners & Low-Ego Advice",
            "Quick Reactions & Flexible Plans",
            "Graceful Recovery & Everyday Flow",
        ],
        "examples": [
            {
                "phrase": "for what it's worth",
                "upgraded": "For what it's worth, I think you'd thrive in that role.",
                "flat": "Maybe my opinion isn't important, but I think you should take the job.",
            },
            {
                "phrase": "that tracks",
                "upgraded": "Honestly, that tracks—he's always been obsessed with punctual arrivals.",
                "flat": "Yes, that makes complete sense considering what I know about him.",
            },
        ],
    },
    "starter-workplace": {
        "cefr": "B2-C1",
        "category": "Workplace",
        "name": "Unit 2 · Diplomatic Modern Workplace",
        "description": "Crisp Slack, meeting, and alignment phrasing without stiff corporate jargon.",
        "styleBrief": "Modern US/UK product and engineering teams favor collaborative action verbs ('flag early', 'sanity-check', 'push back on', 'loop in') over stiff memo language ('inform you in advance').",
        "cadenceFocus": "Stress the particle in workplace phrasal verbs ('push BACK on', 'loop Sarah IN') while keeping the surrounding clause brisk and conversational.",
        "lessonTitles": [
            "Flagging Risks & Diplomatic Pushback",
            "Alignment, Sanity-Checks & Scope",
            "Async Slack & Smooth Follow-Ups",
        ],
        "examples": [
            {
                "phrase": "to flag [something] early",
                "upgraded": "Just flagging this early—the API integration might slip by a couple of days.",
                "flat": "I want to inform you in advance about a potential deadline delay.",
            },
            {
                "phrase": "let's sanity-check this",
                "upgraded": "Before we send this to the client, let's sanity-check the pricing table.",
                "flat": "Let's review these numbers together to make sure there is no mistake.",
            },
        ],
    },
    "starter-syntax": {
        "cefr": "C1",
        "category": "Syntax",
        "name": "Unit 3 · Native Syntax & Discourse Pivots",
        "description": "Wh-clefts, concessive 'Much as...' openings, and past-continuous diplomatic framing.",
        "styleBrief": "Moving from B2 to C1 isn't just vocabulary—it's information packaging. Wh-clefts ('What struck me most was...') spotlight your key point, while 'I was hoping we could...' softens requests effortlessly.",
        "cadenceFocus": "Pause briefly after a fronted cleft or concessive clause so the main clause lands with calm, deliberate emphasis.",
        "lessonTitles": [
            "Clefts, Concessives & Diplomatic Framing",
        ],
        "examples": [
            {
                "phrase": "What struck me most was...",
                "upgraded": "What struck me most was how calm everyone stayed throughout the migration.",
                "flat": "The thing that impressed me most was how calm the team stayed.",
            },
            {
                "phrase": "Much as I appreciate...",
                "upgraded": "Much as I appreciate the idea, I think starting with a smaller pilot is safer.",
                "flat": "Even though I appreciate your idea, a smaller pilot is safer right now.",
            },
        ],
    },
    "expansion-precision-c1": {
        "cefr": "C1",
        "category": "Mixed",
        "name": "Unit 4 · Precision Framing & Perspective",
        "description": "High-leverage C1 idioms for hedging, weighing trade-offs, and big-picture perspective.",
        "styleBrief": "Fluent C1 speakers signal epistemic confidence—marking rough estimates with 'off the top of my head', skepticism with 'take it with a grain of salt', and perspective with 'in the grand scheme of things'.",
        "cadenceFocus": "Deliver multi-word prepositional chunks ('off the top of my head', 'in the grand scheme of things') as a single rhythmic breath group.",
        "lessonTitles": [
            "Hedging & Healthy Skepticism",
            "Weighing Trade-Offs & Big Picture",
            "Nuanced Pushback & Clarity",
        ],
        "examples": [
            {
                "phrase": "take it with a grain of salt",
                "upgraded": "I'd take those early reviews with a grain of salt—most of them are from day one.",
                "flat": "You shouldn't completely believe those early reviews because they may be exaggerated.",
            },
            {
                "phrase": "off the top of my head",
                "upgraded": "Off the top of my head, I think the last train is around 6:15.",
                "flat": "Without checking my notes first, I think the last train leaves at 6:15.",
            },
        ],
    },
    "mastery-current-native-slang": {
        "cefr": "C1",
        "category": "Everyday",
        "name": "Unit 5 · Current Spoken & Everyday Slang",
        "description": "Mainstream casual expressions native speakers use daily in group chats, coffee runs, and hangouts.",
        "styleBrief": "Casual spoken English relies on quick, understated social signals ('my bad', 'no worries', 'the vibe was off', 'bail last minute'). Use these in chats, coffee breaks, and relaxed team banter—not formal legal docs.",
        "cadenceFocus": "Keep vowels relaxed and conversational; casual idioms sound unnatural if over-enunciated word by word.",
        "lessonTitles": [
            "Quick Apologies, Vibes & Plans",
            "Everyday Reactions & Group Chats",
            "Casual Storytelling & Social Nuance",
        ],
        "examples": [
            {
                "phrase": "my bad",
                "upgraded": "Oh, my bad—I sent you the wrong link. Here's the actual one.",
                "flat": "I apologize, sending the wrong link was entirely my mistake.",
            },
            {
                "phrase": "to bail (on someone)",
                "upgraded": "I hate to bail on you last minute, but I'm coming down with something.",
                "flat": "I hate canceling our plans at the last minute, but I feel sick.",
            },
        ],
    },
    "expansion-mastery-c2": {
        "cefr": "C2",
        "category": "Mixed",
        "name": "Unit 6 · C2 Executive Precision & Discourse",
        "description": "Near-native C2 idioms, decisive framing, and effortless rhetorical control.",
        "styleBrief": "At C2, idioms compress complex judgments into three or four crisp words: 'a moot point' closes an obsolete debate, 'for all intents and purposes' separates practical reality from paperwork, and 'take it in stride' signals poise.",
        "cadenceFocus": "Contrast crisp consonant emphasis on decisive idioms ('NOT by a LONG shot', 'a MOOT point') with calm, measured pacing.",
        "lessonTitles": [
            "Decisive Judgments & Practical Reality",
            "Executive Framing & Subtle Contrast",
            "Poise, Nuance & C2 Idiomatic Control",
        ],
        "examples": [
            {
                "phrase": "a moot point",
                "upgraded": "Whether we take the highway or the coastal road is a moot point now—the ferry's sold out.",
                "flat": "Debating which route to take doesn't matter anymore because the ferry is full.",
            },
            {
                "phrase": "for all intents and purposes",
                "upgraded": "The contract isn't notarized until Monday, but for all intents and purposes, the studio is ours.",
                "flat": "Even though it isn't official on paper yet, in practice the studio is already ours.",
            },
        ],
    },
    "mastery-c2-slang-casual": {
        "cefr": "C2",
        "category": "Mixed",
        "name": "Unit 7 · C2 Casual & Modern Office Idioms",
        "description": "Effortless C2 casual speech and sharp modern office expressions without textbook stiffness.",
        "styleBrief": "Modern C2 fluency means reading social context ('read the room'), qualifying feelings lightly ('low-key relieved'), and spotlighting underrated ideas ('don't sleep on...') with natural comedic and conversational timing.",
        "cadenceFocus": "Use slight pitch lift on 'low-key' and crisp imperative rhythm on 'read the room' and 'don't sleep on...'.",
        "lessonTitles": [
            "Subtle Reactions & Social Radar",
            "Modern Office Wit & Pushback",
            "Effortless Colloquial Flow",
        ],
        "examples": [
            {
                "phrase": "low-key",
                "upgraded": "I'm low-key relieved they pushed the review to Monday—my Friday was already packed.",
                "flat": "I am quietly a bit relieved that they postponed the review until Monday.",
            },
            {
                "phrase": "read the room",
                "upgraded": "He started pitching his side hustle right after the layoff news—seriously, read the room.",
                "flat": "He failed to notice the tense mood of the group and spoke at the wrong moment.",
            },
        ],
    },
    "mastery-modern-slang-c2": {
        "cefr": "C2",
        "category": "Everyday",
        "name": "Unit 8 · Modern IRL Speech & Colloquialisms",
        "description": "Current podcast, text, and IRL colloquialisms ('locked in', 'cooked', 'mid', 'rent-free').",
        "styleBrief": "Recognizing—and selectively using—current spoken colloquialisms keeps podcasts, stand-up, social threads, and younger native banter 100% transparent without ever feeling lost.",
        "cadenceFocus": "Punchy two-syllable stress ('LOCKED IN', 'RENT-FREE') and dry deadpan delivery on understatement words like 'mid' and 'cooked'.",
        "lessonTitles": [
            "Focus, Stakes & Honest Ratings",
            "Vivid Reactions & Podcast Speech",
            "Modern Banter & Cultural Fluency",
        ],
        "examples": [
            {
                "phrase": "locked in",
                "upgraded": "Phone's on Do Not Disturb, noise-canceling on—I'm fully locked in until five.",
                "flat": "I am completely focused with zero distractions until five o'clock.",
            },
            {
                "phrase": "living rent-free in my head",
                "upgraded": "That one awkward joke I told in 2022 still lives rent-free in my head.",
                "flat": "I still cannot stop thinking about that awkward comment from years ago.",
            },
        ],
    },
}


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "pack"


def load_records(paths: list[Path]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in paths:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as f:
            if path.name.endswith(".jsonl") or path.name.endswith(".jsonl.gz"):
                for line in f:
                    line = line.strip()
                    if line:
                        records.append(json.loads(line))
            else:
                parsed = json.loads(f.read())
                if isinstance(parsed, list):
                    records.extend(parsed)
                elif isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
                    records.extend(parsed["items"])
                else:
                    raise ValueError(f"Unsupported JSON structure in {path}")
    return records


def write_pack_file(
    packs_dir: Path,
    *,
    pack_id: str,
    name: str,
    description: str,
    category: str,
    cefr: str,
    version: str,
    source: str,
    items: list[dict[str, Any]],
) -> Path:
    packs_dir.mkdir(parents=True, exist_ok=True)
    stamped_items = [{**item, "packId": pack_id} for item in items]
    payload = {
        "schemaVersion": 1,
        "pack": {
            "id": pack_id,
            "name": name,
            "description": description,
            "category": category,
            "cefr": cefr,
            "version": version,
            "source": source,
        },
        "items": stamped_items,
    }
    out_path = packs_dir / f"{pack_id}.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def _build_unit_entry(
    pack_id: str,
    unit_number: int,
    pack_entry: dict[str, Any],
    items: list[dict[str, Any]],
    old_units_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    if pack_id in CURATED_UNIT_SPECS:
        spec = CURATED_UNIT_SPECS[pack_id]
        return {
            "id": pack_id,
            "unitNumber": unit_number,
            "cefr": spec["cefr"],
            "category": spec["category"],
            "name": spec["name"],
            "description": spec["description"],
            "styleBrief": spec["styleBrief"],
            "cadenceFocus": spec["cadenceFocus"],
            "lessonTitles": list(spec["lessonTitles"]),
            "examples": [dict(ex) for ex in spec["examples"]],
        }

    if pack_id in old_units_by_id:
        preserved = dict(old_units_by_id[pack_id])
        preserved["unitNumber"] = unit_number
        return preserved

    sample_examples = [
        {
            "phrase": str(it.get("phrase") or ""),
            "upgraded": str(it.get("upgraded") or it.get("phrase") or ""),
            "flat": str(it.get("flat") or ""),
        }
        for it in items[:2]
        if it.get("upgraded") or it.get("phrase")
    ] or [{"phrase": pack_entry["name"], "upgraded": pack_entry["name"], "flat": pack_entry["description"]}]

    clean_name = re.sub(r"^Unit\s+\d+\s*·\s*", "", str(pack_entry["name"])).strip()
    return {
        "id": pack_id,
        "unitNumber": unit_number,
        "cefr": normalize_cefr(pack_entry.get("cefr"), default="B2-C1"),
        "category": str(pack_entry.get("category") or "Mixed"),
        "name": f"Unit {unit_number} · {clean_name}",
        "description": str(pack_entry.get("description") or f"Curated {pack_entry.get('cefr', 'B2-C1')} expressions."),
        "styleBrief": str(
            pack_entry.get("description")
            or "Focus on natural register, collocations, and upgrading flat textbook sentences."
        ),
        "cadenceFocus": "Compare US and UK playback at 1.0x and 0.75x slow pace to internalize natural stress and linking.",
        "examples": sample_examples,
    }


def rebuild_manifest(
    packs_dir: Path,
    manifest_path: Path,
    *,
    default_pack_ids: set[str] | None = None,
    web_prefix: str = "data/packs",
) -> dict[str, Any]:
    """Scan all *.json packs in packs_dir and write a fresh data/manifest.json preserving default flags and units."""
    existing_defaults: set[str] = set(CURATED_UNIT_SPECS.keys())
    existing_order: list[str] = list(CURATED_UNIT_ORDER)
    old_units_by_id: dict[str, dict[str, Any]] = {}
    if manifest_path.exists():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            for u in old.get("units") or []:
                if isinstance(u, dict) and u.get("id"):
                    old_units_by_id[str(u["id"])] = u
            for p in old.get("packs") or []:
                pid = p.get("id")
                if pid:
                    if pid not in existing_order:
                        existing_order.append(pid)
                    if p.get("default"):
                        existing_defaults.add(pid)
        except json.JSONDecodeError:
            pass

    if default_pack_ids is not None:
        existing_defaults.update(default_pack_ids)

    pack_entries: dict[str, dict[str, Any]] = {}
    pack_items_map: dict[str, list[dict[str, Any]]] = {}
    for pfile in sorted(packs_dir.glob("*.json")):
        raw = pfile.read_bytes()
        doc = json.loads(raw.decode("utf-8"))
        meta = doc.get("pack") or {}
        items = doc.get("items") or []
        pack_id = str(meta.get("id") or pfile.stem)
        is_default = pack_id in existing_defaults or pack_id.startswith(("starter-", "mastery-"))
        pack_items_map[pack_id] = items
        pack_entries[pack_id] = {
            "id": pack_id,
            "name": str(meta.get("name") or pack_id),
            "description": str(meta.get("description") or ""),
            "category": str(meta.get("category") or "Mixed"),
            "cefr": str(meta.get("cefr") or "B2-C1"),
            "version": str(meta.get("version") or "1.0.0"),
            "source": str(meta.get("source") or "Lexis"),
            "file": f"{web_prefix.rstrip('/')}/{pfile.name}",
            "itemCount": len(items),
            "sizeBytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()[:16],
            "default": is_default,
        }

    # Order progressive curated curriculum units first (B2-C1 -> C1 -> C2), then any additional packs
    ordered_ids: list[str] = []
    for pid in existing_order:
        if pid in pack_entries and pid not in ordered_ids:
            ordered_ids.append(pid)
    for pid in sorted(pack_entries.keys()):
        if pid not in ordered_ids:
            ordered_ids.append(pid)

    ordered_units: list[dict[str, Any]] = []
    ordered_packs: list[dict[str, Any]] = []
    for idx, pid in enumerate(ordered_ids, start=1):
        p_entry = dict(pack_entries[pid])
        p_entry["unitNumber"] = idx
        ordered_packs.append(p_entry)
        ordered_units.append(
            _build_unit_entry(pid, idx, p_entry, pack_items_map.get(pid, []), old_units_by_id)
        )

    manifest = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "totalItems": sum(p["itemCount"] for p in ordered_packs),
        "units": ordered_units,
        "packs": ordered_packs,
    }

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def build_sharded_packs(
    input_paths: list[Path],
    packs_dir: Path,
    manifest_path: Path,
    *,
    pack_prefix: str,
    pack_name: str,
    description: str = "",
    cefr: str = "B2-C1",
    version: str = "1.0.0",
    source: str = "Lexis Pipeline",
    group_by: str = "category",
    shard_size: int = 250,
    is_default: bool = False,
    strict: bool = True,
) -> dict[str, Any]:
    raw_records = load_records(input_paths)
    normalized: list[dict[str, Any]] = []
    validation_errors: list[tuple[str, list[str]]] = []

    for rec in raw_records:
        item = normalize_item(rec, id_prefix=slugify(pack_prefix)[:6] or "lex")
        if not item:
            continue
        errs = validate_item(item)
        if errs:
            validation_errors.append((item.get("phrase", "<unknown>"), errs))
            if strict:
                continue
        normalized.append(item)

    deduped = dedupe_items(normalized)

    buckets: dict[str, list[dict[str, Any]]] = {}
    if group_by == "category":
        for item in deduped:
            buckets.setdefault(item["category"], []).append(item)
    else:
        buckets["Mixed"] = deduped

    written_files: list[Path] = []
    created_ids: list[str] = []

    for cat, items in sorted(buckets.items()):
        if not items:
            continue
        cat_slug = slugify(cat)
        total_shards = (len(items) + shard_size - 1) // shard_size
        for shard_idx in range(total_shards):
            chunk = items[shard_idx * shard_size : (shard_idx + 1) * shard_size]
            suffix = f"-{shard_idx + 1:02d}" if total_shards > 1 else ""
            if group_by == "category":
                pack_id = f"{slugify(pack_prefix)}-{cat_slug}{suffix}"
                shard_label = f" (Part {shard_idx + 1}/{total_shards})" if total_shards > 1 else ""
                full_name = f"{pack_name} · {cat}{shard_label}"
            else:
                pack_id = f"{slugify(pack_prefix)}{suffix}"
                shard_label = f" (Part {shard_idx + 1}/{total_shards})" if total_shards > 1 else ""
                full_name = f"{pack_name}{shard_label}"

            out = write_pack_file(
                packs_dir,
                pack_id=pack_id,
                name=full_name,
                description=description or f"{len(chunk)} {cat.lower()} expressions built by the Lexis pipeline.",
                category=cat,
                cefr=cefr,
                version=version,
                source=source,
                items=chunk,
            )
            written_files.append(out)
            created_ids.append(pack_id)

    manifest = rebuild_manifest(
        packs_dir,
        manifest_path,
        default_pack_ids=set(created_ids) if is_default else None,
    )
    return {
        "input_records": len(raw_records),
        "valid_unique_items": len(deduped),
        "validation_errors": len(validation_errors),
        "packs_written": [str(p) for p in written_files],
        "manifest_total_items": manifest["totalItems"],
        "manifest_pack_count": len(manifest["packs"]),
    }


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate, shard, and register Lexis JSON phrase packs.")
    parser.add_argument("--input", "-i", type=Path, action="append", default=[], help="Input .json, .jsonl, or .jsonl.gz file (repeatable).")
    parser.add_argument("--packs-dir", type=Path, default=Path("data/packs"), help="Directory for sharded pack JSON files.")
    parser.add_argument("--manifest", type=Path, default=Path("data/manifest.json"), help="Path to manifest.json.")
    parser.add_argument("--pack-prefix", default="custom", help="ID prefix for generated packs (e.g. kaikki-c1).")
    parser.add_argument("--pack-name", default="Custom Pack", help="Display title prefix for generated packs.")
    parser.add_argument("--description", default="", help="Pack description shown in the UI.")
    parser.add_argument("--cefr", default="B2-C1", help="CEFR label shown in the Pack Manager.")
    parser.add_argument("--version", default="1.0.0", help="Pack semantic version.")
    parser.add_argument("--source", default="Lexis Pipeline", help="Source attribution string.")
    parser.add_argument("--group-by", choices=["category", "single"], default="category", help="Group into category packs or one combined pack.")
    parser.add_argument("--shard-size", type=int, default=250, help="Maximum items per sharded JSON pack file (default: 250).")
    parser.add_argument("--default", action="store_true", dest="is_default", help="Mark generated packs as auto-installed defaults.")
    parser.add_argument("--rebuild-manifest-only", action="store_true", help="Only regenerate data/manifest.json from existing packs.")
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    if args.rebuild_manifest_only:
        manifest = rebuild_manifest(args.packs_dir, args.manifest)
        print(f"Rebuilt {args.manifest}: {len(manifest['packs'])} packs, {manifest['totalItems']} total phrases.")
        return 0

    if not args.input:
        print("Error: provide at least one --input file (or --rebuild-manifest-only).", file=sys.stderr)
        return 2

    result = build_sharded_packs(
        args.input,
        args.packs_dir,
        args.manifest,
        pack_prefix=args.pack_prefix,
        pack_name=args.pack_name,
        description=args.description,
        cefr=args.cefr,
        version=args.version,
        source=args.source,
        group_by=args.group_by,
        shard_size=args.shard_size,
        is_default=args.is_default,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
