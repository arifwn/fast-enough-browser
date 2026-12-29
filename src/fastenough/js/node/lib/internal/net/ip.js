// Which strings are IP addresses, by Node's rules: IPv4 is four decimal
// numbers without leading zeros; IPv6 may end in an IPv4 address and may
// name a zone after `%`.
'use strict';

const byte = '(?:25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]\\d|\\d)';
const v4 = `(?:${byte}\\.){3}${byte}`;
const v4Pattern = new RegExp(`^${v4}$`);
const group = '[0-9a-fA-F]{1,4}';
const tailPattern = new RegExp(`(^|:)${v4}$`);
const groupPattern = new RegExp(`^${group}$`);
const zonePattern = /^%[0-9a-zA-Z.\-_:]{1,}$/;
const { exec } = RegExp.prototype;
const { apply } = Reflect;
const String_ = String;

function test(pattern, text) {
  return apply(exec, pattern, [text]) !== null;
}

function isIPv4(input) {
  return test(v4Pattern, String_(input));
}

function isIPv6(input) {
  let text = String_(input);
  const percent = text.indexOf('%');
  if (percent !== -1) {
    if (!test(zonePattern, text.slice(percent))) return false;
    text = text.slice(0, percent);
  }
  // A trailing IPv4 address stands for two groups.
  if (test(tailPattern, text)) {
    text = `${text.slice(0, text.lastIndexOf(':') + 1)}0:0`;
    if (text === '0:0') return false;
  }
  const halves = text.split('::');
  if (halves.length > 2) return false;
  let count = 0;
  for (const half of halves) {
    if (half === '') continue;
    for (const part of half.split(':')) {
      if (!test(groupPattern, part)) return false;
      count++;
    }
  }
  return halves.length === 2 ? count < 8 : count === 8;
}

function isIP(input) {
  if (isIPv4(input)) return 4;
  return isIPv6(input) ? 6 : 0;
}

module.exports = { isIP, isIPv4, isIPv6 };
