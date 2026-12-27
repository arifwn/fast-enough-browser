// Records what Node's RegExp does with the tables below, for the tests of
// fastenough.js.python.regexp, which then need no Node.
//
//   node tools/js_regexp_oracle.mjs
//
// writes tests/js/python/regexp/data/parse.json ([pattern, flags, valid]) and
// match.json ([pattern, flags, subject, lastIndex, captures or null], each
// capture a [start, end] in code units or null, from exec with the d flag).
// Run it with the Node version whose Unicode version is the engine's (17.0.0:
// Node 26.15.0), and check the diff.

import { writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const data = join(
  dirname(fileURLToPath(import.meta.url)),
  "../tests/js/python/regexp/data",
);

// Non-ASCII is written escaped, so that the files stay ASCII.
function write(name, cases) {
  const lines = cases.map((c) =>
    JSON.stringify(c).replace(
      /[\u007f-\uffff]/g,
      (ch) => "\\u" + ch.charCodeAt(0).toString(16).padStart(4, "0"),
    ),
  );
  writeFileSync(join(data, name), "[\n" + lines.join(",\n") + "\n]\n");
  console.log(`${name}: ${cases.length} cases`);
}

// Every pattern is tried without flags, with u and with v.
const syntax = String.raw`
a ab a|b a||b | (a) (?:a) (a)(b) () (?:) a* a+ a? a*? a+? a?? a** a+* a?+ *a +a ?a
^ $ ^* $+ \b* \B? a^b a$b .* .+?
a{1} a{1,} a{1,2} a{1,2}? a{ a{1 a{1, a{,1} a{} {1} {1,} {1,2} { } ] a] a} a{2,1} a{1,0} a{0,0}
a{9007199254740991} a{9007199254740992,9007199254740991} a{99999999999999999999,99999999999999999998}
a{000000000000000000000001,1} x{2147483648} x{1}{2} (a){2}+
(?=a) (?!a) (?<=a) (?<!a) (?=a)* (?!a)+ (?=a){2} (?<=a)* (?<!a)? (?=a (?<=a
( ) (( )) (a ) a) (?) (? (?< (?<a (?<a> (?<>a) (?<a>a) (?<$_>a) (?<a1>a) (?<1a>a)
(?<é>a) (?<𝒜>a) (?<\u0061>b) (?<\u{61}>b) (?<\uD835\uDC9C>b) (?<\uD835>b) (?<a\u200c>b)
(?<℘>a) (?<a·>b) (?<a-b>c) (?<\x61>b)
(?<a>x)(?<a>y) (?<a>x)|(?<a>y) (?:(?<a>x)|(?<a>y))\k<a> (?<a>x)|(?<b>y)(?<a>z)
(?<a>x)|(?:(?<a>y)|(?<a>z)) ((?<a>x)|b)(?<a>y) (?<a>(?<a>x)) (?:(?<a>x)|y)(?:(?<a>z)|w)
\k \k<a> (?<a>x)\k<b> (?<a>x)\k (?<a>x)\k<a \k<a>(?<a>x) \k<a>x (?<a>x)[\k] [\k] \k<
\1 \1(a) (a)\1 (a)\2 \9 \10 (a)\10 \0 \00 \01 \08 \400 \377 \1a [\1] [\0] [\00] [\8] [\-] \-
\d \D \s \S \w \W [\d] [^\w] [\b] \b \B [\B] \/ \. \^ \$ \\ \( \) \[ \] \{ \} \| \* \+ \?
\a \e \g \i \m \y \z \Z \A \! \# \" \' \, \: \; \< \> \= \@ \_ \% \& \~ \` \é \😀
\f \n \r \t \v \cA \cz \c \c1 \c_ \c* [\c] [\c1] [\c_] [\c-z] [\ca-\cz]
\x \x4 \x41 \xg1 \u \u1 \u0041 \uD834\uDD1E [\uD834\uDD1E-\uD834\uDD1F] \u{41} \u{110000} \u{10FFFF}
\u{} \u{g} \u{41 𝌆 [𝌆] [𝌆-𝌇] [𝌇-𝌆]
[] [^] [a] [a-z] [z-a] [a-] [-a] [a-b-c] [--z] [a--] [\d-z] [a-\d] [\d-\w] [- [ [a [a-\
[\d-a-z] [a-a] [^^] [[] []] [\]] [(] [)] [{}] [|] [.] [*+?]
(?i:a) (?-i:a) (?i-m:a) (?ims:a) (?-ims:a) (?i-:a) (?-:a) (?:-a) (?ii:a) (?i-i:a) (?g:a) (?u:a)
(?i (?i) (?I:a) (?im-s:a)* (?i-ms-:a) (?--i:a)
\p \p{L} \P{L} \p{Letter} \p{Lu} \p{gc=Lu} \p{General_Category=Decimal_Number} \p{digit}
\p{punct} \p{cntrl} \p{Combining_Mark} \p{LC} \p{Cased_Letter} \p{L&} \p{Greek} \p{sc=Greek}
\p{Script=Grek} \p{scx=Grek} \p{Script_Extensions=Latin} \p{sc=Qaac} \p{sc=Zzzz} \p{sc=Hrkt}
\p{ASCII} \p{Any} \p{Assigned} \p{Alpha} \p{Alphabetic} \p{space} \p{White_Space} \p{IDC}
\p{Emoji} \p{Emoji_Modifier_Base} \p{Bidi_M} \p{CWKCF} \p{Other_Alphabetic} \p{Hyphen}
\p{Block=Latin} \p{Age=1.1} \p{L=Lu} \p{gc=} \p{=Lu} \p{} \p{ L} \p{lu} \p{ascii} \p{Is_Greek}
\p{InGreek} \p{gc:Lu} \p{^L} \p{L \pL \p{sc} \p{Script} [\p{L}] [^\p{L}] [\p{L}-z] [a-\p{L}] [\P{Lu}]
\p{Basic_Emoji} \P{Basic_Emoji} [\p{RGI_Emoji}] [^\p{RGI_Emoji}] \p{Emoji_Keycap_Sequence}
\p{RGI_Emoji_Flag_Sequence} \p{RGI_Emoji_ZWJ_Sequence} \p{RGI_Emoji_Tag_Sequence}
[\p{L}--[a-z]] [\p{L}&&\p{Lu}] [a-z--[aeiou]] [a&&b] [a&&&b] [a&&] [&&a] [a--] [--a] [a--b--c]
[a&&b&&c] [a--b&&c] [a&&b--c] [ab&&c] [a-z&&b] [a&&b-c] [a--b-c] [ab--c] [[a][b]] [[^a]&&b]
[\q{abc|d|}] [\q{a}] [\q{}] [^\q{a}] [^\q{a|b}] [^\q{ab}] [^\q{}] [^\q{ab}&&a] [^a&&\q{ab}]
[^\q{ab}&&\q{cd}] [^\q{ab}--a] [^a--\q{ab}] [^[\q{ab}]] [^[^\q{ab}]] [\q] [\q{ab] \q{a}
[\q{[}] [\q{\[}] [\q{a\|b}] [\q{\b}] [\q{😀|\u{41}}] [\q{a-b}] [\q{\-}]
[(] [{] [/] [-] [\/] [|] [}] [&&] [!!] [##] [$$] [%%] [**] [++] [,,] [..] [::] [;;] [<<] [==]
[>>] [??] [@@] [^^] [^^^] [_^^] [$$] [ab~~] [a!b] [&] [!] [^&] [\&\&] [\!] [\-] [\#] [\%] [\,]
[\:] [\;] [\<] [\=] [\>] [\@] [BACKTICK] [\~] [\a] [\d-z] [a-[b]] [[a]-z] [z-a] [a-z]
`
  .split(/\s+/)
  .filter(Boolean)
  .map((p) => p.replaceAll("BACKTICK", "\x60"));

const parse = [];
for (const pattern of syntax) {
  for (const flags of ["", "u", "v"]) {
    let valid = true;
    try {
      new RegExp(pattern, flags);
    } catch {
      valid = false;
    }
    parse.push([pattern, flags, valid]);
  }
}
for (const flags of [
  "", "d", "g", "i", "m", "s", "u", "v", "y", "dgimsuy", "dgimsvy", "uv", "gg", "x", "G",
  "ii", "gimsuyd", "n", " ",
]) {
  let valid = true;
  try {
    new RegExp("a", flags);
  } catch {
    valid = false;
  }
  parse.push(["a", flags, valid]);
}
write("parse.json", parse);

// The match corpus. A row is [patterns, flag sets, subjects, lastIndexes]; every
// combination is one case. Flags without y get g added for Node, so that
// lastIndex is honoured, and every run uses d for the capture offsets.
const q = String.raw;
const rows = [
  // Alternation, groups and their captures.
  [["a|ab", "ab|a", "(a)|(ab)", "((a)|(ab))((c)|(bc))", "a||b", "|a", "(?:)", "()", "(a)(b)?(c)"],
    ["", "u"], ["", "abc", "xab", "bc", "cabc"], [0, 1]],
  // Greedy and lazy quantifiers.
  [["a*", "a*?", "a+", "a+?", "a?", "a??", "a{2}", "a{2,}", "a{2,}?", "a{1,3}", "a{1,3}?",
    "a{0}", "a{0,1}b", "[ab]*b", "[ab]*?b", q`\w+\s\w+`, q`\d{2,4}`, q`\d{2,4}?`],
    ["", "u"], ["", "a", "aaaaab", "baaab12345 xy", "b"], [0, 2]],
  [["(a*)*b", "(a*)*", "(a*)+", "(a|())*?b", "(?:a|())*?b", "(a*?)*?b", "(a?)*", "(a??)*b",
    "(?:a*)*?x", "(?:)*", "(?:)+b", "(?:\\b)*a", "(?:^)*a", "()*", "(){5}", "(a|b){2,3}c",
    "((a)|b)*?c", "(a{2,})*", "(x*)*y", "(\\b|a)*b", "(?:a|b|)*c", "((?=a))*a", "(a|a){3}"],
    ["", "y"], ["", "b", "aaab", "aaac", "abaabc", "xxxy"], [0]],
  [[q`(z)((a+)?(b+)?(c))*`], ["", "u", "g", "d"], ["zaacbbbcac", "zbc", "z", "zzaac"], [0, 1]],
  [["(aa|aabaac|ba|b|c)*", "a[a-z]{2,4}", "a[a-z]{2,4}?", "(?:(a)|b)*", "(?:(a)|(b))*?c",
    "(a*)b\\1+", q`^(a+)\1*,\1+$`, "(.*?)a(?!(a+)b\\2c)\\2(.*)"],
    ["", "u"], ["aabaac", "abcdefghi", "baaaac", "aaaaaaaaaa,aaaaaaaaaaaaaaa", "baaabaac", "abc"], [0]],
  [[q`(?:a(b)?)+`, q`(?:(a)\1)+`, q`(?:x(a)|y(b))+`, "(a(b)*)+", "((a)*(b)*)*"],
    [""], ["", "abaabab", "aaaa", "xaybxa", "abbabaaab"], [0]],
  // Anchors, boundaries and dot.
  [["^", "$", "^a", "a$", "^a$", "^$", q`\ba`, q`a\b`, q`\Ba`, q`a\B`, q`\b`, q`\B`,
    "^.", ".$", q`\b\w+\b`, "a.c", "a[^]c"],
    ["", "m", "s", "ms", "u"], ["", "a", "ab\nca", "ba\ra\u2028a", "\n\n", "a\nc a.c", "_a 1"], [0, 1, 3]],
  [[q`\b\w+`, q`\w\b`, q`\B\w`, q`[\b]`, q`\W+`],
    ["i", "iu", "iv"], ["\u017f\u212a s", "a\u212a!", "x\u0008y", "\u017f"], [0]],
  // Lookaheads.
  [["(?=(a+))", "(?=(a+))a*b\\1", "(?!a)\\w", "(?=a)a", "(?:(?=(\\w))\\1)+", "((?!b)\\w)*b",
    "(?=(a)|(b))", "(?!(a)\\1)\\w+", "(?!(?!(a)))a\\1", "(?=a(?=b(?=c)))abc", "(a)(?=(b)?)\\2"],
    ["", "u"], ["", "baaabac", "abc", "aab", "aa b", "ba"], [0, 1]],
  [["(?=a)*a", "(?=(a))?a", "(?!b){2}a", "(?=(a)){0}a", "(?=(a))+?a"], [""], ["a", "ba", "b"], [0]],
  // Lookbehinds, which match backwards.
  [[q`(?<=\$)\d+(\.\d*)?`, q`(?<!\$)\b\d+`, q`(?<=(\d+)(\d+))$`, q`(?<=(\d+?)(\d+))$`,
    q`(?<=\1(a))x`, q`(?<=(a)\1)x`, q`(?<=(?:(\d)\1)+)x`, "(?<=(a|bc)+)x", "(?<=a{2,3})x",
    "(?<=^|,)\\w+", "(?<!^)b", "(?<=(?=(a))\\w)x", "(?<=(?<=a)b)c", "(?<!(a)b)c\\1",
    "(?<=([ab]+)([bc]+))$", "(?<=(b+))c", "(?<=a(.*?))x", "(?<=(?<n>a))\\k<n>"],
    ["", "u"], ["$12.34 x5", "1053", "aax", "aaxx", "bcbcx", "a,bb,abc", "abbcabc", "aabbccx", "bcx"], [0, 2]],
  // Backreferences.
  [[q`(a)\1`, q`\1(a)`, q`(a)|\1b`, q`(a)?\1b`, q`(.+)\1`, q`(.*)(.)\2\1`, q`^(.)(.)?\2?\1$`,
    q`((.)\2)*`, q`(a*)\1`, q`(?<x>.)\k<x>`, q`\k<x>(?<x>.)`, q`(?:(?<x>a)|(?<x>b))\k<x>`,
    q`(?:(?:(?<y>a)|(?<y>b))\k<y>)+`, q`(a)(b)(c)(d)(e)(f)(g)(h)(i)(j)\10`],
    ["", "u", "i"], ["", "aa", "abab", "aAbB", "abccba", "aabbab", "abcdefghijj"], [0]],
  // Classes.
  [["[abc]+", "[^abc]+", "[a-z]+", "[^a-z0-9]", "[-a]+", "[a-]+", "[\\d-z]+", "[]", "[^]",
    q`[\w\s]+`, q`[^\W\d]+`, q`[\0]`, q`[\]\[]+`, q`[.*+?^$|(){}]+`, q`\d+\D+\s+\S+`, q`\s*,\s*`],
    ["", "u"], ["", "abc-09 z_", "[].*?\u0000", " \t\u00a0\ufeff\u3000x", "a, b ,c"], [0, 1]],
  [[q`[\c_]`, q`[\c1]`, q`\c`, q`\c1`, q`[\c]`, q`\1`, q`\8`, q`\101`, q`\400`, q`\x4`, q`\u1`, q`\k<a>`, "a{,2}", "]}{", q`\-\e`],
    [""], ["\u001f\u0011\\c1", "\\c\u00018A 0", "x4u1k<a>a{,2}]}{-e"], [0]],
  // Case-insensitive matching through Canonicalize.
  [["a", "A+", "[a-z]+", "[^a-z]+", "ß", "ſ", "s", "S", "k", "K", "\u212a", "é", "É", "ω", "Ω", "\u2126",
    "ǅ", "ǆ", q`(s)\1`, q`[^s]`, q`\w+`, q`\W+`, "[\\u1e9e]", "[ß]", "\u1e9e", "ﬁ", "µ", "Μ", q`\u{1F88}`, "ᾈ", "ᾀ"],
    ["i", "iu", "iv"], ["AaZz", "ßẞss", "ſSs", "kK\u212a", "éÉ", "ωΩ\u2126", "Ǆǅǆ", "µμΜ", "ᾈᾀ", "İıiI"], [0]],
  [[q`\w`, q`[\w]`, q`[^\w]`, q`\W`, q`[^\W]`, q`[\W]`],
    ["", "i", "u", "iu", "v", "iv"], ["ſ", "\u212a", "s", "_", "é", "!"], [0]],
  // Modifiers change i, m and s inside a group.
  [["(?i:a)b", "a(?-i:b)c", "(?i:a(?-i:b)c)", "(?m:^a$)", "(?-m:^a)", "(?s:.)+", "(?-s:.)+",
    "(?ims-:^a.$)", "(?i:(a))\\1", "((?i:a))(?i:\\1)", "(?<=(?i:a))b", "(?i:[^a])+", "x(?i:(?<n>y))\\k<n>"],
    ["", "i", "m", "s", "u"], ["AbAB", "aBc abc", "x\na\ny", "a\nA\u2028a", "xYyy", "aA aa"], [0]],
  // Astral characters and lone surrogates, by code unit and by code point.
  [[".", "..", "^.$", "^..$", "😀", "😀+", "[😀]", "[^a]", "😀|a", q`\ud83d`, q`\ude00`, q`[\ud83d]`, q`\ud83d\ude00`,
    "(.)\\1", "(?<=.)x", "(?<=^.)x", "(?<=😀)x", "(?<=[^a]{2})x", q`\S+`, q`\W`, q`\D{2}`, "a.b", "(\\ud83d)(?:.)"],
    ["", "u", "v", "i", "iu"], ["😀", "😀😀x", "a😀b", "\ud83d", "\ude00\ud83d", "\ud83d\ude00\ud83d", "x😀x"], [0]],
  [[".", "x|$", q`\ude00`, "😀", "(?:)"], ["u", "uy", "v", ""], ["😀x😀", "a\ud83d"], [0, 1, 2, 3, 4, 5]],
  [[q`(\ud800)\1`, q`(\ude00)x\1`, q`(?<=\1(\ude00))`], ["", "u"],
    ["\ud800\ud800\udc00", "\ud800\ud800", "\ude00x\ude00", "\ude00\ude00x"], [0]],
  [["[\\u{10400}-\\u{10427}]+", q`\u{10400}`, "\u{10400}", q`\u{10428}`], ["u", "iu", "v", "iv"],
    ["\u{10400}\u{10428}", "a"], [0]],
  // Unicode properties.
  [[q`\p{L}+`, q`\P{L}+`, q`\p{Lu}`, q`\p{Script=Greek}+`, q`\p{scx=Grek}`, q`\p{sc=Common}`,
    q`[\p{L}\p{N}]+`, q`[^\p{L}]+`, q`[^\P{L}]+`, q`\p{Emoji_Presentation}`, q`\p{Assigned}`, q`\P{Any}`,
    q`\p{ID_Start}\p{ID_Continue}*`, q`\p{Uppercase}`],
    ["u", "v", "iu", "iv"], ["Hello Ωω 123 \u0378", "ǅ😀ａ\u0300_1", "αβγ abc", ""], [0]],
  [[q`\P{Lu}`, q`[^\p{Lu}]`, q`[^\P{Lu}]`, q`\P{Ll}`, q`[\P{Lu}a]`, q`\W`, q`[^\p{gc=Lu}]`],
    ["iu", "iv", "u"], ["a", "A", "ǅ", "1", "ſ"], [0]],
  // The set operations of v.
  [[q`[\p{L}--\p{Lu}]+`, q`[\p{L}&&\p{Lu}]+`, q`[[a-z]--[aeiou]]+`, q`[[a-z]&&[^aeiou]]+`, q`[^[a-z]--[aeiou]]+`,
    q`[\w--\d--_]+`, q`[[\p{sc=Greek}]--[α-γ]]+`, q`[\s&&\S]`, q`[a-z--a-c]`, q`[[abc][def]]+`,
    q`[[^abc]&&[^def]]+`, q`[\p{ASCII_Hex_Digit}&&\p{L}]+`, q`[^[^a]]+`],
    ["v", "iv"], ["abcdefgh XYZ 123_", "Αα βΒ δ", "éa1"], [0]],
  // Properties of strings and \q.
  [[q`\p{RGI_Emoji}`, q`\p{RGI_Emoji}+`, q`^\p{RGI_Emoji}$`, q`\p{Basic_Emoji}`, q`\p{Emoji_Keycap_Sequence}`,
    q`\p{RGI_Emoji_Flag_Sequence}`, q`\p{RGI_Emoji_Modifier_Sequence}`, q`\p{RGI_Emoji_ZWJ_Sequence}`,
    q`\p{RGI_Emoji_Tag_Sequence}`, q`[\p{RGI_Emoji}--\p{RGI_Emoji_Flag_Sequence}]`, q`(?<=\p{RGI_Emoji})x`,
    q`[\p{RGI_Emoji}&&\p{Basic_Emoji}]`, q`(\p{RGI_Emoji})\1`],
    ["v"], ["😀", "👨\u200d👩\u200d👧x", "🇮🇩🇬🇧", "1\ufe0f\u20e3 #\u20e3", "👍🏽x", "🏴\u{e0067}\u{e0062}\u{e0065}\u{e006e}\u{e0067}\u{e007f}", "👍👍", "©\ufe0f a 😀x"], [0]],
  [[q`[\q{abc|ab|d}x]`, q`[\q{abc|ab|d}x]c`, q`^[\q{}a]`, q`[\q{}]`, q`[\q{ab|a}--\q{a}]`, q`[\q{ab|cd}&&\q{cd|ef}]`,
    q`(?<=[\q{ab|b}])x`, q`(?<=([\q{ab|b}]))x`, q`[\q{😀a|😀}]+`, q`[\q{aa|a}]*b`, q`[[a-b]\q{ab}]+?c`, q`[\q{a|b}]`],
    ["v"], ["abcx", "abx", "abc", "d", "cd", "😀a😀", "aaab", "ababc", "x"], [0]],
  [[q`[\q{AB|C}]+`, q`[\q{ab}\p{Lu}]+`], ["v"], ["ABCabc", "ab CD"], [0]],
  // Sticky, and lastIndex at and past the end.
  [["a", "a*", "$", "", "b"], ["y", "g", "", "uy"], ["aab", ""], [0, 1, 2, 3, 4]],
  // Realistic patterns.
  [[q`^([\w.+-]+)@([\w-]+)\.([a-z]{2,})$`, q`(\d{4})-(\d{2})-(\d{2})`, q`(?<year>\d{4})-(?<month>\d\d)`,
    q`^\s*|\s*$`, q`([^,]*),\s*`, q`"((?:[^"\\]|\\.)*)"`, q`(https?):\/\/([^\/?#]+)([^?#]*)(\?[^#]*)?(#.*)?`,
    q`^-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?$`, q`(?=.*\d)(?=.*[A-Z]).{8,}`, q`\B(?=(\d{3})+(?!\d))`,
    q`<(\w+)[^>]*>(.*?)<\/\1>`, q`(\/\*[\s\S]*?\*\/)|(\/\/.*)`],
    ["", "i", "m", "u"], ["john.doe+x@mail-host.co", "date: 2026-12-27.", "  pad  ", "a, b,c", "say \"a \\\" b\" end",
    "https://u.example:80/p/a?q=1#f", "-12.5e+3", "Passw0rdX", "1234567", "<a href=x>link</a> // c /* d */"], [0]],
  // Differences from V8 (listed in test_matcher.py).
  [[q`\B`], ["u"], ["9\u212ac\ud83d\ude00\ude00"], [4]],
  [[q`[\p{ASCII}--1]`, q`\p{ASCII}`], ["iv"], ["\u017f", "\u212a"], [0]],
  [[q`[[\q{AB|k}]x]`], ["iv"], ["K"], [0]],
];

const match = [];
const seen = new Set();
for (const [patterns, flagSets, subjects, starts] of rows) {
  for (const pattern of patterns) {
    for (const flags of flagSets) {
      let compiled;
      try {
        compiled = new RegExp(
          pattern,
          flags + (flags.includes("y") || flags.includes("g") ? "" : "g") + (flags.includes("d") ? "" : "d"),
        );
      } catch {
        continue; // Not valid with these flags; parse.json covers that.
      }
      for (const subject of subjects) {
        for (const start of starts) {
          const key = JSON.stringify([pattern, flags, subject, start]);
          if (seen.has(key)) continue;
          seen.add(key);
          compiled.lastIndex = start;
          const found = compiled.exec(subject);
          const captures = found && Array.from(found.indices, (x) => x ?? null);
          match.push([pattern, flags, subject, start, captures]);
        }
      }
    }
  }
}
write("match.json", match);
