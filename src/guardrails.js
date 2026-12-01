// Guardrails for generated ad copy. The same file runs in two places:
//   * inside the n8n Code nodes (scripts/build.py inlines it; everything below the MODULE EXPORT line is dropped),
//   * under `node --test` in tests/.
// It never calls a model. It decides, from the brief and the brand book alone, whether a draft may go to a human.

const CTA_TYPES = [
  "SHOP_NOW", "LEARN_MORE", "SIGN_UP", "ORDER_NOW", "GET_OFFER", "BOOK_NOW",
  "CONTACT_US", "SUBSCRIBE", "DOWNLOAD", "APPLY_NOW",
];

// Configurable defaults, not platform maxima: short enough that the text is not cut off in common placements.
const LIMITS = { headline: 40, primary_text: 125, description: 30 };

// Phrases an ad platform reviewer or a regulator would flag, whatever the brand says.
// A trailing * matches any suffix: Turkish adds suffixes to the stem ("garanti" -> "garantisi", "garantili"),
// which a whole-word match misses. English stems get * only where no common innocent word shares the prefix
// ("cure*" would match "curated", so the forms are listed).
// "you" + a personal attribute ("are you overweight?") is checked separately below.
const POLICY_PHRASES = [
  "guarantee*", "risk-free", "risk free", "100% safe", "cure", "cures", "cured", "miracle*",
  "get rich", "lose weight fast", "no side effects",
  "garanti*", "kesin sonuç*", "mucize*", "tedavi eder*", "risksiz", "yan etkisiz",
];
const PERSONAL_ATTRIBUTES = [
  "overweight", "fat", "debt", "depressed", "diabetic", "pregnant", "divorced", "religion", "your age",
  "kilolu*", "borçlu*", "depresyon*", "hamile*",
];

const REQUIRED_TEXT = ["brand", "product", "audience", "objective"];
const MAX_FIELD = 500;

function validateBrief(body) {
  const errors = [];
  const b = body && typeof body === "object" ? body : {};
  for (const f of REQUIRED_TEXT) {
    if (typeof b[f] !== "string" || !b[f].trim()) errors.push(`missing:${f}`);
    else if (b[f].length > MAX_FIELD) errors.push(`too-long:${f}`);
  }
  const language = b.language || "en";
  if (!["en", "tr"].includes(language)) errors.push("language:en|tr");
  const claims = b.claims === undefined ? [] : b.claims;
  if (!Array.isArray(claims) || claims.some((c) => typeof c !== "string" || c.length > MAX_FIELD)) errors.push("claims:list-of-text");
  const cta = b.cta || "LEARN_MORE";
  if (!CTA_TYPES.includes(cta)) errors.push(`cta:${CTA_TYPES.join("|")}`);
  const variants = b.variants === undefined ? 3 : b.variants;
  if (!Number.isInteger(variants) || variants < 1 || variants > 5) errors.push("variants:1-5");
  if (errors.length) return { ok: false, errors };
  return {
    ok: true,
    errors: [],
    brief: {
      brand: b.brand.trim(), product: b.product.trim(), audience: b.audience.trim(), objective: b.objective.trim(),
      language, claims: claims.map((c) => c.trim()), cta, variants,
    },
  };
}

// "$1,500" -> "1500", "20 percent" -> "20%", "7.0" -> "7"
function numbers(text) {
  const out = new Set();
  const re = /(?<![\w.%])[$€£₺]?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|percent|yüzde))?/gi;
  for (const m of String(text).matchAll(re)) {
    const tok = m[0];
    let core = tok.match(/\d[\d,]*(?:\.\d+)?/)[0].replace(/,/g, "");
    if (core.includes(".")) core = core.replace(/0+$/, "").replace(/\.$/, "");
    const pct = /%|percent|yüzde/i.test(tok);
    out.add(core + (pct ? "%" : ""));
  }
  // "%20" (Turkish order) is a percentage too
  for (const m of String(text).matchAll(/%\s?(\d+(?:[.,]\d+)?)/g)) out.add(m[1].replace(",", ".") + "%");
  return out;
}

function lower(s) {
  return String(s).toLocaleLowerCase("tr-TR");
}

