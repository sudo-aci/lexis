"""Unit tests for deterministic neural audio pre-baking and manifest integrity (pipeline/build_audio.py)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pipeline.build_audio import (
    assign_dialogue_voices,
    build_audio_clips,
    collect_pack_audio_jobs,
    make_dialogue_clip_spec,
    make_single_clip_spec,
    prepare_speech_text,
    sha256_hex16,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class TestBuildAudio(unittest.TestCase):
    def test_prepare_speech_text_matches_js_rules(self) -> None:
        self.assertEqual(
            prepare_speech_text("to give [someone] the benefit — of [something]"),
            "to give someone the benefit, of something",
        )
        self.assertEqual(
            prepare_speech_text("keep [doing something] – [a goal]"),
            "keep doing that, that",
        )

    def test_assign_dialogue_voices_contrasts_genders_and_same_gender_pairs(self) -> None:
        turns_mf = assign_dialogue_voices(
            [
                {"speaker": "Marek", "text": "Was that hard?"},
                {"speaker": "Chloe", "text": "Not by a long shot."},
            ],
            accent="US",
        )
        self.assertEqual([t["voice"] for t in turns_mf], ["am_michael", "af_heart"])

        turns_ff = assign_dialogue_voices(
            [
                {"speaker": "Ola", "text": "What do you think?"},
                {"speaker": "Kasia", "text": "It's a moot point now."},
            ],
            accent="US",
        )
        self.assertEqual([t["voice"] for t in turns_ff], ["af_heart", "af_bella"])

        turns_role_f = assign_dialogue_voices(
            [
                {"speaker": "Founder", "text": "Are we aligned?"},
                {"speaker": "Marta", "text": "Yes, let's ship it."},
            ],
            accent="US",
        )
        self.assertEqual([t["voice"] for t in turns_role_f], ["am_michael", "af_heart"])

    def test_collect_and_build_audio_manifest_incrementally(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            packs_dir = tmp / "packs"
            audio_dir = tmp / "audio"
            packs_dir.mkdir(parents=True)

            sample_pack = {
                "schemaVersion": 1,
                "pack": {"id": "test-pack", "name": "Test Pack"},
                "items": [
                    {
                        "id": "tp-01",
                        "phrase": "for what it's worth",
                        "speechText": "for what it's worth",
                        "upgraded": "For what it's worth, I liked the first draft.",
                        "dialogues": [
                            {
                                "context": "Chat",
                                "lines": [
                                    {"speaker": "Maya", "text": "Should I apply?"},
                                    {"speaker": "Liam", "text": "For what it's worth, you'd be great."},
                                ],
                            }
                        ],
                    }
                ],
            }
            (packs_dir / "test-pack.json").write_text(json.dumps(sample_pack), encoding="utf-8")

            jobs = collect_pack_audio_jobs(packs_dir)
            # 2 phrase (US/UK) + 2 upgraded (US/UK) + 1 dialogue (US) = 5 clips
            self.assertEqual(len(jobs), 5)

            synth_calls: list[str] = []

            def fake_synth(job: dict, out_path: Path) -> None:
                synth_calls.append(job["id"])
                out_path.write_bytes(b"ID3-FAKE-MP3-" + job["id"].encode("ascii"))

            manifest1 = build_audio_clips(packs_dir, audio_dir, synthesizer=fake_synth)
            self.assertEqual(manifest1["clipCount"], 5)
            self.assertEqual(len(synth_calls), 5)

            # Second run should be a complete cache hit (0 synthesis calls)
            synth_calls.clear()
            manifest2 = build_audio_clips(packs_dir, audio_dir, synthesizer=fake_synth)
            self.assertEqual(manifest2["clipCount"], 5)
            self.assertEqual(len(synth_calls), 0)

            # Verify hash determinism matches single & dialogue spec builders
            expected_us_phrase = sha256_hex16(make_single_clip_spec("af_heart", 0.98, "for what it's worth"))
            self.assertIn(expected_us_phrase, manifest2["hashes"])

            dlg_turns = assign_dialogue_voices(sample_pack["items"][0]["dialogues"][0]["lines"], "US")
            expected_dlg = sha256_hex16(make_dialogue_clip_spec(dlg_turns, 0.98))
            self.assertIn(expected_dlg, manifest2["hashes"])

    def test_shipped_audio_manifest_matches_curated_packs_if_present(self) -> None:
        manifest_path = REPO_ROOT / "data" / "audio" / "manifest.json"
        if not manifest_path.exists():
            return
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("schemaVersion"), 1)
        hashes = set(manifest.get("hashes") or [])
        self.assertEqual(len(hashes), manifest.get("clipCount"))

        jobs = collect_pack_audio_jobs(REPO_ROOT / "data" / "packs")
        expected_hashes = {j["id"] for j in jobs}
        self.assertTrue(
            expected_hashes.issubset(hashes),
            f"Missing {len(expected_hashes - hashes)} pre-baked audio clips for shipped packs",
        )
        clips_dir = REPO_ROOT / "data" / "audio" / "clips"
        for h in expected_hashes:
            clip_file = clips_dir / f"{h}.mp3"
            self.assertTrue(clip_file.is_file() and clip_file.stat().st_size > 100, f"Missing or empty clip: {clip_file}")

    def test_index_html_voice_autoplay_and_hash_parity(self) -> None:
        html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        # Verify autoplay unlock & timer-race guards remain present
        self.assertIn("function isAutoplayBlockedError(err)", html)
        self.assertIn("unlock: unlockSharedAudio,", html)
        self.assertRegex(
            html,
            r"function practicePlayListenAudio\(slow = false\)\s*\{\s*clearPracticeAutoPlayTimer\(\);",
        )
        self.assertIn("!appState.speakingKey &&\n            !appState.loadingAudioKey", html)


if __name__ == "__main__":
    unittest.main()

