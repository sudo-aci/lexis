"""Unit and integration tests for Phase 2: 6-stage adaptive SRS, production drills, Today bridge, Immersion mode, and v6 backups."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def extract_main_app_script() -> str:
    html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.DOTALL | re.IGNORECASE)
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
      dataset: {},
      className: '',
      classList: makeClassList(),
      setAttribute() {},
      removeAttribute() {},
      getAttribute() { return null; },
      appendChild() {},
      removeChild() {},
      scrollTo() {},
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

let blobCounter = 0;
const liveBlobUrls = new Set();

const documentStub = {
  documentElement: {
    classList: makeClassList(),
    offsetHeight: 0,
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
    classList: makeClassList(),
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
  location: { protocol: 'file:', hash: '' },
  history: { state: null, pushState() {}, replaceState() {}, back() {} },
  innerWidth: 1280,
  scrollTo() {},
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  confirm: () => true,
  fetch: async () => ({ ok: false, status: 404 }),
  setTimeout: () => 1,
  clearTimeout: () => {},
  requestAnimationFrame: (fn) => fn(),
  localStorage: localStorageStub,
  document: documentStub,
  navigator: { storage: null, mediaDevices: null, clipboard: null },
  URL: {
    createObjectURL: () => {
      const u = `blob:lexis-test-${++blobCounter}`;
      liveBlobUrls.add(u);
      return u;
    },
    revokeObjectURL: (u) => {
      liveBlobUrls.delete(u);
    },
  },
  Blob: class MockBlob {
    constructor(parts, opts) { this.parts = parts; this.type = opts?.type || ''; this.size = 16; }
  },
  Audio: class MockAudio {
    play() { return Promise.resolve(); }
    pause() {}
  },
  Image: class MockImage {},
  speechSynthesis: {
    getVoices: () => [{ lang: 'en-US', name: 'Mock US', voiceURI: 'mock-us' }],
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

const run = (code) => vm.runInContext(code, context);

(async () => {
  // 1. Load manifest units + all shipped curated packs (107 items) into LexisDB & appState
  const manifest = JSON.parse(fs.readFileSync(path.join(repoRoot, 'data', 'manifest.json'), 'utf8'));
  const packsDir = path.join(repoRoot, 'data', 'packs');
  const packFiles = fs.readdirSync(packsDir).filter(f => f.endsWith('.json')).sort();
  const allItems = [];
  for (const pf of packFiles) {
    const raw = JSON.parse(fs.readFileSync(path.join(packsDir, pf), 'utf8'));
    const packId = raw.pack?.id || pf.replace(/\.json$/, '');
    raw.items.forEach((entry, idx) => {
      const norm = context.normalizePhraseItem(entry, packId, idx);
      assert(norm, `Failed to normalize item in ${pf}`);
      allItems.push(context.applyProgressFieldsToItem(norm, null));
    });
  }
  assert.strictEqual(allItems.length, 107, `Expected 107 curated items, got ${allItems.length}`);

  context.__seedItems = allItems;
  context.__manifest = manifest;
  await run(`(async () => {
    appState.packManifest = __manifest;
    appState.units = __manifest.units;
    await LexisDB.putMany('items', __seedItems);
    await hydrateStateFromDB();
    appState.spotlightOpen = true;
    generateTodayBatch();
  })()`);

  // 2. Test 6-Stage Automatic SRS + Active-Production Mastery Gate
  const t0 = Date.UTC(2026, 10, 30, 12, 0, 0);
  context.__t0 = t0;
  const srsRes = run(`(() => {
    const assertEq = (a, b, msg) => { if (a !== b) throw new Error(msg + ': ' + a + ' !== ' + b); };
    let rec = normalizeProgressRecord({ id: 'ev-01', status: 'new' }, 'ev-01');
    assertEq(rec.srsStage, 0, 'Initial stage');
    assertEq(rec.nextReviewAt, null, 'New item has no due timestamp');

    const expectedStages = [
      [1, 4 * 3600 * 1000],
      [2, 24 * 3600 * 1000],
      [3, 3 * 24 * 3600 * 1000],
      [4, 7 * 24 * 3600 * 1000],
    ];
    for (const [expStage, expDelta] of expectedStages) {
      const out = computeSrsOutcome(rec, { isCorrect: true, isProduction: false, nowMs: __t0 });
      rec = out.record;
      assertEq(rec.srsStage, expStage, 'Stage progression');
      assertEq(rec.status, 'practicing', 'Stages 1..4 remain practicing');
      assertEq(Date.parse(rec.nextReviewAt) - __t0, expDelta, 'Interval delta for stage ' + expStage);
    }

    // Stage 4 -> 5 BLOCKED when productionHits === 0
    const gated = computeSrsOutcome(rec, { isCorrect: true, isProduction: false, nowMs: __t0 });
    assertEq(gated.gatedByProduction, true, 'Stage 4 recognition without production must gate');
    assertEq(gated.promotedToMastered, false, 'Must not promote without production');
    assertEq(gated.record.srsStage, 4, 'Remains Stage 4');
    assertEq(gated.record.status, 'practicing', 'Remains practicing while gated');

    // Passing 1 active-production drill unlocks Stage 5 (21d Mastered)
    const unlocked = computeSrsOutcome(gated.record, { isCorrect: true, isProduction: true, nowMs: __t0 });
    assertEq(unlocked.promotedToMastered, true, 'Promoted to Mastered');
    assertEq(unlocked.record.srsStage, 5, 'Stage 5 Mastered');
    assertEq(unlocked.record.status, 'mastered', 'Status mastered');
    assertEq(Date.parse(unlocked.record.nextReviewAt) - __t0, 21 * 24 * 3600 * 1000, '21d initial Mastered interval');

    // Resurfaces at 21d and expands to 60d on clean review
    const itemView = applyProgressFieldsToItem({ id: 'ev-01', phrase: 'test' }, unlocked.record);
    assertEq(isItemDue(itemView, __t0 + 20 * 24 * 3600 * 1000), false, 'Not due at 20d');
    assertEq(isItemDue(itemView, __t0 + 21 * 24 * 3600 * 1000), true, 'Due at 21d');

    const expanded = computeSrsOutcome(unlocked.record, { isCorrect: true, isProduction: false, nowMs: __t0 });
    assertEq(expanded.record.srsStage, 5, 'Stays Stage 5');
    assertEq(expanded.record.masteryReps, 1, 'masteryReps incremented');
    assertEq(expanded.intervalLabel, '60d', 'Expands to 60d');
    assertEq(Date.parse(expanded.record.nextReviewAt) - __t0, 60 * 24 * 3600 * 1000, '60d expanded Mastered interval');

    // Lapse from Stage 5 drops to Stage 3 (1d) and flags Tricky
    const lapsed = computeSrsOutcome(expanded.record, { isCorrect: false, isProduction: false, nowMs: __t0 });
    assertEq(lapsed.lapsedFromMastered, true, 'lapsedFromMastered');
    assertEq(lapsed.record.srsStage, 3, 'Drops to Stage 3');
    assertEq(lapsed.record.status, 'practicing', 'Status returns to practicing');
    assertEq(lapsed.intervalLabel, '1d', '1d lapse interval');
    assertEq(Date.parse(lapsed.record.nextReviewAt) - __t0, 24 * 3600 * 1000, '1d interval ms');
    const trickyView = applyProgressFieldsToItem({ id: 'ev-01', phrase: 'test' }, lapsed.record);
    assertEq(isItemTricky(trickyView), true, 'Lapsed item is marked tricky');

    // Lower-stage miss drops max(1, stage - 2) with 4h interval
    const dropFrom3 = computeSrsOutcome(lapsed.record, { isCorrect: false, isProduction: false, nowMs: __t0 });
    assertEq(dropFrom3.record.srsStage, 1, 'Stage 3 miss drops to Stage 1');
    assertEq(Date.parse(dropFrom3.record.nextReviewAt) - __t0, 4 * 3600 * 1000, '4h recovery interval');
    return true;
  })()`);
  assert.strictEqual(srsRes, true);

  // 3. Reviewer Finding #4 Regression: Same-session 3 -> 4 -> 5 double-advance BLOCKED vs. pre-existing Stage-4 gate UNLOCKED
  await run(`(async () => {
    const item = appState.items[0];

    // Case A: Item enters lesson at Stage 3 -> Wave 1 recognition advances 3 -> 4; Wave 2 production MUST NOT advance 4 -> 5 in same lesson!
    await persistProgressRecord({ id: item.id, status: 'practicing', srsStage: 3, productionHits: 0 });
    const sessionA = new Map();
    await recordExerciseOutcome(item.id, true, false, false, sessionA);
    if (appState.progressMap.get(item.id).srsStage !== 4) throw new Error('Expected 3 -> 4 on first exposure');
    await recordExerciseOutcome(item.id, true, true, false, sessionA);
    const afterSameSessionProd = appState.progressMap.get(item.id);
    if (afterSameSessionProd.srsStage !== 4) {
      throw new Error('Same-session 3 -> 4 -> 5 double-advance should be blocked, got stage ' + afterSameSessionProd.srsStage);
    }
    if (afterSameSessionProd.productionHits !== 1) {
      throw new Error('Expected productionHits credited on Stage 4 item');
    }

    // Case B: Item enters lesson ALREADY at Stage 4 with productionHits: 0 -> recognition gated at 4, then production unlocks 5!
    await persistProgressRecord({ id: item.id, status: 'practicing', srsStage: 4, productionHits: 0 });
    const sessionB = new Map();
    await recordExerciseOutcome(item.id, true, false, false, sessionB);
    if (appState.progressMap.get(item.id).srsStage !== 4) throw new Error('Expected gated Stage 4');
    await recordExerciseOutcome(item.id, true, true, false, sessionB);
    if (appState.progressMap.get(item.id).srsStage !== 5) throw new Error('Pre-existing Stage 4 gated item should unlock Stage 5');
  })()`);

  // 4. Reviewer Finding #1 & #2 Regressions + All 107 Curated Items Drill Validation
  const drillStats = run(`(() => {
    // Finding #2: Generic sentences must NOT false-positive on any of the 107 items!
    const genericSentence = 'I am going to work on this project tonight with my team.';
    const falsePositives = appState.items.filter(it => matchesTargetExpression(genericSentence, it)).map(it => it.id);
    if (falsePositives.length > 0) {
      throw new Error('False positive phrase detection on generic sentence for: ' + falsePositives.join(', '));
    }

    // Finding #2: Inflected & contracted forms must match accurately
    const mustMatchPairs = [
      ['msl-07', "Please don't gatekeep that coffee shop"],
      ['msl-07', 'She gatekept the recipe for years'],
      ['msl-10', 'He got the ick right away'],
      ['ev-11', 'She had a soft spot for stray dogs'],
      ['cns-09', "I'm down to grab coffee after five"],
      ['cns-04', 'He bailed on dinner at the last second'],
      ['mw-04', "Let's loop Sarah in on the new roadmap"],
      ['mw-09', 'Everything boiled down to timing'],
      ['mw-14', 'They zoomed in on the onboarding funnel'],
    ];
    for (const [id, sentence] of mustMatchPairs) {
      const it = appState.itemsById.get(id);
      if (!it || !matchesTargetExpression(sentence, it)) {
        throw new Error('Expected matchesTargetExpression=true for ' + id + ' on: ' + sentence);
      }
    }

    // Finding #1: Specific edge-case items in Full-Chunk Recall
    const cns09 = createStep('recall', appState.itemsById.get('cns-09'));
    if (cns09.acceptedForms.some(f => f.includes(')') || f.includes('('))) {
      throw new Error('cns-09 canonical forms contain unbalanced parens: ' + JSON.stringify(cns09.acceptedForms));
    }
    if (!evaluateRecallAnswer('be down', cns09).isCorrect || !evaluateRecallAnswer("I'm down", cns09).isCorrect) {
      throw new Error('cns-09 should accept both be down and contracted I am down');
    }

    const ev09 = createStep('recall', appState.itemsById.get('ev-09'));
    if (ev09.contextBefore.endsWith("I'") || ev09.contextBefore.endsWith("I’")) {
      throw new Error('ev-09 split contraction in contextBefore: ' + JSON.stringify(ev09.contextBefore));
    }
    if (!evaluateRecallAnswer("I'm in two minds about", ev09).isCorrect || !evaluateRecallAnswer('be in two minds about', ev09).isCorrect) {
      throw new Error('ev-09 should accept contracted and infinitive forms');
    }

    const c2sl04 = createStep('recall', appState.itemsById.get('c2-sl-04'));
    if (!/sleep on$/i.test(c2sl04.expectedDisplay.trim())) {
      throw new Error('c2-sl-04 trailing [something] swallowed object noun phrase: ' + c2sl04.expectedDisplay);
    }
    const ev12 = createStep('recall', appState.itemsById.get('ev-12'));
    if (!/put it past$/i.test(ev12.expectedDisplay.trim())) {
      throw new Error('ev-12 trailing [someone] swallowed object pronoun: ' + ev12.expectedDisplay);
    }
    const mw05 = createStep('recall', appState.itemsById.get('mw-05'));
    if (!/bandwidth for$/i.test(mw05.expectedDisplay.trim())) {
      throw new Error('mw-05 trailing [something] swallowed object noun phrase: ' + mw05.expectedDisplay);
    }
    const mw09 = createStep('recall', appState.itemsById.get('mw-09'));
    if (!/boils down to$/i.test(mw09.expectedDisplay.trim())) {
      throw new Error('mw-09 trailing [something] swallowed object clause: ' + mw09.expectedDisplay);
    }

    const msl05 = createStep('recall', appState.itemsById.get('msl-05'));
    if (msl05.acceptedForms.some(f => /giving it$/i.test(f))) {
      throw new Error('msl-05 turned [X] into "it": ' + JSON.stringify(msl05.acceptedForms));
    }

    let inlineRecallCount = 0;
    for (const item of appState.items) {
      const rStep = createStep('recall', item);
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
      if (!isProductionStep(rStep)) throw new Error('Unhinted recall must count as production');
      rStep.showHint = true;
      if (isProductionStep(rStep)) throw new Error('Hinted recall must NOT count as production');

      if (item.id === 'exp-03') {
        const noPunct = evaluateRecallAnswer('its a toss up', rStep);
        const expanded = evaluateRecallAnswer('it is a toss up', rStep);
        if (!noPunct.isCorrect || noPunct.hadTypo || !expanded.isCorrect || expanded.hadTypo) {
          throw new Error('Expected apostrophe/hyphen-free and expanded forms to pass cleanly for exp-03');
        }
      }

      // Dialogue step
      const dStep = createStep('dialogue', item);
      if (dStep.type === 'dialogue') {
        if (dStep.dialogueChoices.length < 3) throw new Error('Dialogue choices < 3 for ' + item.id);
        if (!dStep.dialogueChoices[dStep.dialogueCorrectIdx]?.isCorrect) {
          throw new Error('Invalid dialogueCorrectIdx for ' + item.id);
        }
      }

      // Sentence Builder unhinted behavior on SRS Stage >= 2
      const bHinted = createStep('builder', { ...item, srsStage: 1 });
      const bUnhinted = createStep('builder', { ...item, srsStage: 2 });
      if (bHinted.unhinted !== false || isProductionStep(bHinted) !== false) {
        throw new Error('Stage 1 builder should show scaffold');
      }
      if (bUnhinted.unhinted !== true || isProductionStep(bUnhinted) !== true) {
        throw new Error('Stage 2 builder should be unhinted production');
      }
      bUnhinted.revealedIdiomHint = true;
      if (isProductionStep(bUnhinted) !== false) {
        throw new Error('Peeking idiom hint disables production credit');
      }

      // Listen & Echo transcript scoring
      const eStep = createStep('echo', item);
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

  // 5. Reviewer Finding #3 Regression: LexisEcho async getUserMedia cancel, Blob URL Set revocation, empty-STT guard & penalty-free skip
  await run(`(async () => {
    let pendingResolve = null;
    let stoppedTracks = 0;
    let lastRecInstance = null;

    window.SpeechRecognition = class MockSpeechRec {
      constructor() { lastRecInstance = this; }
      start() {}
      stop() {}
      abort() {}
    };
    window.MediaRecorder = class MockMediaRecorder {
      constructor(stream) {
        this.stream = stream;
        this.state = 'inactive';
        this.mimeType = 'audio/webm';
        this.ondataavailable = null;
        this.onstop = null;
      }
      start() { this.state = 'recording'; }
      stop() {
        this.state = 'inactive';
        if (this.ondataavailable) this.ondataavailable({ data: new Blob(['audio']) });
        if (this.onstop) this.onstop();
      }
    };
    navigator.mediaDevices = {
      getUserMedia: () => new Promise((res) => { pendingResolve = res; }),
    };

    const echoStep = createStep('echo', appState.items[3]);

    // 5a. Start recording, then stop() BEFORE getUserMedia resolves -> stream tracks must stop immediately on resolve!
    const pStart = LexisEcho.start(echoStep, () => {});
    LexisEcho.stop(echoStep, () => {});
    pendingResolve({
      getTracks: () => [{ stop: () => { stoppedTracks += 1; } }],
    });
    await pStart;
    if (stoppedTracks !== 1 || echoStep.isRecording || echoStep.hasRecording) {
      throw new Error('Pending getUserMedia stream was not cancelled cleanly on early stop()');
    }

    // 5b. Normal 2-take recording + empty STT guard + Blob URL Set cleanup
    navigator.mediaDevices.getUserMedia = async () => ({
      getTracks: () => [{ stop: () => { stoppedTracks += 1; } }],
    });
    await LexisEcho.start(echoStep, () => {});
    // Empty interim STT result must NOT set sttEvaluated=true
    lastRecInstance.onresult({ results: [[{ transcript: '   ' }]] });
    if (echoStep.sttEvaluated !== false) {
      throw new Error('Empty STT transcript must keep sttEvaluated === false');
    }
    // Spoken transcript sets sttEvaluated=true
    lastRecInstance.onresult({ results: [[{ transcript: echoStep.echoText }]] });
    if (echoStep.sttEvaluated !== true || echoStep.matchPct < 95) {
      throw new Error('Non-empty STT transcript failed to evaluate');
    }
    LexisEcho.stop(echoStep, () => {});
    const firstUrl = echoStep.selfAudioUrl;
    if (!firstUrl || LexisEcho.getRecordedUrlCount() !== 1) {
      throw new Error('Expected 1 recorded Blob URL after take 1');
    }

    // Second take revokes first Blob URL and resets stale transcript/matchPct
    await LexisEcho.start(echoStep, () => {});
    if (echoStep.transcript !== '' || echoStep.sttEvaluated !== false || echoStep.hasRecording !== false) {
      throw new Error('Re-recording did not clear stale transcript/sttEvaluated state');
    }
    LexisEcho.stop(echoStep, () => {});
    if (LexisEcho.getRecordedUrlCount() !== 1 || echoStep.selfAudioUrl === firstUrl) {
      throw new Error('Expected take 1 Blob URL revoked and replaced on take 2');
    }
    LexisEcho.cleanup(true);
    if (LexisEcho.getRecordedUrlCount() !== 0) {
      throw new Error('cleanup(true) must revoke all recorded Blob URLs');
    }

    // 5c. Penalty-free skip ("Can't speak right now") preserves combo and records 0 misses
    const target = appState.items[4];
    await persistProgressRecord({ id: target.id, status: 'practicing', srsStage: 3, missedCount: 0 });
    startFocusedDrill('echo', 'all');
    appState.lesson.combo = 4;
    skipCurrentLessonStep();
    if (appState.lesson.combo !== 4) throw new Error('Skipping echo step must not break combo');
    if (appState.progressMap.get(target.id).missedCount !== 0) throw new Error('Skipping echo must not record a miss');
    closeLesson();
  })()`);
  assert.strictEqual(liveBlobUrls.size, 0, 'Expected 0 leaked Blob URLs after lesson cleanup');

  // 6. Test 7-Phrase Daily Spotlight (Study | Recall + Completion Bridge)
  run(`(() => {
    navigate('learn');
    if (appState.todayIds.length !== 7) {
      throw new Error('Expected 7 Daily Spotlight cards, got ' + appState.todayIds.length);
    }
    const cats = { Everyday: 0, Workplace: 0, Syntax: 0 };
    appState.todayIds.forEach(id => { cats[appState.itemsById.get(id).category] += 1; });
    if (cats.Everyday !== 3 || cats.Workplace !== 3 || cats.Syntax !== 1) {
      throw new Error('Expected 3 Everyday / 3 Workplace / 1 Syntax Spotlight balance, got ' + JSON.stringify(cats));
    }

    setSpotlightMode('recall');
    appState.todayIndex = 0;
    appState.todayBridgeOpen = false;
    renderLearnView();
    const firstId = appState.todayIds[0];
    if (!document.getElementById('learn-spotlight-slot').innerHTML.includes('Reveal Native Expression')) {
      throw new Error('Spotlight Recall mode should hide phrase until revealed');
    }
    revealSpotlightRecallCard(firstId);
    if (document.getElementById('learn-spotlight-slot').innerHTML.includes('Reveal Native Expression')) {
      throw new Error('Spotlight Recall card should reveal full phrase contrast');
    }

    // Stepping past the 7th card opens Completion Bridge instead of wrapping silently
    appState.todayIndex = appState.todayIds.length - 1;
    stepSpotlightCard(1);
    if (!appState.todayBridgeOpen) throw new Error('Expected Spotlight Completion Bridge on card 7 Next');
    if (!document.getElementById('learn-spotlight-slot').innerHTML.includes("Practice Today's 7")) {
      throw new Error('Spotlight Completion Bridge CTA missing');
    }

    startFocusedDrill('mixed-spotlight', 'today');
    if (!appState.lesson || appState.lesson.scope !== 'today') {
      throw new Error('Bridge failed to launch Today Spotlight lesson');
    }
    closeLesson();
  })()`);

  // 7. Test EN + PL Default vs. English-Only Immersion Mode (including mid-step Match Pairs switching)
  run(`(() => {
    const sample = appState.items.find(i => i.polish && i.polish !== '—' && i.flat && i.polish !== i.flat);
    appState.cueMode = 'en_pl';
    appState.expandedItemIds.add(sample.id);
    const cardWithPl = renderAccordionItemHtml(sample);
    if (!cardWithPl.includes('Polish Equivalent (PL)') || !cardWithPl.includes(escapeHtml(sample.polish))) {
      throw new Error('EN+PL accordion card must display Polish Equivalent');
    }

    openLessonSession({
      kind: 'drill',
      title: 'Match Test',
      steps: [createStep('match', sample, { pairs: appState.items.slice(0, 4) })],
      replayFn: () => {},
    });
    const matchHtmlPl = document.getElementById('lesson-stage-slot').innerHTML;
    if (!matchHtmlPl.includes('Meaning / Polish Cue') || !matchHtmlPl.includes('PL:')) {
      throw new Error('EN+PL Match Pairs should show Polish cues');
    }

    // Toggle Immersion mid-step!
    toggleImmersionMode();
    if (appState.cueMode !== 'en') throw new Error('Expected cueMode === "en"');
    const cardEnOnly = renderAccordionItemHtml(sample);
    if (cardEnOnly.includes('Polish Equivalent (PL)') || cardEnOnly.includes(escapeHtml(sample.polish))) {
      throw new Error('EN-Only accordion card must hide Polish Equivalent');
    }
    const matchHtmlEn = document.getElementById('lesson-stage-slot').innerHTML;
    if (!matchHtmlEn.includes('Plain English Paraphrase') || matchHtmlEn.includes('PL:')) {
      throw new Error('EN-Only Match Pairs must immediately hide Polish cues mid-step');
    }

    closeLesson();
    toggleImmersionMode();
  })()`);

  // 8. Test ★ Bookmarks, Library Filters (due/starred/tricky), and v6 Backup Round-Trip + Legacy v5 Restore
  await run(`(async () => {
    const a = appState.items[0];
    const b = appState.items[1];
    const pastMs = Date.now() - 3600 * 1000;
    const pastIso = new Date(pastMs).toISOString();

    await toggleItemStar(a.id);
    if (!appState.itemsById.get(a.id).starred) throw new Error('Star toggle failed');
    if (!getPracticeScopePool('starred').some(x => x.id === a.id)) {
      throw new Error('Starred scope pool missing starred item');
    }

    await persistProgressRecord({
      id: b.id,
      status: 'practicing',
      srsStage: 4,
      nextDueAt: pastMs,
      nextReviewAt: pastIso,
      correctCount: 5,
      missedCount: 2,
      lapses: 1,
      productionHits: 1,
      starred: false,
      updatedAt: pastIso,
    });

    navigate('library');
    appState.lib.filter = 'starred';
    renderLibraryView();
    if (!document.getElementById('library-cards-list').innerHTML.includes(escapeHtml(a.phrase))) {
      throw new Error('Library starred filter failed');
    }

    appState.lib.filter = 'due';
    renderLibraryView();
    if (!document.getElementById('library-cards-list').innerHTML.includes(escapeHtml(b.phrase))) {
      throw new Error('Library due filter failed');
    }

    appState.lib.filter = 'tricky';
    renderLibraryView();
    if (!document.getElementById('library-cards-list').innerHTML.includes(escapeHtml(b.phrase))) {
      throw new Error('Library tricky filter failed');
    }
    appState.lib.filter = 'all';

    // Export v6 JSON backup and verify rich SRS + bookmark fields survive wipe & restore
    const backupJson = buildBackupPayloadString();
    const parsed = JSON.parse(backupJson);
    if (parsed.schemaVersion !== 6) throw new Error('Expected backup schemaVersion 6');
    if (!parsed.progress[a.id]?.starred) throw new Error('Starred New item must be included in v6 backup');
    if (parsed.progress[b.id]?.srsStage !== 4 || parsed.progress[b.id]?.productionHits !== 1) {
      throw new Error('SRS fields missing from v6 backup');
    }

    await LexisDB.deleteOne('progress', a.id);
    await LexisDB.deleteOne('progress', b.id);
    await hydrateStateFromDB();
    if (appState.itemsById.get(a.id).starred) throw new Error('Expected starred cleared after wipe');

    await applyRestoredItems(backupJson);
    if (!appState.itemsById.get(a.id).starred) throw new Error('v6 restore failed to restore starred');
    if (appState.itemsById.get(b.id).srsStage !== 4 || appState.itemsById.get(b.id).productionHits !== 1) {
      throw new Error('v6 restore failed to restore srsStage/productionHits');
    }

    // Legacy v5 backup compatibility
    const c = appState.items[2];
    const v5Backup = JSON.stringify({
      app: 'Lexis',
      schemaVersion: 5,
      progress: { [c.id]: { status: 'mastered', updatedAt: pastIso } },
      customItems: [],
    });
    await applyRestoredItems(v5Backup);
    if (appState.itemsById.get(c.id).status !== 'mastered' || appState.itemsById.get(c.id).srsStage !== 5) {
      throw new Error('Legacy v5 backup failed to normalize to Stage 5 Mastered');
    }
  })()`);

  console.log('PHASE2_VM_OK');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

        with tempfile.TemporaryDirectory() as tmp_dir:
            js_path = Path(tmp_dir) / "lexis_main.js"
            harness_path = Path(tmp_dir) / "run_harness.js"
            js_path.write_text(main_js, encoding="utf-8")
            harness_path.write_text(harness, encoding="utf-8")

            env = dict(os.environ)
            env["LEXIS_REPO_ROOT"] = str(REPO_ROOT)
            env["LEXIS_TMP_JS"] = str(js_path)

            proc = subprocess.run(
                ["node", str(harness_path)],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Node VM Phase 2 test suite failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("PHASE2_VM_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
