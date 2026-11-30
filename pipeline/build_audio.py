#!/usr/bin/env python3
"""Pre-bake deterministic neural audio clips (data/audio/) and manifest for Lexis packs.

Generates compact 24 kHz mono MP3 clips for every curated pack item:
  - Phrase (US: af_heart, UK: bf_emma)
  - Upgraded "Natural Native" sentence (US: af_heart, UK: bf_emma)
  - In-Context Dialogues (US: gender-aware two-speaker voices stitched with natural pause)

Clip filenames are content-addressed (`data/audio/clips/<sha256_16>.mp3`) using the exact
same normalization and SHA-256 prefix computed by `LexisVoice` in `index.html`, making
rebuilds incremental and deduplicated across packs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

DEFAULT_BASE_SPEED = 0.98
DEFAULT_US_VOICE = "af_heart"
DEFAULT_UK_VOICE = "bf_emma"

DIALOGUE_VOICE_POOLS = {
    "US": {
        "primaryF": "af_heart",
        "secondaryF": "af_bella",
        "primaryM": "am_michael",
        "secondaryM": "am_puck",
    },
    "UK": {
        "primaryF": "bf_emma",
        "secondaryF": "bf_isabella",
        "primaryM": "bm_george",
        "secondaryM": "bm_fable",
    },
}

FEMALE_NAMES = {
    "anna", "chloe", "claire", "clara", "elena", "ella", "emma", "ewa",
    "gosia", "grace", "hannah", "isabella", "jenny", "julia", "kasia", "kira",
    "kristin", "laura", "maja", "marta", "maya", "mia", "mina", "nadia",
    "nicole", "nina", "nora", "ola", "priya", "rachel", "sara", "sarah",
    "sophie", "tessa", "zoe", "zosia",
}

MALE_NAMES = {
    "alan", "alex", "bartek", "ben", "chris", "dan", "dave", "devon",
    "george", "ian", "jake", "joe", "kamil", "kuba", "leo", "liam",
    "luke", "marek", "max", "michael", "noah", "omar", "owen", "piotr",
    "rob", "ryan", "sam", "tom", "tomasz", "tomek", "victor",
}


def prepare_speech_text(raw_text: Any) -> str:
    """Normalize display text into spoken text (must match JS `prepareSpeechText` exactly)."""
    s = str(raw_text or "")
    s = re.sub(r"\[someone\]", "someone", s, flags=re.IGNORECASE)
    s = re.sub(r"\[doing something\]", "doing that", s, flags=re.IGNORECASE)
    s = re.sub(r"\[something\]", "something", s, flags=re.IGNORECASE)
    s = re.sub(r"\[[^\]]+\]", "that", s)
    s = re.sub(r"\s*[—–]\s*", ", ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def infer_speaker_gender(speaker: Any) -> str:
    raw = str(speaker or "").strip()
    if not raw:
        return "U"
    tokens = re.split(r"[^A-Za-ząćęłńóśźżĄĆĘŁŃÓŚŹŻ]+", raw)
    first = (tokens[0] if tokens else "").lower()
    if first in FEMALE_NAMES:
        return "F"
    if first in MALE_NAMES:
        return "M"
    return "U"


def assign_dialogue_voices(lines: list[dict[str, Any]], accent: str = "US") -> list[dict[str, str]]:
    """Assign distinct, gender-appropriate Kokoro voices per speaker turn (matches JS)."""
    pool = DIALOGUE_VOICE_POOLS["UK" if accent == "UK" else "US"]
    prepared: list[tuple[str, str, str]] = []
    for entry in lines or []:
        if not isinstance(entry, dict):
            continue
        clean = prepare_speech_text(entry.get("text", ""))
        if not clean:
            continue
        speaker = str(entry.get("speaker") or "Speaker").strip()
        prepared.append((speaker, infer_speaker_gender(speaker), clean))

    speaker_map: dict[str, str] = {}
    turns: list[dict[str, str]] = []
    prev_voice: str | None = None

    for idx, (speaker, gender, clean_text) in enumerate(prepared):
        speaker_key = speaker.lower()
        if speaker_key in speaker_map and speaker_key != "speaker":
            voice = speaker_map[speaker_key]
        else:
            if gender == "F":
                voice = pool["secondaryF"] if prev_voice == pool["primaryF"] else pool["primaryF"]
            elif gender == "M":
                voice = pool["secondaryM"] if prev_voice == pool["primaryM"] else pool["primaryM"]
            else:
                if prev_voice in (pool["primaryF"], pool["secondaryF"]):
                    voice = pool["primaryM"]
                elif prev_voice in (pool["primaryM"], pool["secondaryM"]):
                    voice = pool["primaryF"]
                else:
                    next_gender = prepared[idx + 1][1] if idx + 1 < len(prepared) else "U"
                    voice = pool["primaryM"] if next_gender == "F" else pool["primaryF"]
            if speaker_key != "speaker":
                speaker_map[speaker_key] = voice

        turns.append({"speaker": speaker, "voice": voice, "text": clean_text})
        prev_voice = voice

    return turns


def make_single_clip_spec(voice_id: str, speed: float, clean_text: str) -> str:
    return f"v1|{voice_id}|{speed:.2f}|{clean_text}"


def make_dialogue_clip_spec(turns: list[dict[str, str]], speed: float) -> str:
    joined = "||".join(f"{t['voice']}:{t['text']}" for t in turns)
    return f"v1|dlg|{speed:.2f}|{joined}"


def sha256_hex16(spec: str) -> str:
    return hashlib.sha256(spec.encode("utf-8")).hexdigest()[:16]


def collect_pack_audio_jobs(
    packs_dir: Path,
    *,
    speed: float = DEFAULT_BASE_SPEED,
    us_voice: str = DEFAULT_US_VOICE,
    uk_voice: str = DEFAULT_UK_VOICE,
) -> list[dict[str, Any]]:
    """Collect deduplicated synthesis jobs across all data/packs/*.json files."""
    jobs_by_hash: dict[str, dict[str, Any]] = {}

    def register_single(clean_text: str, voice_id: str, item_id: str, kind: str) -> None:
        if not clean_text:
            return
        spec = make_single_clip_spec(voice_id, speed, clean_text)
        clip_id = sha256_hex16(spec)
        if clip_id not in jobs_by_hash:
            jobs_by_hash[clip_id] = {
                "id": clip_id,
                "mode": "single",
                "spec": spec,
                "speed": round(speed, 2),
                "voice": voice_id,
                "text": clean_text,
                "refs": [f"{item_id}:{kind}"],
            }
        else:
            jobs_by_hash[clip_id]["refs"].append(f"{item_id}:{kind}")

    def register_dialogue(lines: list[dict[str, Any]], accent: str, item_id: str, dlg_idx: int) -> None:
        turns = assign_dialogue_voices(lines, accent=accent)
        if not turns:
            return
        if len(turns) == 1:
            voice_id = uk_voice if accent == "UK" else us_voice
            register_single(turns[0]["text"], voice_id, item_id, f"dlg-{dlg_idx}-{accent}")
            return
        spec = make_dialogue_clip_spec(turns, speed)
        clip_id = sha256_hex16(spec)
        if clip_id not in jobs_by_hash:
            jobs_by_hash[clip_id] = {
                "id": clip_id,
                "mode": "dialogue",
                "spec": spec,
                "speed": round(speed, 2),
                "turns": turns,
                "refs": [f"{item_id}:dlg-{dlg_idx}-{accent}"],
            }
        else:
            jobs_by_hash[clip_id]["refs"].append(f"{item_id}:dlg-{dlg_idx}-{accent}")

    for pfile in sorted(packs_dir.glob("*.json")):
        doc = json.loads(pfile.read_text(encoding="utf-8"))
        for item in doc.get("items") or []:
            item_id = str(item.get("id") or "")
            phrase_clean = prepare_speech_text(item.get("speechText") or item.get("phrase") or "")
            upgraded_clean = prepare_speech_text(item.get("upgraded") or "")

            register_single(phrase_clean, us_voice, item_id, "phrase-US")
            register_single(phrase_clean, uk_voice, item_id, "phrase-UK")
            register_single(upgraded_clean, us_voice, item_id, "upgraded-US")
            register_single(upgraded_clean, uk_voice, item_id, "upgraded-UK")

            for d_idx, dlg in enumerate(item.get("dialogues") or []):
                if isinstance(dlg, dict) and isinstance(dlg.get("lines"), list):
                    register_dialogue(dlg["lines"], "US", item_id, d_idx)

    return [jobs_by_hash[k] for k in sorted(jobs_by_hash.keys())]


def write_audio_manifest(
    audio_dir: Path,
    jobs: list[dict[str, Any]],
    *,
    speed: float = DEFAULT_BASE_SPEED,
    us_voice: str = DEFAULT_US_VOICE,
    uk_voice: str = DEFAULT_UK_VOICE,
) -> dict[str, Any]:
    """Write data/audio/manifest.json summarizing all available pre-baked MP3 clips."""
    clips_dir = audio_dir / "clips"
    present_hashes: list[str] = []
    total_bytes = 0

    for job in jobs:
        mp3_path = clips_dir / f"{job['id']}.mp3"
        if mp3_path.is_file() and mp3_path.stat().st_size > 0:
            present_hashes.append(job["id"])
            total_bytes += mp3_path.stat().st_size

    manifest = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "engine": "kokoro-82m",
        "format": "mp3",
        "sampleRate": 24000,
        "defaultVoices": {"US": us_voice, "UK": uk_voice},
        "baseSpeed": round(speed, 2),
        "clipCount": len(present_hashes),
        "totalBytes": total_bytes,
        "hashes": present_hashes,
    }
    audio_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = audio_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


NODE_KOKORO_SYNTH_SCRIPT = r"""
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';

const [jobsPath, clipsDir, kokoroModulePath, workerIdxStr, workerTotalStr] = process.argv.slice(2);
const workerIdx = Number(workerIdxStr || 0);
const workerTotal = Number(workerTotalStr || 1);

const { KokoroTTS } = await import(kokoroModulePath);
const allJobs = JSON.parse(fs.readFileSync(jobsPath, 'utf8'));
const myJobs = allJobs.filter((_, idx) => idx % workerTotal === workerIdx);

if (myJobs.length === 0) {
  process.exit(0);
}

const tts = await KokoroTTS.from_pretrained('onnx-community/Kokoro-82M-v1.0-ONNX', {
  dtype: process.env.KOKORO_BUILD_DTYPE || 'fp32',
  device: 'cpu',
});

function encodeWavBuffer(samples, sampleRate = 24000) {
  const numSamples = samples.length;
  const buf = Buffer.alloc(44 + numSamples * 2);
  buf.write('RIFF', 0);
  buf.writeUInt32LE(36 + numSamples * 2, 4);
  buf.write('WAVE', 8);
  buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write('data', 36);
  buf.writeUInt32LE(numSamples * 2, 40);
  let offset = 44;
  for (let i = 0; i < numSamples; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    buf.writeInt16LE(Math.round(s < 0 ? s * 0x8000 : s * 0x7FFF), offset);
    offset += 2;
  }
  return buf;
}

fs.mkdirSync(clipsDir, { recursive: true });
let done = 0;

for (const job of myJobs) {
  const outMp3 = path.join(clipsDir, `${job.id}.mp3`);
  if (fs.existsSync(outMp3) && fs.statSync(outMp3).size > 0) {
    done++;
    continue;
  }

  let sampleRate = 24000;
  let mergedSamples;

  if (job.mode === 'single') {
    const res = await tts.generate(job.text, { voice: job.voice, speed: job.speed });
    sampleRate = res.sampling_rate || 24000;
    mergedSamples = res.audio;
  } else {
    const chunks = [];
    let totalLen = 0;
    for (let i = 0; i < job.turns.length; i++) {
      const turn = job.turns[i];
      const res = await tts.generate(turn.text, { voice: turn.voice, speed: job.speed });
      sampleRate = res.sampling_rate || 24000;
      chunks.push(res.audio);
      totalLen += res.audio.length;
      if (i + 1 < job.turns.length) {
        const pauseSamples = new Float32Array(Math.round(sampleRate * 0.24));
        chunks.push(pauseSamples);
        totalLen += pauseSamples.length;
      }
    }
    mergedSamples = new Float32Array(totalLen);
    let cursor = 0;
    for (const c of chunks) {
      mergedSamples.set(c, cursor);
      cursor += c.length;
    }
  }

  const tmpWav = path.join(clipsDir, `.tmp-${process.pid}-${job.id}.wav`);
  const tmpMp3 = path.join(clipsDir, `.tmp-${process.pid}-${job.id}.mp3`);
  fs.writeFileSync(tmpWav, encodeWavBuffer(mergedSamples, sampleRate));
  try {
    execFileSync('ffmpeg', [
      '-y', '-loglevel', 'error',
      '-i', tmpWav,
      '-ac', '1',
      '-ar', '24000',
      '-codec:a', 'libmp3lame',
      '-b:a', '40k',
      tmpMp3
    ]);
    fs.renameSync(tmpMp3, outMp3);
  } finally {
    if (fs.existsSync(tmpWav)) fs.unlinkSync(tmpWav);
    if (fs.existsSync(tmpMp3)) fs.unlinkSync(tmpMp3);
  }

  done++;
  if (done % 10 === 0 || done === myJobs.length) {
    console.log(`[worker ${workerIdx + 1}/${workerTotal}] ${done}/${myJobs.length} clips ready`);
  }
}
"""


def build_audio_clips(
    packs_dir: Path,
    audio_dir: Path,
    *,
    kokoro_module: str | None = None,
    workers: int = 2,
    rebuild_manifest_only: bool = False,
    synthesizer: Callable[[dict[str, Any], Path], None] | None = None,
) -> dict[str, Any]:
    """Build missing MP3 clips and write data/audio/manifest.json."""
    jobs = collect_pack_audio_jobs(packs_dir)
    clips_dir = audio_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    missing = [
        j for j in jobs
        if not (clips_dir / f"{j['id']}.mp3").is_file() or (clips_dir / f"{j['id']}.mp3").stat().st_size == 0
    ]

    if not rebuild_manifest_only and missing:
        if synthesizer is not None:
            for job in missing:
                synthesizer(job, clips_dir / f"{job['id']}.mp3")
        else:
            mod_spec = kokoro_module or os.environ.get("KOKORO_JS_MODULE", "kokoro-js")
            worker_count = max(1, min(workers, len(missing)))
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_path = Path(tmpdir)
                jobs_path = tmp_path / "jobs.json"
                script_path = tmp_path / "synth.mjs"
                script_path.write_text(NODE_KOKORO_SYNTH_SCRIPT, encoding="utf-8")

                if worker_count == 1:
                    jobs_path.write_text(json.dumps(missing, ensure_ascii=False), encoding="utf-8")
                    subprocess.run(
                        ["node", str(script_path), str(jobs_path), str(clips_dir), mod_spec, "0", "1"],
                        check=True,
                    )
                else:
                    # Warm model cache in a single process first so parallel workers don't race downloads
                    warm_jobs = tmp_path / "warm.json"
                    warm_jobs.write_text(json.dumps(missing[:1], ensure_ascii=False), encoding="utf-8")
                    subprocess.run(
                        ["node", str(script_path), str(warm_jobs), str(clips_dir), mod_spec, "0", "1"],
                        check=True,
                    )

                    remaining = [
                        j for j in missing
                        if not (clips_dir / f"{j['id']}.mp3").is_file() or (clips_dir / f"{j['id']}.mp3").stat().st_size == 0
                    ]
                    if remaining:
                        jobs_path.write_text(json.dumps(remaining, ensure_ascii=False), encoding="utf-8")
                        eff_workers = max(1, min(worker_count, len(remaining)))
                        procs = [
                            subprocess.Popen(
                                ["node", str(script_path), str(jobs_path), str(clips_dir), mod_spec, str(w), str(eff_workers)]
                            )
                            for w in range(eff_workers)
                        ]
                        exit_codes = [p.wait() for p in procs]
                        if any(code != 0 for code in exit_codes):
                            raise RuntimeError(f"One or more synthesis workers failed: {exit_codes}")

    return write_audio_manifest(audio_dir, jobs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pre-bake neural MP3 clips for Lexis packs.")
    repo_root = Path(__file__).resolve().parents[1]
    parser.add_argument("--packs-dir", type=Path, default=repo_root / "data" / "packs")
    parser.add_argument("--audio-dir", type=Path, default=repo_root / "data" / "audio")
    parser.add_argument("--kokoro-module", type=str, default=None, help="Path or specifier for kokoro-js.")
    parser.add_argument("--workers", type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)))
    parser.add_argument("--rebuild-manifest-only", action="store_true")
    args = parser.parse_args(argv)

    manifest = build_audio_clips(
        args.packs_dir,
        args.audio_dir,
        kokoro_module=args.kokoro_module,
        workers=args.workers,
        rebuild_manifest_only=args.rebuild_manifest_only,
    )
    print(
        f"Audio manifest updated: {manifest['clipCount']} clips "
        f"({manifest['totalBytes'] / (1024 * 1024):.2f} MB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
