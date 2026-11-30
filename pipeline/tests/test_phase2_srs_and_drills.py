"""Unit and integration tests for Phase 2: 6-stage adaptive SRS, production drills, Today bridge, Immersion mode, and v6 backups."""

from __future__ import annotations

import json
import re
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def extract_main_app_script() -> str:
    html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.DOTALL | re.IGNORECASE)
    # Main app script is the large inline script block
    return max(scripts, key=len)


class TestPhase2SrsAndDrills(unittest.TestCase):
    def test_phase2_srs_drills_immersion_bridge_and_backup_in_node_vm(self) -> None:
        main_js = extract_main_app_script()

        harness = r"""
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const repoRoot = process.env.LEXIS_REPO_ROOT;
const appJs = fs.readFileSync(process.env.LEXIS_TMP_JS, 'utf8');

function makeClassList() {
  const set = new Set();
  return {
    add: (...cls) => cls.forEach(c => set.add(c)),
    remove: (...cls) => cls.forEach(c => set.delete(c)),
    toggle: (c, force) => {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains: (c) => set.has(c),
  };
}

const elements = new Map();
function getEl(id) {
  if (!elements.has(id)) {
    elements.set(id, {
      id,
      innerHTML: '',
      textContent: '',
      value: '',
      placeholder: '',
      disabled: false,
      style: {},
      className: '',
      classList: makeClassList(),
      setAttribute() {},
      getAttribute() { return null; },
      appendChild() {},
      removeChild() {},
      click() {},
      focus() {},
      blur() {},
      select() {},
      setSelectionRange() {},
      querySelector() { return null; },
      querySelectorAll() { return []; },
    });
  }
  return elements.get(id);
}

const storageMap = new Map();
const localStorageStub = {
  getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
  setItem: (k, v) => storageMap.set(k, String(v)),
  removeItem: (k) => storageMap.delete(k),
};

const documentStub = {
  documentElement: {
    classList: makeClassList(),
    cloneNode: () => ({
      outerHTML: '<html></html>',
      querySelector: () => ({
        innerHTML: '',
        textContent: '',
        classList: makeClassList(),
        setAttribute() {},
      }),
    }),
  },
  body: {
    appendChild() {},
    removeChild() {},
  },
  getElementById: (id) => getEl(id),
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: () => getEl('created-' + Math.random()),
  addEventListener: () => {},
  execCommand: () => true,
};

const context = {
  console,
  TextEncoder,
  TextDecoder,
  location: { protocol: 'file:' },
  fetch: async () => ({ ok: false, status: 404 }),
  setTimeout: (fn) => 1,
  clearTimeout: () => {},
  requestAnimationFrame: (fn) => fn(),
  localStorage: localStorageStub,
  document: documentStub,
  navigator: { storage: null, mediaDevices: null },
  URL: {
    createObjectURL: () => 'blob:mock-url',
    revokeObjectURL: () => {},
  },
  Blob: class MockBlob {
    constructor(parts, opts) { this.parts = parts; this.type = opts?.type || ''; }
  },
  Audio: class MockAudio {
    play() { return Promise.resolve(); }
    pause() {}
  },
  Image: class MockImage {},
  speechSynthesis: {
    getVoices: () => [{ lang: 'en-US', name: 'Mock US' }],
    speak: () => {},
    cancel: () => {},
    addEventListener: () => {},
  },
  SpeechSynthesisUtterance: class MockUtterance {},
};
context.window = context;
context.globalThis = context;

vm.createContext(context);
vm.runInContext(appJs, context);

// Helper to evaluate expressions inside the VM context (including lexical const/let bindings)
const run = (code) => vm.runInContext(code, context);

(async () => {
  // 1. Load all shipped curated packs into appState
  const packsDir = path.join(repoRoot, 'data', 'packs');
  const packFiles = fs.readdirSync(packsDir).filter(f => f.endsWith('.json')).sort();
  let allItems = [];
  for (const pf of packFiles) {
    const raw = JSON.parse(fs.readFileSync(path.join(packsDir, pf), 'utf8'));
    const packId = raw.pack?.id || pf.replace(/\.json$/, '');
    raw.items.forEach((entry, idx) => {
      const norm = context.normalizePhraseItem(entry, packId, idx);
      assert(norm, `Failed to normalize item in ${pf}`);
      allItems.push(context.applyProgressFieldsToItem(norm, null));
    });
  }
  assert(allItems.length >= 100, `Expected >= 100 curated items, got ${allItems.length}`);

  context.__seedItems = allItems;
  await run(`(async () => {
    await LexisDB.putMany('items', __seedItems);
    await hydrateStateFromDB();
    generateTodayBatch();
  })()`);

  // 2. Test 6-Stage Automatic SRS + Active-Production Mastery Gate
  const t0 = Date.UTC(2026, 10, 30, 12, 0, 0);
  context.__t0 = t0;
  const srsRes = run(`(() => {
    let rec = normalizeProgressRecord({ id: 'ev-01', status: 'new' }, 'ev-01');
    assert_eq = (a, b, msg) => { if (a !== b) throw new Error(msg + ': ' + a + ' !== ' + b); };

    assert_eq(rec.srsStage, 0, 'Initial stage');
    assert_eq(rec.nextReviewAt, null, 'New item has no due timestamp');

    // Stage 0 -> 1 (4h) -> 2 (1d) -> 3 (3d) -> 4 (7d) via recognition drills (isProduction: false)
    const expectedStages = [
      [1, 4 * 3600 * 1000],
      [2, 24 * 3600 * 1000],
      [3, 3 * 24 * 3600 * 1000],
      [4, 7 * 24 * 3600 * 1000],
    ];
    for (const [expStage, expDelta] of expectedStages) {
      const out = computeSrsOutcome(rec, { isCorrect: true, isProduction: false, nowMs: __t0 });
      rec = out.record;
      assert_eq(rec.srsStage, expStage, 'Stage progression');
      assert_eq(rec.status, 'practicing', 'Stages 1..4 remain practicing');
      assert_eq(Date.parse(rec.nextReviewAt) - __t0, expDelta, 'Interval delta for stage ' + expStage);
    }

    // Stage 4 -> 5 BLOCKED when productionHits === 0!
    const gated = computeSrsOutcome(rec, { isCorrect: true, isProduction: false, nowMs: __t0 });
    assert_eq(gated.gatedByProduction, true, 'Stage 4 recognition without production must gate');
    assert_eq(gated.promotedToMastered, false, 'Must not promote without production');
    assert_eq(gated.record.srsStage, 4, 'Remains Stage 4');
    assert_eq(gated.record.status, 'practicing', 'Remains practicing while gated');

    // Passing 1 active-production drill unlocks Stage 5 (21d Mastered)!
    const unlocked = computeSrsOutcome(gated.record, { isCorrect: true, isProduction: true, nowMs: __t0 });
    assert_eq(unlocked.promotedToMastered, true, 'Promoted to Mastered');
    assert_eq(unlocked.record.srsStage, 5, 'Stage 5 Mastered');
    assert_eq(unlocked.record.status, 'mastered', 'Status mastered');
    assert_eq(Date.parse(unlocked.record.nextReviewAt) - __t0, 21 * 24 * 3600 * 1000, '21d initial Mastered interval');

    // Mastered item becomes due after 21d and expands to 60d on clean review
    const itemView = applyProgressFieldsToItem({ id: 'ev-01', phrase: 'test' }, unlocked.record);
    assert_eq(isItemDue(itemView, __t0 + 20 * 24 * 3600 * 1000), false, 'Not due at 20d');
    assert_eq(isItemDue(itemView, __t0 + 21 * 24 * 3600 * 1000), true, 'Due at 21d');

    const expanded = computeSrsOutcome(unlocked.record, { isCorrect: true, isProduction: false, nowMs: __t0 });
    assert_eq(expanded.record.srsStage, 5, 'Stays Stage 5');
    assert_eq(expanded.record.masteryReps, 1, 'masteryReps incremented');
    assert_eq(expanded.intervalLabel, '60d', 'Expands to 60d');
    assert_eq(Date.parse(expanded.record.nextReviewAt) - __t0, 60 * 24 * 3600 * 1000, '60d expanded Mastered interval');

    // Lapse from Stage 5 Mastered drops to Stage 3 (1d) and flags Tricky
    const lapsed = computeSrsOutcome(expanded.record, { isCorrect: false, isProduction: false, nowMs: __t0 });
    assert_eq(lapsed.lapsedFromMastered, true, 'lapsedFromMastered');
    assert_eq(lapsed.record.srsStage, 3, 'Drops to Stage 3');
    assert_eq(lapsed.record.status, 'practicing', 'Status returns to practicing');
    assert_eq(lapsed.intervalLabel, '1d', '1d lapse interval');
    assert_eq(Date.parse(lapsed.record.nextReviewAt) - __t0, 24 * 3600 * 1000, '1d interval ms');
    const trickyView = applyProgressFieldsToItem({ id: 'ev-01', phrase: 'test' }, lapsed.record);
    assert_eq(isItemTricky(trickyView), true, 'Lapsed item is marked tricky');

    // Lower-stage miss drops max(1, stage - 2) with 4h interval
    const dropFrom3 = computeSrsOutcome(lapsed.record, { isCorrect: false, isProduction: false, nowMs: __t0 });
    assert_eq(dropFrom3.record.srsStage, 1, 'Stage 3 miss drops to Stage 1');
    assert_eq(Date.parse(dropFrom3.record.nextReviewAt) - __t0, 4 * 3600 * 1000, '4h recovery interval');
    return true;
  })()`);
  assert.strictEqual(srsRes, true);

  // 3. Test session-level SRS double-advance guard + same-session Stage 4 production unlock
  run(`(() => {
    const item = appState.items[0];
    persistProgressRecordToState({ id: item.id, status: 'new', srsStage: 0 });
    const mockSession = { practicedItemMap: new Map(), srsUpdatedIds: new Set() };

    // First correct hit advances 0 -> 1
    recordPracticedItem(mockSession, item, true, false, false);
    if (appState.progressMap.get(item.id).srsStage !== 1) throw new Error('Expected Stage 1');

    // Second correct recognition hit in SAME session does not double-advance 1 -> 2
    recordPracticedItem(mockSession, item, true, false, false);
    if (appState.progressMap.get(item.id).srsStage !== 1) throw new Error('Should not double-advance in same session');

    // Stage 4 gated item in a session: recognition keeps Stage 4, then production hit unlocks Stage 5!
    persistProgressRecordToState({ id: item.id, status: 'practicing', srsStage: 4, productionHits: 0 });
    const gateSession = { practicedItemMap: new Map(), srsUpdatedIds: new Set() };
    recordPracticedItem(gateSession, item, true, false, false);
    if (appState.progressMap.get(item.id).srsStage !== 4) throw new Error('Expected gated Stage 4');
    recordPracticedItem(gateSession, item, true, true, false);
    if (appState.progressMap.get(item.id).srsStage !== 5) throw new Error('Production hit should unlock Stage 5');
  })()`);

  // 4. Verify all 107 shipped items build valid Recall, Dialogue, Unhinted Builder, and Echo steps
  const drillStats = run(`(() => {
    let inlineRecallCount = 0;
    for (const item of appState.items) {
      // Full-Chunk Recall
      const rStep = buildRecallStep(item);
      if (!rStep.expectedDisplay || rStep.acceptedForms.length === 0) {
        throw new Error('Empty recall forms for ' + item.id);
      }
      if (rStep.hasInlineBlank) inlineRecallCount += 1;
      const exactEval = evaluateRecallAnswer(rStep.expectedDisplay, rStep);
      if (!exactEval.isCorrect || exactEval.hadTypo) {
        throw new Error('Exact recall failed for ' + item.id + ': ' + rStep.expectedDisplay);
      }
      if (rStep.expectedDisplay.length >= 8) {
        const chars = rStep.expectedDisplay.split('');
        const flipIdx = chars.findIndex(ch => /[a-z]/i.test(ch));
        if (flipIdx >= 0) {
          chars[flipIdx] = chars[flipIdx].toLowerCase() === 'x' ? 'z' : 'x';
          const typoEval = evaluateRecallAnswer(chars.join(''), rStep);
          if (!typoEval.isCorrect || !typoEval.hadTypo) {
            throw new Error('1-char typo tolerance failed for ' + item.id);
          }
        }
      }
      if (!isProductionDrillStep(rStep)) throw new Error('Unhinted recall must count as production');
      rStep.showHint = true;
      if (isProductionDrillStep(rStep)) throw new Error('Hinted recall must NOT count as production');
      if (item.id === 'exp-03') {
        const noPunct = evaluateRecallAnswer('its a toss up', rStep);
        const expanded = evaluateRecallAnswer('it is a toss up', rStep);
        if (!noPunct.isCorrect || noPunct.hadTypo || !expanded.isCorrect || expanded.hadTypo) {
          throw new Error('Expected apostrophe/hyphen-free and expanded forms to pass cleanly for exp-03');
        }
      }

      // Dialogue Register & Calque Reply
      const dStep = buildDialogueStep(item, appState.items);
      if (dStep.options.length < 3) throw new Error('Dialogue options < 3 for ' + item.id);
      if (!dStep.options[dStep.correctIdx] || !dStep.options[dStep.correctIdx].isCorrect) {
        throw new Error('Invalid dialogue correctIdx for ' + item.id);
      }
      if (!dStep.setupText || !dStep.contextLabel) {
        throw new Error('Missing dialogue setup for ' + item.id);
      }

      // Sentence Builder unhinted behavior on SRS Stage >= 2
      const stage1Item = { ...item, srsStage: 1 };
      const stage2Item = { ...item, srsStage: 2 };
      const bHinted = buildBuilderStep(stage1Item);
      const bUnhinted = buildBuilderStep(stage2Item);
      if (bHinted.unhinted !== false || isProductionDrillStep(bHinted) !== false) {
        throw new Error('Stage 1 builder should show scaffold');
      }
      if (bUnhinted.unhinted !== true || isProductionDrillStep(bUnhinted) !== true) {
        throw new Error('Stage 2 builder should be unhinted production');
      }
      bUnhinted.revealedIdiomHint = true;
      if (isProductionDrillStep(bUnhinted) !== false) {
        throw new Error('Peeking idiom hint disables production credit');
      }

      // Listen & Echo step + transcript scoring
      const eStep = buildEchoStep(item);
      const perfectEcho = LexisEcho.scoreTranscript(eStep.echoText, eStep.echoText, item);
      if (!perfectEcho.passed || perfectEcho.pct < 95) {
        throw new Error('Echo self-match failed for ' + item.id);
      }
      const wrongEcho = LexisEcho.scoreTranscript('purple giraffe submarine xylophone', eStep.echoText, item);
      if (wrongEcho.passed) {
        throw new Error('Unrelated echo transcript should fail for ' + item.id);
      }
    }
    return { total: appState.items.length, inlineRecallCount };
  })()`);
  assert(drillStats.inlineRecallCount >= 85, `Expected >= 85 inline recall spans, got ${drillStats.inlineRecallCount}`);

  // 5. Test Listen & Echo penalty-free skip ("Can't speak right now")
  run(`(() => {
    const target = appState.items[2];
    persistProgressRecordToState({ id: target.id, status: 'practicing', srsStage: 3, missedCount: 0 });
    startPracticeLesson('echo');
    const session = appState.practice.session;
    session.combo = 4;
    const initialCount = session.initialStepCount;
    practiceSkipStep();
    if (session.combo !== 4) throw new Error('Skipping echo step must not break combo');
    if (session.initialStepCount !== initialCount - 1) throw new Error('Skipping echo must decrement initialStepCount');
    if (appState.progressMap.get(target.id).missedCount !== 0) throw new Error('Skipping echo must not record a miss');
    exitPracticeLesson();
  })()`);

  // 6. Test Today Completion Bridge & Recall Mode
  run(`(() => {
    switchView('today');
    setTodayMode('recall');
    appState.todayIndex = 0;
    appState.todayBridgeOpen = false;
    renderTodayView();
    const firstId = appState.todayIds[0];
    if (!document.getElementById('today-workspace').innerHTML.includes('Reveal Native Expression')) {
      throw new Error('Today Recall mode should hide phrase until revealed');
    }
    revealTodayRecallCard(firstId);
    if (document.getElementById('today-workspace').innerHTML.includes('Reveal Native Expression')) {
      throw new Error('Today Recall card should reveal full phrase card');
    }

    // Stepping past last card opens completion bridge instead of wrapping to 0
    appState.todayIndex = appState.todayIds.length - 1;
    stepTodayFocusCard(1);
    if (!appState.todayBridgeOpen) throw new Error('Expected Today completion bridge on last card Next');
    if (!document.getElementById('today-workspace').innerHTML.includes('launchTodayPracticeBridge')) {
      throw new Error('Bridge CTA missing');
    }

    // Launching bridge starts Practice lesson scoped to today's batch
    launchTodayPracticeBridge();
    if (appState.currentView !== 'practice' || appState.practice.stage !== 'session' || appState.practice.scope !== 'today') {
      throw new Error('Bridge failed to launch Today practice session');
    }
    exitPracticeLesson();
  })()`);

  // 7. Test EN + PL Default vs. English-Only Immersion Mode (including mid-step switching)
  run(`(() => {
    const sample = appState.items.find(i => i.polish && i.flat && i.polish !== i.flat);
    appState.immersionMode = false;
    appState.openPolishIds.add(sample.id);
    const plCue = getPracticeMeaningCue(sample, 80);
    const cardWithPl = renderFullPhraseCard(sample);
    if (!cardWithPl.includes("toggleDrawer('polish'") || !cardWithPl.includes(sample.polish)) {
      throw new Error('EN+PL card must include Polish drawer and text');
    }

    const matchStep = buildMatchStep(appState.items.slice(0, 4));
    const matchHtmlPl = renderStepMatch(matchStep);
    if (!matchHtmlPl.includes('Meaning / Polish') || !matchHtmlPl.includes(escapeHtml(getPracticeMeaningCue(matchStep.right[0].item, 62)))) {
      throw new Error('EN+PL Match header and Polish cues expected');
    }

    toggleImmersionMode();
    if (!appState.immersionMode) throw new Error('Expected immersionMode === true');
    const enCue = getPracticeMeaningCue(sample, 80);
    if (enCue === plCue) throw new Error('Immersion cue must switch from Polish to English paraphrase');
    const cardEnOnly = renderFullPhraseCard(sample);
    if (cardEnOnly.includes("toggleDrawer('polish'") || cardEnOnly.includes(escapeHtml(sample.polish))) {
      throw new Error('EN-Only card must hide Polish drawer and Polish text');
    }

    // Mid-step Match Pairs re-render immediately switches right-column cues without rebuilding step
    const matchHtmlEn = renderStepMatch(matchStep);
    if (!matchHtmlEn.includes('Plain English Paraphrase') || !matchHtmlEn.includes(escapeHtml(getPracticeMeaningCue(matchStep.right[0].item, 62)))) {
      throw new Error('EN-Only Match header and English paraphrase cues expected');
    }
    toggleImmersionMode();
  })()`);

  // 8. Test ★ Bookmarks, Library Filters (due/starred/tricky), and v6 Backup Round-Trip + Legacy v5 Restore
  await run(`(async () => {
    const a = appState.items[0];
    const b = appState.items[1];
    const pastIso = new Date(Date.now() - 3600 * 1000).toISOString();

    // Star item 'a' while still New, and put item 'b' at Stage 4 with a lapse & due timestamp
    toggleItemStar(a.id);
    if (!appState.itemsById.get(a.id).starred) throw new Error('Star toggle failed');
    if (getPracticePool('starred')[0].id !== a.id && !getPracticePool('starred').some(x => x.id === a.id)) {
      throw new Error('Starred pool missing starred item');
    }

    persistProgressRecordToState({
      id: b.id,
      status: 'practicing',
      srsStage: 4,
      nextReviewAt: pastIso,
      correctCount: 5,
      missedCount: 2,
      lapses: 1,
      productionHits: 1,
      starred: false,
      updatedAt: pastIso,
    });

    // Check Library filters for starred, due, tricky
    setLibraryFilter('status', 'starred');
    if (!document.getElementById('library-cards-list').innerHTML.includes(escapeHtml(a.phrase))) {
      throw new Error('Library starred filter failed');
    }
    setLibraryFilter('status', 'due');
    if (!document.getElementById('library-cards-list').innerHTML.includes(escapeHtml(b.phrase))) {
      throw new Error('Library due filter failed');
    }
    setLibraryFilter('status', 'tricky');
    if (!document.getElementById('library-cards-list').innerHTML.includes(escapeHtml(b.phrase))) {
      throw new Error('Library tricky filter failed');
    }
    resetLibraryFilters();

    // Export v6 JSON backup and verify rich SRS + bookmark fields survive wipe & restore
    const backupJson = buildBackupPayloadString();
    const parsed = JSON.parse(backupJson);
    if (parsed.schemaVersion !== 6) throw new Error('Expected backup schemaVersion 6');
    if (!parsed.progress[a.id]?.starred) throw new Error('Starred New item must be included in v6 backup');
    if (parsed.progress[b.id]?.srsStage !== 4 || parsed.progress[b.id]?.productionHits !== 1) {
      throw new Error('SRS fields missing from v6 backup');
    }

    // Wipe progress for a & b, then restore v6 backup
    await LexisDB.deleteOne('progress', a.id);
    await LexisDB.deleteOne('progress', b.id);
    await hydrateStateFromDB();
    if (appState.itemsById.get(a.id).starred) throw new Error('Expected starred cleared after wipe');

    await applyRestoredItems(backupJson);
    if (!appState.itemsById.get(a.id).starred) throw new Error('v6 restore failed to restore starred');
    if (appState.itemsById.get(b.id).srsStage !== 4 || appState.itemsById.get(b.id).productionHits !== 1) {
      throw new Error('v6 restore failed to restore srsStage/productionHits');
    }

    // Verify backwards compatibility with legacy v5 backup
    const c = appState.items[2];
    const v5Backup = JSON.stringify({
      app: 'Lexis',
      schemaVersion: 5,
      progress: { [c.id]: { status: 'mastered', updatedAt: pastIso } },
      customItems: []
    });
    await applyRestoredItems(v5Backup);
    if (appState.itemsById.get(c.id).status !== 'mastered' || appState.itemsById.get(c.id).srsStage !== 5) {
      throw new Error('Legacy v5 backup failed to normalize to Stage 5 Mastered');
    }
  })()`);

  console.log('PHASE2_VM_OK');
})().catch(err => {
  console.error(err);
  process.exit(1);
});
""";

        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            js_file = Path(tmpdir) / "app_main.js"
            harness_file = Path(tmpdir) / "run_harness.js"
            js_file.write_text(main_js, encoding="utf-8")
            harness_file.write_text(harness, encoding="utf-8")

            env = os.environ.copy()
            env["LEXIS_REPO_ROOT"] = str(REPO_ROOT)
            env["LEXIS_TMP_JS"] = str(js_file)

            proc = subprocess.run(
                ["node", str(harness_file)],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Phase 2 Node VM tests failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("PHASE2_VM_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
