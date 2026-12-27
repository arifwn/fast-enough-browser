// What Node's Date does in two time zones.
// node tests/js/python/builtins/data/dump_dates.mjs > .../dates.json
const strings = [
  "2020", "2020-02", "2020-02-29", "2019-02-29", "2020-13-01", "2020-01-01T10:20",
  "2020-01-01T10:20Z", "2020-01-01T10:20:30.5", "2020-01-01T10:20:30.123456Z",
  "2020-01-01T24:00:00", "2020-01-01T24:00:01", "2020-01-01T10:20+05:30",
  "2020-01-01T10:20-0800", "2020-01-01 10:20", "+275760-09-13T00:00:00.000Z",
  "+275760-09-13T00:00:00.001Z", "-000001-01-01T00:00:00Z",
  "0000-01-01T00:00:00Z", "2020-1-1", "2020/01/02", "01/02/2020", "1/2/99",
  "1/2/20 10:30", "Jan 2 2020", "January 2, 2020", "2 January 2020",
  "2020 Jan 2", "Jan 2, 2020 10:30 PM", "Jan 2, 2020 12:00 am",
  "Thu, 02 Jan 2020 10:00:00 GMT", "Thu, 02 Jan 2020 10:00:00 +0100",
  "Thu Jan 02 2020 10:00:00 GMT-0500 (EST)", "Jan 2 2020 10:00 UTC",
  "02-Jan-2020", "Sunday, March 8, 2020 2:30",
  "Mar 8 2020 02:30", "Nov 1 2020 01:30", "2020-03-08T02:30", "2020-11-01T01:30",
  "", "foo", "2020-01-01T10", "Feb 30 2020x", "13/13/2020",
];
const times = [0, -1, 1e12, 1583652600000, 1604212200000, -62198755200000,
  -2208988800000, 253402300800000, 8.64e15, -8.64e15];
const constructed = [[2020, 0], [2020, 2, 8, 2, 30], [2020, 10, 1, 1, 30],
  [99, 0], [-1, 0], [2020, 25, -3, 100, 100, 100, 5000], [2020, 2, 8, 3, 0]];
const show = (t) => (Number.isNaN(t) ? "NaN" : t);
const out = {};
for (const zone of ["America/New_York", "Asia/Kolkata"]) {
  process.env.TZ = zone;
  out[zone] = {
    parse: strings.map((s) => [s, show(Date.parse(s))]),
    format: times.map((t) => {
      const d = new Date(t);
      return [t, d.toString().replace(/ \(.*\)$/, ""), d.toDateString(),
        d.toUTCString(), d.toISOString(), d.getTimezoneOffset(), d.getHours(), d.getDay()];
    }),
    construct: constructed.map((a) => [a, show(new Date(...a).getTime())]),
  };
}
console.log(JSON.stringify(out, null, 1));