function hasPhrase(text, phrase) {
  const t = lower(text);
  const prefix = phrase.endsWith("*");
  const p = lower(prefix ? phrase.slice(0, -1) : phrase);
  const word = /[\p{L}\p{N}]/u;
  for (let i = t.indexOf(p); i >= 0; i = t.indexOf(p, i + 1)) {   // every occurrence, not just the first
    const before = i === 0 ? " " : t[i - 1];
    const after = i + p.length >= t.length ? " " : t[i + p.length];
    if (!word.test(before) && (prefix || !word.test(after))) return true;   // whole word, or word start for a stem
  }
  return false;
}

function label(phrase) {
  return phrase.replace(/\*$/, "");
}

function checkVariant(v, brief, brandBook) {
  const reasons = [];
  if (!v || typeof v !== "object") return ["not-an-object"];
  for (const f of ["headline", "primary_text", "description"]) {
    if (typeof v[f] !== "string" || !v[f].trim()) reasons.push(`missing:${f}`);
    else if (v[f].length > LIMITS[f]) reasons.push(`too-long:${f}:${v[f].length}>${LIMITS[f]}`);
  }
  if (v.cta !== brief.cta) reasons.push(`cta:${v.cta}!=${brief.cta}`);
  const text = [v.headline, v.primary_text, v.description].join(" \n ");

  // every number in the copy must come from the brief's allowed claims
  const allowed = new Set();
  for (const c of brief.claims) for (const n of numbers(c)) allowed.add(n);
  const bare = new Set([...allowed].map((n) => n.replace(/%$/, "")));
  const unsupported = [...numbers(text)].filter((n) => !allowed.has(n) && !(n.endsWith("%") ? false : bare.has(n)));
  if (unsupported.length) reasons.push(`unsupported-number:${unsupported.join(",")}`);

  for (const p of POLICY_PHRASES) if (hasPhrase(text, p)) reasons.push(`policy:${label(p)}`);
  if (["you", "your", "sen", "senin", "siz", "sizin"].some((w) => hasPhrase(text, w))) {
    for (const a of PERSONAL_ATTRIBUTES) if (hasPhrase(text, a)) reasons.push(`personal-attribute:${label(a)}`);
  }
  if (brandBook && brandBook.sentence_case) {
    for (const f of ["headline", "primary_text", "description"]) {
      const first = String(v[f] || "").trim()[0];
      if (first && first !== first.toLocaleUpperCase("tr-TR")) reasons.push(`lowercase-start:${f}`);
    }
  }
  for (const p of (brandBook && brandBook.never_say) || []) if (hasPhrase(text, p)) reasons.push(`brand-never-say:${p}`);
  if (/[A-ZÇĞİÖŞÜ]{6,}/.test(text.replace(/\b[A-Z]{2,5}\b/g, ""))) reasons.push("shouting:all-caps-word");
  return reasons;
}

function checkVariants(raw, brief, brandBook) {
  let parsed = raw;
  if (typeof raw === "string") {
    try { parsed = JSON.parse(raw); } catch (e) { return { passed: [], failed: [{ variant: null, reasons: ["invalid-json"] }] }; }
  }
  const list = parsed && Array.isArray(parsed.variants) ? parsed.variants : null;
  if (!list) return { passed: [], failed: [{ variant: null, reasons: ["no-variants-array"] }] };
  const passed = [];
  const failed = [];
  for (const v of list) {
    const reasons = checkVariant(v, brief, brandBook);
    (reasons.length ? failed : passed).push(reasons.length ? { variant: v, reasons } : v);
  }
  return { passed, failed };
}

// Brand-book retrieval: cosine similarity between the brief's embedding and each stored rule.
function cosine(a, b) {
  let dot = 0, na = 0, nb = 0;
  for (let i = 0; i < a.length; i++) { dot += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i]; }
  return na && nb ? dot / Math.sqrt(na * nb) : 0;
}

function topRules(queryVec, stored, k) {
  return stored
    .map((r) => ({ id: r.id, text: r.text, score: cosine(queryVec, r.vector) }))
    .sort((x, y) => y.score - x.score)
    .slice(0, k);
}

// ---- MODULE EXPORT (dropped when inlined into n8n) ----
module.exports = { CTA_TYPES, LIMITS, validateBrief, numbers, checkVariant, checkVariants, cosine, topRules, hasPhrase };
