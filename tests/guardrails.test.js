const test = require("node:test");
const assert = require("node:assert/strict");
const g = require("../src/guardrails.js");

const brief = {
  brand: "Kavan Coffee", product: "single-origin beans", audience: "home baristas", objective: "first order",
  language: "en", claims: ["20% off the first order", "free shipping over $30"], cta: "SHOP_NOW", variants: 3,
};
const book = { never_say: ["cheap", "best coffee in the world"] };
const ok = { headline: "Fresh beans, 20% off", primary_text: "Roasted this week. Free shipping over $30.", description: "First order only", cta: "SHOP_NOW" };

test("validateBrief fills defaults and rejects bad input", () => {
  const r = g.validateBrief({ brand: "A", product: "B", audience: "C", objective: "D" });
  assert.equal(r.ok, true);
  assert.deepEqual([r.brief.language, r.brief.cta, r.brief.variants, r.brief.claims], ["en", "LEARN_MORE", 3, []]);
  const bad = g.validateBrief({ brand: "", product: "B", audience: "C", objective: "D", cta: "BUY", variants: 9 });
  assert.equal(bad.ok, false);
  assert.deepEqual(bad.errors.sort(), ["cta:" + g.CTA_TYPES.join("|"), "missing:brand", "variants:1-5"].sort());
  assert.equal(g.validateBrief(null).ok, false);
  assert.ok(g.validateBrief({ ...brief, audience: "x".repeat(501) }).errors.includes("too-long:audience"));
});

test("numbers are canonical", () => {
  assert.deepEqual([...g.numbers("Save $1,500 or 20 percent, 7.0 stars, %15 indirim")].sort(), ["1500", "15%", "20%", "7"].sort());
});

test("a compliant variant passes", () => {
  assert.deepEqual(g.checkVariant(ok, brief, book), []);
});

test("a number that is not in the allowed claims is blocked", () => {
  const r = g.checkVariant({ ...ok, headline: "Fresh beans, 50% off" }, brief, book);
  assert.deepEqual(r, ["unsupported-number:50%"]);
  // a percentage cannot be justified by a bare number elsewhere ("$20" does not allow "20%")
  const b2 = { ...brief, claims: ["orders over $20 ship free"] };
  assert.deepEqual(g.checkVariant({ ...ok, headline: "20% off", primary_text: "Orders over $20 ship free." }, b2, book), ["unsupported-number:20%"]);
});

test("policy, personal attributes, brand words, length, CTA and shouting", () => {
  const r = g.checkVariant({
    headline: "Guaranteed best coffee in the world, CHEAP", primary_text: "Are you overweight? " + "x".repeat(120),
    description: "Buy", cta: "LEARN_MORE",
  }, brief, book);
  for (const want of ["policy:guarantee", "personal-attribute:overweight", "brand-never-say:cheap",
    "brand-never-say:best coffee in the world", "too-long:headline:42>40", "cta:LEARN_MORE!=SHOP_NOW"]) {
    assert.ok(r.some((x) => x.startsWith(want)), `${want} in ${r}`);
  }
  assert.ok(g.checkVariant({ ...ok, primary_text: "Roasted FRESHLY this week." }, brief, book).includes("shouting:all-caps-word"));
  assert.deepEqual(g.checkVariant({ ...ok, primary_text: "Roasted this week, ships via UPS." }, brief, book), []);   // short acronyms are fine
});

test("whole words only: 'cure' does not match 'secure'", () => {
  assert.equal(g.hasPhrase("Secure checkout", "cure"), false);
  assert.equal(g.hasPhrase("It cures nothing", "cures"), true);
});

test("checkVariants splits passed and failed and survives bad model output", () => {
  const r = g.checkVariants(JSON.stringify({ variants: [ok, { ...ok, headline: "Risk-free beans" }] }), brief, book);
  assert.equal(r.passed.length, 1);
  assert.deepEqual(r.failed[0].reasons, ["policy:risk-free"]);
  assert.deepEqual(g.checkVariants("not json", brief, book).failed[0].reasons, ["invalid-json"]);
  assert.deepEqual(g.checkVariants({ items: [] }, brief, book).failed[0].reasons, ["no-variants-array"]);
});

test("Turkish copy", () => {
  const tr = { ...brief, language: "tr", claims: ["ilk siparişe %20 indirim"] };
  const v = { headline: "Taze çekirdek, %20 indirim", primary_text: "Bu hafta kavruldu.", description: "İlk siparişe", cta: "SHOP_NOW" };
  assert.deepEqual(g.checkVariant(v, tr, book), []);
  const r = g.checkVariant({ ...v, primary_text: "Kesin sonuç, garanti!" }, tr, book);
  assert.ok(r.includes("policy:garanti") && r.includes("policy:kesin sonuç"), String(r));
});

test("retrieval ranks by cosine similarity", () => {
  const stored = [{ id: "a", text: "tone", vector: [1, 0] }, { id: "b", text: "claims", vector: [0, 1] }, { id: "c", text: "mix", vector: [1, 1] }];
  assert.deepEqual(g.topRules([0, 1], stored, 2).map((r) => r.id), ["b", "c"]);
  assert.equal(g.cosine([0, 0], [1, 1]), 0);
});

test("Turkish suffixes: a stem with * matches 'garantisi' and 'garantili'", () => {
  const tr = { ...brief, language: "tr", claims: ["aylık fatura"] };
  const v = { headline: "Ofis kahvesi", primary_text: "Her ay teslimat garantisi ve aylık fatura.", description: "Tadım randevusu", cta: "SHOP_NOW" };
  assert.ok(g.checkVariant(v, tr, book).includes("policy:garanti"));
  assert.ok(g.hasPhrase("Garantili teslimat", "garanti*"));
  assert.equal(g.hasPhrase("Curated beans", "cure"), false);           // listed forms, no stem for 'cure'
  assert.ok(g.hasPhrase("It is secure and it cures", "cures"));         // second occurrence still found
  assert.ok(g.checkVariant({ ...ok, headline: "Guarantees fresh beans" }, brief, book).includes("policy:guarantee"));
});

test("sentence case is a brand-book option", () => {
  const lowerStart = { ...ok, headline: "fresh beans, 20% off" };
  assert.deepEqual(g.checkVariant(lowerStart, brief, book), []);
  assert.deepEqual(g.checkVariant(lowerStart, brief, { ...book, sentence_case: true }), ["lowercase-start:headline"]);
  assert.deepEqual(g.checkVariant({ ...ok, headline: "İlk siparişe özel" }, brief, { ...book, sentence_case: true }), []);
});
