// The js.node milestone (ADR 0042): semver through require().
'use strict';
const semver = require('semver');

const versions = ['1.2.3', 'v2.0.0-beta.1', '1.2', ' =1.2.3 ', 'x.y.z', '10.0.0+build.5'];
for (const v of versions) {
  console.log(JSON.stringify(v), semver.valid(v), semver.clean(v), semver.coerce(v)?.version ?? null);
}
console.log(semver.sort(['1.10.0', '1.2.0', '1.2.0-rc.1', '0.9.9', '1.2.0-alpha']).join(' '));
console.log(semver.rsort(['3.0.0', '3.0.0-0', '2.99.99']).join(' '));
const ranges = ['^1.2.0', '~1.2.3', '>=1.0.0 <2.0.0 || 3.x', '1.x', '*', '<1.2.3-beta'];
const tests = ['1.2.3', '1.3.0', '2.0.0', '3.4.5', '1.2.3-alpha'];
for (const r of ranges) {
  console.log(r, '=>', semver.validRange(r), tests.map((t) => semver.satisfies(t, r)).join(','));
  console.log('  max', semver.maxSatisfying(tests, r), 'min', semver.minVersion(r)?.version);
}
console.log(semver.inc('1.2.3', 'minor'), semver.inc('1.2.3-beta.0', 'prerelease'),
  semver.inc('1.2.3', 'premajor', 'rc'));
console.log(semver.diff('1.2.3', '2.0.0'), semver.diff('1.2.3', '1.2.4-pre'));
console.log(semver.gt('1.2.3', '1.2.3-z'), semver.compare('1.0.0', '1.0.0+x'), semver.compareBuild('1.0.0', '1.0.0+x'));
console.log(semver.intersects('^1.2.0', '>=1.5.0 <3'), semver.outside('3.0.0', '^1.0.0', '>'));
const parsed = semver.parse('1.2.3-rc.4+sha.5');
console.log(parsed.major, parsed.minor, parsed.patch, parsed.prerelease, parsed.build, String(parsed));
try {
  new semver.SemVer('nope');
} catch (error) {
  console.log(error.name, error.message);
}
