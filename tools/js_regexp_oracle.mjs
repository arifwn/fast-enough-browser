// Records what Node's RegExp does with the tables below, for the tests of
// fastenough.js.python.regexp, which then need no Node.
//
//   node tools/js_regexp_oracle.mjs
//
// writes tests/js/python/regexp/data/parse.json ([pattern, flags, valid]).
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
